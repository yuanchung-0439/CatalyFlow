// 排程積木的白話選項與 cron 互轉（分 時 日 月 星期，以台北時間解讀）。

export type CronPreset =
  | { kind: "daily"; hour: number; minute: number }
  | { kind: "hourly"; minute: number }
  | { kind: "every"; minutes: number }
  | { kind: "weekly"; weekday: number; hour: number; minute: number }
  | { kind: "custom"; cron: string };

export const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

export function cronFromPreset(p: CronPreset): string {
  switch (p.kind) {
    case "daily":
      return `${p.minute} ${p.hour} * * *`;
    case "hourly":
      return `${p.minute} * * * *`;
    case "every":
      return `*/${p.minutes} * * * *`;
    case "weekly":
      return `${p.minute} ${p.hour} * * ${p.weekday}`;
    case "custom":
      return p.cron.trim().split(/\s+/).join(" ");
  }
}

const NUMBER = /^\d{1,2}$/;

function within(text: string, max: number): number | null {
  if (!NUMBER.test(text)) return null;
  const value = Number(text);
  return value <= max ? value : null;
}

export function presetFromCron(cron: string): CronPreset {
  const normalized = cron.trim().split(/\s+/).join(" ");
  const parts = normalized.split(" ");
  const custom: CronPreset = { kind: "custom", cron: normalized };
  if (parts.length !== 5) return custom;
  const [min, hour, day, month, weekday] = parts;
  if (day !== "*" || month !== "*") return custom;
  const every = /^\*\/(\d{1,2})$/.exec(min);
  if (every && hour === "*" && weekday === "*") {
    const minutes = Number(every[1]);
    return minutes >= 1 && minutes <= 59 ? { kind: "every", minutes } : custom;
  }
  const minute = within(min, 59);
  if (minute === null) return custom;
  if (hour === "*") return weekday === "*" ? { kind: "hourly", minute } : custom;
  const h = within(hour, 23);
  if (h === null) return custom;
  if (weekday === "*") return { kind: "daily", hour: h, minute };
  const w = within(weekday, 7);
  return w === null ? custom : { kind: "weekly", weekday: w % 7, hour: h, minute };
}

const pad = (n: number) => String(n).padStart(2, "0");

export function describeCron(cron: string): string {
  const p = presetFromCron(cron);
  switch (p.kind) {
    case "daily":
      return `每天 ${pad(p.hour)}:${pad(p.minute)}`;
    case "hourly":
      return `每小時第 ${p.minute} 分`;
    case "every":
      return `每 ${p.minutes} 分鐘`;
    case "weekly":
      return `每週${WEEKDAYS[p.weekday]} ${pad(p.hour)}:${pad(p.minute)}`;
    case "custom":
      return `自訂：${p.cron}`;
  }
}

import { useState } from "react";
import { type CronPreset, WEEKDAYS, cronFromPreset, describeCron, presetFromCron } from "../cron";

const FREQUENCIES: { value: CronPreset["kind"]; label: string }[] = [
  { value: "daily", label: "每天幾點" },
  { value: "hourly", label: "每小時第幾分" },
  { value: "every", label: "每 N 分鐘" },
  { value: "weekly", label: "每週幾幾點" },
  { value: "custom", label: "自訂 cron" },
];

function switchPreset(current: CronPreset, kind: CronPreset["kind"]): CronPreset {
  const hour = "hour" in current ? current.hour : 9;
  const minute = "minute" in current ? current.minute : 0;
  switch (kind) {
    case "daily":
      return { kind, hour, minute };
    case "hourly":
      return { kind, minute };
    case "every":
      return { kind, minutes: 5 };
    case "weekly":
      return { kind, weekday: 1, hour, minute };
    case "custom":
      return { kind, cron: cronFromPreset(current) };
  }
}

const pad = (n: number) => String(n).padStart(2, "0");

export function ScheduleField({ value, disabled, onChange }: { value: unknown; disabled: boolean; onChange: (cron: string) => void }) {
  const cron = typeof value === "string" && value.trim() ? value : "0 9 * * *";
  // 選了「自訂」就停在自訂，即使目前的 cron 也能用白話選項表示
  const [custom, setCustom] = useState(false);
  const parsed = presetFromCron(cron);
  const preset: CronPreset = custom ? { kind: "custom", cron } : parsed;
  const set = (next: CronPreset) => {
    setCustom(next.kind === "custom");
    onChange(cronFromPreset(next));
  };
  const time = "hour" in preset ? `${pad(preset.hour)}:${pad(preset.minute)}` : "09:00";
  const setTime = (text: string) => {
    const [h, m] = text.split(":").map(Number);
    if (Number.isNaN(h) || Number.isNaN(m)) return;
    if (preset.kind === "daily" || preset.kind === "weekly") set({ ...preset, hour: h, minute: m });
  };
  return (
    <>
      <div className="field">
        <label htmlFor="field-frequency">時間</label>
        <select id="field-frequency" className="select" value={preset.kind} disabled={disabled}
          onChange={(e) => set(switchPreset(preset, e.target.value as CronPreset["kind"]))}>
          {FREQUENCIES.map((f) => <option key={f.value} value={f.value}>{f.label}</option>)}
        </select>
      </div>
      {preset.kind === "weekly" && (
        <div className="field">
          <label htmlFor="field-weekday">星期</label>
          <select id="field-weekday" className="select" value={preset.weekday} disabled={disabled}
            onChange={(e) => set({ ...preset, weekday: Number(e.target.value) })}>
            {[1, 2, 3, 4, 5, 6, 0].map((d) => <option key={d} value={d}>週{WEEKDAYS[d]}</option>)}
          </select>
        </div>
      )}
      {(preset.kind === "daily" || preset.kind === "weekly") && (
        <div className="field">
          <label htmlFor="field-time">觸發時間</label>
          <input id="field-time" className="input" type="time" value={time} disabled={disabled}
            onChange={(e) => setTime(e.target.value)} />
        </div>
      )}
      {preset.kind === "hourly" && (
        <div className="field">
          <label htmlFor="field-minute">小時內的分鐘（0–59）</label>
          <input id="field-minute" className="input" type="number" min={0} max={59} value={preset.minute} disabled={disabled}
            onChange={(e) => set({ kind: "hourly", minute: Math.min(59, Math.max(0, Number(e.target.value))) })} />
        </div>
      )}
      {preset.kind === "every" && (
        <div className="field">
          <label htmlFor="field-interval">每隔幾分鐘（1–59）</label>
          <input id="field-interval" className="input" type="number" min={1} max={59} value={preset.minutes} disabled={disabled}
            onChange={(e) => set({ kind: "every", minutes: Math.min(59, Math.max(1, Number(e.target.value))) })} />
        </div>
      )}
      {preset.kind === "custom" && (
        <div className="field">
          <label htmlFor="field-cron">cron 表達式</label>
          <input id="field-cron" className="input" value={cron} disabled={disabled}
            onChange={(e) => {
              setCustom(true);
              onChange(e.target.value);
            }} />
          <div className="hint">依序填入分、時、日、月、星期，以台北時間解讀。</div>
        </div>
      )}
      <output className="notice" role="status">{describeCron(cron)}（台北時間）</output>
    </>
  );
}

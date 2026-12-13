import { describe, expect, it } from "vitest";
import { type CronPreset, cronFromPreset, describeCron, presetFromCron } from "./cron";

const cases: [CronPreset, string, string][] = [
  [{ kind: "daily", hour: 9, minute: 0 }, "0 9 * * *", "每天 09:00"],
  [{ kind: "hourly", minute: 15 }, "15 * * * *", "每小時第 15 分"],
  [{ kind: "every", minutes: 5 }, "*/5 * * * *", "每 5 分鐘"],
  [{ kind: "weekly", weekday: 1, hour: 9, minute: 30 }, "30 9 * * 1", "每週一 09:30"],
];

describe("cron 白話選項", () => {
  it.each(cases)("%j ↔ %s", (preset, cron, text) => {
    expect(cronFromPreset(preset)).toBe(cron);
    expect(presetFromCron(cron)).toEqual(preset);
    expect(describeCron(cron)).toBe(text);
  });

  it("每 5 分鐘", () => {
    expect(describeCron("*/5 * * * *")).toBe("每 5 分鐘");
  });

  it("週日寫成 0 或 7 都認得", () => {
    expect(describeCron("0 8 * * 0")).toBe("每週日 08:00");
    expect(describeCron("0 8 * * 7")).toBe("每週日 08:00");
  });

  it("無法對應的寫法改用自訂", () => {
    expect(presetFromCron("0 9 1 * *")).toEqual({ kind: "custom", cron: "0 9 1 * *" });
    expect(describeCron("0 9 1 * *")).toBe("自訂：0 9 1 * *");
    expect(cronFromPreset({ kind: "custom", cron: " 0 9 1 * * " })).toBe("0 9 1 * *");
  });
});

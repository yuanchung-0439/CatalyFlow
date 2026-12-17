import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";

const root = css.match(/:root\s*\{([^}]*)\}/)?.[1] ?? "";
const cssOutsideRoot = css.replace(/:root\s*\{[^}]*\}/, "");
const vars = Object.fromEntries([...root.matchAll(/(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
const ALLOWED = ["#35507A", "#2F6B5A", "#21344D"];

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe("夜間訊號台主題", () => {
  it("對比公式算得出黑白 21:1", () => {
    expect(contrast("#000000", "#FFFFFF")).toBeCloseTo(21, 1);
  });

  it.each([
    ["--ink", "--bg"],
    ["--ink", "--panel"],
    ["--mute", "--panel"],
    ["--mute", "--bg"],
    ["--accent-ink", "--accent"],
  ])("%s 在 %s 上對比至少 4.5", (fg, bg) => {
    expect(vars[fg], fg).toBeDefined();
    expect(vars[bg], bg).toBeDefined();
    expect(contrast(vars[fg], vars[bg])).toBeGreaterThanOrEqual(4.5);
  });

  it("減少動態效果時關閉動畫", () => {
    expect(css).toMatch(/prefers-reduced-motion:\s*reduce/);
  });

  it("讀得到樣式表", () => {
    expect(css.length).toBeGreaterThan(1000);
  });

  it(":root 以外只用變數，不寫死色碼", () => {
    const hexes = cssOutsideRoot.match(/#[0-9a-f]{3,8}\b/gi) ?? [];
    expect(hexes.filter((h: string) => !ALLOWED.includes(h.toUpperCase()))).toEqual([]);
  });
});

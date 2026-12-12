import { describe, expect, it } from "vitest";
import { canConnect } from "./ports";

describe("canConnect", () => {
  it("檔案輸入不能直接接 Agent", () => {
    expect(canConnect("input", "out", "agent", "in", { kind: "file" })).toEqual({
      ok: false,
      reason: "文件需要先經過『文件解析』才能交給 Agent",
    });
  });

  it("文字輸入可以接 Agent", () => {
    expect(canConnect("input", "out", "agent", "in", { kind: "text" })).toEqual({ ok: true });
  });

  it("檔案輸入可以接文件解析，文字輸入不行", () => {
    expect(canConnect("input", "out", "doc_parse", "in", { kind: "file" })).toEqual({ ok: true });
    const result = canConnect("input", "out", "doc_parse", "in", { kind: "text" });
    expect(result.ok).toBe(false);
  });

  it("工具接到 Agent 的工具口", () => {
    expect(canConnect("tool", "out", "agent", "tools", {})).toEqual({ ok: true });
  });

  it("工具不能接到輸出", () => {
    const result = canConnect("tool", "out", "output", "in", {});
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.reason).toContain("工具口");
  });

  it("文字不能接到 Agent 的工具口", () => {
    const result = canConnect("agent", "out", "agent", "tools", {});
    expect(result.ok).toBe(false);
  });

  it("條件分支的是／否出口都是文字", () => {
    expect(canConnect("condition", "true", "output", "in", {})).toEqual({ ok: true });
    expect(canConnect("condition", "false", "agent", "in", {})).toEqual({ ok: true });
  });
});

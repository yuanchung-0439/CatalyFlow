import { describe, expect, it } from "vitest";
import { canConnect, inputAlreadyLinked } from "./ports";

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

  it("排程積木設為收件匣檔案時輸出文件，要先經過文件解析", () => {
    expect(canConnect("schedule", "out", "doc_parse", "in", { kind: "file" })).toEqual({ ok: true });
    expect(canConnect("schedule", "out", "agent", "in", { kind: "file" }).ok).toBe(false);
    expect(canConnect("schedule", "out", "agent", "in", { kind: "text" })).toEqual({ ok: true });
    expect(canConnect("schedule", "out", "doc_parse", "in", { kind: "text" }).ok).toBe(false);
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

describe("inputAlreadyLinked", () => {
  const edges = [{ target: "out", targetHandle: "in" }, { target: "ag", targetHandle: "tools" }];

  it("一般輸入已經有連線時拒絕第二條", () => {
    expect(inputAlreadyLinked(edges, "out", "in")).toBe(true);
  });

  it("Agent 的工具口可以接多個工具", () => {
    expect(inputAlreadyLinked(edges, "ag", "tools")).toBe(false);
  });

  it("沒有連線的輸入可以接", () => {
    expect(inputAlreadyLinked(edges, "ag", "in")).toBe(false);
  });
});

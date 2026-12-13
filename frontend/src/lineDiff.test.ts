import { describe, expect, it } from "vitest";
import { lineDiff } from "./lineDiff";

describe("逐行差異", () => {
  it("保留相同行，依序列出刪除和新增的行", () => {
    expect(lineDiff("甲\n乙", "甲\n丙")).toEqual([
      { kind: "same", text: "甲" },
      { kind: "removed", text: "乙" },
      { kind: "added", text: "丙" },
    ]);
  });

  it("在兩處變動之間保留最長共同子序列", () => {
    expect(lineDiff("前\n共同\n尾", "新前\n共同\n新尾")).toEqual([
      { kind: "removed", text: "前" },
      { kind: "added", text: "新前" },
      { kind: "same", text: "共同" },
      { kind: "removed", text: "尾" },
      { kind: "added", text: "新尾" },
    ]);
  });

  it("將空輸出視為零行，但保留實際的尾端空行", () => {
    expect(lineDiff("", "")).toEqual([]);
    expect(lineDiff("", "甲\n")).toEqual([
      { kind: "added", text: "甲" },
      { kind: "added", text: "" },
    ]);
  });
});

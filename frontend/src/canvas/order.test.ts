import { describe, expect, it } from "vitest";
import type { FlowSpec } from "../api/types";
import { executionOrder } from "./order";

const at = (id: string, type: FlowSpec["blocks"][number]["type"], x: number) => ({
  id, type, settings: {}, position: { x, y: 0 },
});
const link = (source: string, target: string) => ({ source, source_port: "out", target, target_port: "in" });

describe("executionOrder", () => {
  it("依連線先後排序，而不是陣列順序", () => {
    const spec: FlowSpec = {
      format_version: 1,
      blocks: [at("in", "input", 0), at("out", "output", 400), at("ag", "agent", 200)],
      links: [link("in", "ag"), link("ag", "out")],
    };
    expect(executionOrder(spec)).toEqual(["in", "ag", "out"]);
  });

  it("同一層的積木依畫布上由左到右排列，沒接線的積木放最後", () => {
    const spec: FlowSpec = {
      format_version: 1,
      blocks: [at("lonely", "agent", 0), at("b", "output", 300), at("a", "output", 100), at("in", "input", 0)],
      links: [link("in", "b"), link("in", "a")],
    };
    expect(executionOrder(spec)).toEqual(["in", "a", "b", "lonely"]);
  });
});

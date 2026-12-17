import { render, screen } from "@testing-library/react";
import { ReactFlowProvider } from "@xyflow/react";
import { describe, expect, it } from "vitest";
import type { FlowSpec } from "../api/types";
import { BlockNode } from "./BlockNode";
import { canvasFromSpec, removeBlock, specFromCanvas } from "./convert";

const spec: FlowSpec = {
  format_version: 1,
  blocks: [
    { id: "in", type: "input", settings: { kind: "text" }, position: { x: 0, y: 0 } },
    { id: "ag", type: "agent", settings: { instructions: "摘要", model: "breeze2:8b" }, position: { x: 240, y: 0 } },
    { id: "calc", type: "tool", settings: { tool_kind: "calculator" }, position: { x: 240, y: 200 } },
    { id: "out", type: "output", settings: {}, position: { x: 480, y: 0 } },
  ],
  links: [
    { source: "in", source_port: "out", target: "ag", target_port: "in" },
    { source: "calc", source_port: "out", target: "ag", target_port: "tools" },
    { source: "ag", source_port: "out", target: "out", target_port: "in" },
  ],
};

describe("流程格式與畫布互轉", () => {
  it("specFromCanvas(canvasFromSpec(spec)) 與原 spec 相等", () => {
    const { nodes, edges } = canvasFromSpec(spec);
    expect(specFromCanvas(nodes, edges)).toEqual(spec);
  });

  it("畫布上的連線帶著連接埠", () => {
    const { edges } = canvasFromSpec(spec);
    expect(edges[1]).toMatchObject({ source: "calc", sourceHandle: "out", target: "ag", targetHandle: "tools" });
  });

  it("刪除有連線的積木時，連到它的線一起刪掉", () => {
    const { nodes, edges } = canvasFromSpec(spec);
    const after = removeBlock(nodes, edges, "ag");
    const result = specFromCanvas(after.nodes, after.edges);
    expect(result.blocks.map((b) => b.id)).toEqual(["in", "calc", "out"]);
    expect(result.links).toEqual([]);
  });

  it("即使畫布殘留指向不存在積木的連線，也不會寫進流程", () => {
    const { nodes, edges } = canvasFromSpec(spec);
    const result = specFromCanvas(nodes.filter((n) => n.id !== "out"), edges);
    expect(result.links.some((l) => l.target === "out")).toBe(false);
  });
});

describe("被呼叫的積木", () => {
  function renderNode(calls: { count: number; running: boolean; lastElapsedMs: number | null }) {
    const props = {
      id: "res",
      data: { blockType: "agent", settings: { label: "查資料", model: "breeze2:8b" }, calls },
      selected: false,
    } as unknown as Parameters<typeof BlockNode>[0];
    render(<ReactFlowProvider><BlockNode {...props} /></ReactFlowProvider>);
  }

  it("被呼叫兩次的下屬顯示「被找了 2 次」", () => {
    renderNode({ count: 2, running: false, lastElapsedMs: 30 });
    expect(screen.getByText("被找了 2 次")).toBeTruthy();
  });

  it("執行中的下屬顯示第幾次", () => {
    renderNode({ count: 3, running: true, lastElapsedMs: null });
    expect(screen.getByText("第 3 次…")).toBeTruthy();
  });
});

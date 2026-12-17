import { render, screen } from "@testing-library/react";
import { ReactFlowProvider } from "@xyflow/react";
import { describe, expect, it } from "vitest";
import type { FlowSpec } from "../api/types";
import { BlockNode } from "./BlockNode";
import { styleEdges } from "./Canvas";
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

describe("夜間訊號台畫布", () => {
  function renderAgent() {
    const props = {
      id: "ag",
      data: { blockType: "agent", settings: { label: "主管", model: "qwen3:4b-instruct" } },
      selected: false,
    } as unknown as Parameters<typeof BlockNode>[0];
    return render(<ReactFlowProvider><BlockNode {...props} /></ReactFlowProvider>);
  }

  it("積木上緣顯示類別色", () => {
    const { container } = renderAgent();
    expect((container.querySelector(".node") as HTMLElement).getAttribute("style")).toContain("var(--cat-agent)");
  });

  it("Agent 的工具輸入點在下緣、當作工具在上緣", () => {
    const { container } = renderAgent();
    expect(container.querySelector('[data-handleid="tools"]')?.classList.contains("react-flow__handle-bottom")).toBe(true);
    expect(container.querySelector('[data-handleid="as_tool"]')?.classList.contains("react-flow__handle-top")).toBe(true);
    expect(container.querySelector('[data-handleid="in"]')?.classList.contains("react-flow__handle-left")).toBe(true);
  });

  it("資料正在流過的連線加上 live", () => {
    const { nodes, edges } = canvasFromSpec(spec);
    const step = (id: string, status: "done" | "running") => ({ block_id: id, status, output_preview: null, error: null, elapsed_ms: null });
    const live = nodes.map((n) =>
      n.id === "in" ? { ...n, data: { ...n.data, step: step("in", "done") } }
      : n.id === "ag" ? { ...n, data: { ...n.data, step: step("ag", "running") } }
      : n);
    const styled = styleEdges(edges, live);
    expect(styled.find((e) => e.source === "in")?.className).toContain("live");
    expect(styled.find((e) => e.source === "ag")?.className ?? "").not.toContain("live");
    expect(styled.find((e) => e.source === "calc")?.className).toContain("tool");
  });
});

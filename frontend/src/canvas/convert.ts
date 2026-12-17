import type { Edge, Node } from "@xyflow/react";
import type { Block, BlockType, FlowSpec, Link, RunStep, ValidationIssue } from "../api/types";
import type { CalleeView } from "./calls";

export interface BlockData extends Record<string, unknown> {
  blockType: BlockType;
  settings: Record<string, unknown>;
  issues?: ValidationIssue[];
  step?: RunStep;
  /** 這塊積木被其他 Agent 當作工具呼叫的情形。 */
  calls?: CalleeView;
}

export type BlockNode = Node<BlockData, "block">;

export function edgeId(link: Link): string {
  return `${link.source}:${link.source_port}->${link.target}:${link.target_port}`;
}

export function canvasFromSpec(spec: FlowSpec): { nodes: BlockNode[]; edges: Edge[] } {
  const nodes: BlockNode[] = spec.blocks.map((block) => ({
    id: block.id,
    type: "block",
    position: { ...block.position },
    data: { blockType: block.type, settings: { ...block.settings } },
  }));
  const edges: Edge[] = spec.links.map((link) => ({
    id: edgeId(link),
    source: link.source,
    sourceHandle: link.source_port,
    target: link.target,
    targetHandle: link.target_port,
  }));
  return { nodes, edges };
}

export function specFromCanvas(nodes: BlockNode[], edges: Edge[]): FlowSpec {
  const ids = new Set(nodes.map((n) => n.id));
  const blocks: Block[] = nodes.map((node) => ({
    id: node.id,
    type: node.data.blockType,
    settings: { ...node.data.settings },
    position: { x: Math.round(node.position.x), y: Math.round(node.position.y) },
  }));
  const links: Link[] = edges
    .filter((e) => ids.has(e.source) && ids.has(e.target))
    .map((e) => ({
      source: e.source,
      source_port: e.sourceHandle ?? "out",
      target: e.target,
      target_port: e.targetHandle ?? "in",
    }));
  return { format_version: 1, blocks, links };
}

export function removeBlock(nodes: BlockNode[], edges: Edge[], id: string): { nodes: BlockNode[]; edges: Edge[] } {
  return {
    nodes: nodes.filter((n) => n.id !== id),
    edges: edges.filter((e) => e.source !== id && e.target !== id),
  };
}

/** 產生新積木 id：只用英數字與底線，不含「__」，也不會與既有積木重複。 */
export function newBlockId(type: BlockType, taken: Set<string>): string {
  const base = type.replace(/_/g, "");
  for (let i = 1; ; i++) {
    const id = `${base}${i}`;
    if (!taken.has(id)) return id;
  }
}

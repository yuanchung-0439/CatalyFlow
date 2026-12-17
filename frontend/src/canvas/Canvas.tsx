import {
  Background,
  BackgroundVariant,
  type Connection,
  Controls,
  type Edge,
  type OnEdgesChange,
  type OnNodesChange,
  ReactFlow,
  ViewportPortal,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { type DragEvent, useMemo } from "react";
import type { BlockType, PortType } from "../api/types";
import { BlockNode } from "./BlockNode";
import { blockLabel } from "./blockTypes";
import { type BlockNode as BlockNodeType, edgeId } from "./convert";
import { DRAG_TYPE } from "./Palette";
import { canConnect, inputAlreadyLinked, outputPortType } from "./ports";

const nodeTypes = { block: BlockNode };
const ACTIVE: Record<PortType, string> = { text: "var(--port-text)", document: "var(--port-doc)", data: "var(--port-tool)" };
const NODE_WIDTH = 180;

interface Props {
  nodes: BlockNodeType[];
  edges: Edge[];
  readOnly?: boolean;
  onNodesChange?: OnNodesChange<BlockNodeType>;
  onEdgesChange?: OnEdgesChange;
  onConnectEdge?: (edge: Edge) => void;
  onReject?: (reason: string) => void;
  onSelect?: (id: string | null) => void;
  onDropBlock?: (type: BlockType, position: { x: number; y: number }) => void;
}

/** 連線外觀：一般與工具類兩種顏色；來源跑完或在跑、目標正在跑時加上 live（資料正在流過）。 */
export function styleEdges(edges: Edge[], nodes: BlockNodeType[]): Edge[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  return edges.map((edge) => {
    const source = byId.get(edge.source);
    const target = byId.get(edge.target);
    const type = source
      ? outputPortType(source.data.blockType, edge.sourceHandle ?? "out", source.data.settings) ?? "text"
      : "text";
    const from = source?.data.step?.status;
    const live = (from === "done" || from === "running") && target?.data.step?.status === "running";
    const ran = from === "done" && Boolean(target?.data.step && target.data.step.status !== "pending");
    const classes = [type === "data" ? "tool" : "", live ? "live" : "", ran ? "ran" : ""].filter(Boolean);
    return {
      ...edge,
      className: classes.join(" ") || undefined,
      style: live || ran ? { stroke: ACTIVE[type] } : undefined,
    };
  });
}

/** 文件解析之後會切段：在畫布上畫一條虛線提醒。 */
function SegmentCuts({ nodes }: { nodes: BlockNodeType[] }) {
  const cuts = nodes.filter((n) => n.data.blockType === "doc_parse");
  return (
    <ViewportPortal>
      {cuts.map((node, i) => {
        const x = node.position.x + (node.measured?.width ?? NODE_WIDTH) + 30;
        return (
          <div key={node.id}>
            <div className="cut-line" style={{ transform: `translate(${x}px, 0)` }} />
            <div className="cut-label" style={{ transform: `translate(${x + 8}px, ${node.position.y - 34}px)` }}>
              第 {i + 2} 段：文件解析後切段
            </div>
          </div>
        );
      })}
    </ViewportPortal>
  );
}

export function Canvas({
  nodes,
  edges,
  readOnly = false,
  onNodesChange,
  onEdgesChange,
  onConnectEdge,
  onReject,
  onSelect,
  onDropBlock,
}: Props) {
  const flow = useReactFlow();
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);

  const styledEdges = useMemo(() => styleEdges(edges, nodes), [edges, nodes]);

  function connect(connection: Connection) {
    const source = byId.get(connection.source);
    const target = byId.get(connection.target);
    if (!source || !target) return;
    if (source.id === target.id) return onReject?.("積木不能接到自己。");
    const result = canConnect(
      source.data.blockType,
      connection.sourceHandle ?? "out",
      target.data.blockType,
      connection.targetHandle ?? "in",
      source.data.settings,
    );
    if (!result.ok) return onReject?.(result.reason);
    const link = {
      source: connection.source,
      source_port: connection.sourceHandle ?? "out",
      target: connection.target,
      target_port: connection.targetHandle ?? "in",
    };
    if (edges.some((e) => e.id === edgeId(link))) return;
    if (inputAlreadyLinked(edges, link.target, link.target_port)) {
      return onReject?.(`「${blockLabel(target.data.blockType, target.data.settings)}」的輸入已經接了一條連線；每個輸入只能接一條，請先刪除原本的連線。`);
    }
    onConnectEdge?.({
      id: edgeId(link),
      source: link.source,
      sourceHandle: link.source_port,
      target: link.target,
      targetHandle: link.target_port,
    });
  }

  function drop(event: DragEvent) {
    const type = event.dataTransfer.getData(DRAG_TYPE) as BlockType;
    if (!type || !onDropBlock) return;
    event.preventDefault();
    onDropBlock(type, flow.screenToFlowPosition({ x: event.clientX - 90, y: event.clientY - 40 }));
  }

  return (
    <div className="canvas-wrap" onDragOver={(e) => e.preventDefault()} onDrop={drop}>
      <ReactFlow<BlockNodeType>
        nodes={nodes}
        edges={styledEdges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={connect}
        onSelectionChange={({ nodes: selected }) => onSelect?.(selected[0]?.id ?? null)}
        nodesDraggable={!readOnly}
        nodesConnectable={!readOnly}
        elementsSelectable
        deleteKeyCode={readOnly ? null : ["Backspace", "Delete"]}
        fitView
        fitViewOptions={{ padding: 0.08, maxZoom: 1 }}
        minZoom={0.3}
        maxZoom={1.5}
        proOptions={{ hideAttribution: true }}
        colorMode="dark"
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1.2} color="#21344D" />
        <SegmentCuts nodes={nodes} />
        <Controls showInteractive={false} position="bottom-right" />
      </ReactFlow>
      <div className="legend" aria-label="連接埠型別">
        <span><i className="dot" style={{ background: "var(--port-doc)", color: "var(--port-doc)" }} />文件</span>
        <span><i className="dot" style={{ background: "var(--port-text)", color: "var(--port-text)" }} />文字</span>
        <span><i className="dot" style={{ background: "var(--port-tool)", color: "var(--port-tool)" }} />工具</span>
      </div>
    </div>
  );
}

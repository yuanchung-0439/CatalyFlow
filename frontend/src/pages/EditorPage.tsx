import {
  type Edge,
  ReactFlowProvider,
  addEdge,
  useEdgesState,
  useNodesState,
  useReactFlow,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { BlockType, KnowledgeBase, ValidationIssue } from "../api/types";
import { BLOCKS } from "../canvas/blockTypes";
import { Canvas } from "../canvas/Canvas";
import { type BlockNode, canvasFromSpec, newBlockId, removeBlock, specFromCanvas } from "../canvas/convert";
import { Palette } from "../canvas/Palette";
import { SettingsPanel } from "../canvas/SettingsPanel";

function withIssues(nodes: BlockNode[], issues: ValidationIssue[]): BlockNode[] {
  return nodes.map((node) => {
    const mine = issues.filter((i) => i.block_id === node.id);
    return { ...node, data: { ...node.data, issues: mine.length ? mine : undefined } };
  });
}

function Editor({ flowId }: { flowId: string }) {
  const flow = useReactFlow();
  const [nodes, setNodes, onNodesChange] = useNodesState<BlockNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [name, setName] = useState("");
  const [version, setVersion] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [topIssues, setTopIssues] = useState<ValidationIssue[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const toastTimer = useRef<number>();

  const notify = useCallback((message: string) => {
    setToast(message);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 4000);
  }, []);

  useEffect(() => {
    api
      .getFlow(flowId)
      .then((detail) => {
        const canvas = canvasFromSpec(detail.spec);
        setNodes(canvas.nodes);
        setEdges(canvas.edges);
        setName(detail.name);
        setVersion(detail.version);
        setLoaded(true);
      })
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : "無法載入這個流程。"));
    api.listModels().then(setModels).catch(() => setModels([]));
    api.listKnowledgeBases().then(setKnowledgeBases).catch(() => setKnowledgeBases([]));
  }, [flowId, setEdges, setNodes]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const selected = useMemo(() => nodes.find((n) => n.id === selectedId) ?? null, [nodes, selectedId]);

  function addBlock(type: BlockType, position?: { x: number; y: number }) {
    const taken = new Set(nodes.map((n) => n.id));
    const id = newBlockId(type, taken);
    const center = flow.screenToFlowPosition({ x: window.innerWidth / 2, y: window.innerHeight / 2 });
    const node: BlockNode = {
      id,
      type: "block",
      position: position ?? { x: center.x - 90 + (nodes.length % 4) * 24, y: center.y - 40 },
      data: { blockType: type, settings: { ...BLOCKS[type].defaults } },
      selected: true,
    };
    setNodes((current) => [...current.map((n) => ({ ...n, selected: false })), node]);
    setSelectedId(id);
    setDirty(true);
  }

  function updateSettings(id: string, settings: Record<string, unknown>) {
    setNodes((current) =>
      current.map((n) => (n.id === id ? { ...n, data: { ...n.data, settings, issues: undefined } } : n)),
    );
    setDirty(true);
  }

  function deleteBlock(id: string) {
    const next = removeBlock(nodes, edges, id);
    setNodes(next.nodes);
    setEdges(next.edges);
    setSelectedId(null);
    setDirty(true);
  }

  function applyIssues(issues: ValidationIssue[]) {
    setNodes((current) => withIssues(current, issues));
    setTopIssues(issues.filter((i) => !i.block_id || !nodes.some((n) => n.id === i.block_id)));
  }

  async function save() {
    setSaving(true);
    try {
      const spec = specFromCanvas(nodes, edges);
      const result = await api.saveFlow(flowId, spec, name);
      setVersion(result.version);
      setDirty(false);
      applyIssues([]);
      notify(`已儲存為第 ${result.version} 版。`);
    } catch (e) {
      if (e instanceof ApiError && e.issues) {
        applyIssues(e.issues);
        notify("還有問題需要處理，已標在對應的積木上。");
      } else {
        notify(e instanceof ApiError ? e.message : "儲存失敗，請再試一次。");
      }
    } finally {
      setSaving(false);
    }
  }

  async function check() {
    try {
      const { issues } = await api.validateFlow(flowId, specFromCanvas(nodes, edges));
      applyIssues(issues);
      notify(issues.length ? `找到 ${issues.length} 個問題，已標在畫布上。` : "檢查通過，可以儲存與執行。");
    } catch (e) {
      notify(e instanceof ApiError ? e.message : "檢查失敗，請再試一次。");
    }
  }

  function exportFlow() {
    if (dirty) return notify("請先儲存，匯出的是已儲存的版本。");
    window.location.href = api.exportFlowUrl(flowId, version);
  }

  if (loadError) {
    return (
      <section className="page">
        <h1>無法開啟流程</h1>
        <p className="lede">{loadError}</p>
        <Link className="btn" to="/flows">回到流程列表</Link>
      </section>
    );
  }

  return (
    <section className="page full" aria-label="畫布編輯器">
      <div className="editor">
        <div className="toolbar">
          <div className="title">
            <Link className="btn quiet" to="/flows" aria-label="回到流程列表">‹ 流程</Link>
            <input
              className="title-input"
              aria-label="流程名稱"
              value={name}
              onChange={(e) => (setName(e.target.value), setDirty(true))}
            />
            <span className={dirty ? "dirty" : undefined}>
              {loaded ? (dirty ? "有未儲存的變更" : `第 ${version} 版，已儲存`) : "載入中…"}
            </span>
          </div>
          <button className="btn" type="button" onClick={check} disabled={!loaded}>檢查流程</button>
          <button className="btn" type="button" onClick={exportFlow} disabled={!loaded}>匯出到 Langflow</button>
          <button className="btn primary" type="button" onClick={save} disabled={!loaded || saving}>
            {saving ? "儲存中…" : "儲存"}
          </button>
        </div>
        {topIssues.length > 0 && (
          <div className="error-banner issues-top" role="alert">
            {topIssues.map((i) => <div key={i.code + i.message}>{i.message}</div>)}
          </div>
        )}
        <div className="workspace">
          <Palette onAdd={(type) => addBlock(type)} />
          <div style={{ position: "relative", minWidth: 0, display: "grid" }}>
            <Canvas
              nodes={nodes}
              edges={edges}
              onNodesChange={(changes) => {
                onNodesChange(changes);
                if (changes.some((c) => c.type === "remove" || (c.type === "position" && c.dragging === false))) setDirty(true);
              }}
              onEdgesChange={(changes) => {
                onEdgesChange(changes);
                if (changes.some((c) => c.type === "remove")) setDirty(true);
              }}
              onConnectEdge={(edge) => (setEdges((current) => addEdge(edge, current)), setDirty(true))}
              onReject={notify}
              onSelect={setSelectedId}
              onDropBlock={addBlock}
            />
            {toast && <div className="toast" role="status">{toast}</div>}
          </div>
          {selected ? (
            <SettingsPanel
              key={selected.id}
              node={selected}
              models={models}
              knowledgeBases={knowledgeBases}
              onChange={(settings) => updateSettings(selected.id, settings)}
              onDelete={() => deleteBlock(selected.id)}
            />
          ) : (
            <aside className="inspector">
              <p className="inspector-empty">
                點一塊積木來設定它。從左邊把積木拖到畫布上，再從右側的圓點拉線接到下一塊。
                型別不符的線接不上去，畫面上方會說明原因。
              </p>
            </aside>
          )}
        </div>
      </div>
    </section>
  );
}

export function EditorPage() {
  const { id } = useParams();
  return (
    <ReactFlowProvider>
      <Editor flowId={id!} />
    </ReactFlowProvider>
  );
}

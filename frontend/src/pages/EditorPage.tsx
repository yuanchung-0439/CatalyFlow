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
import type { Batch, BlockType, KnowledgeBase, StepStatus, ValidationIssue } from "../api/types";
import { BLOCKS } from "../canvas/blockTypes";
import { Canvas } from "../canvas/Canvas";
import { type BlockNode, canvasFromSpec, newBlockId, removeBlock, specFromCanvas } from "../canvas/convert";
import { executionOrder } from "../canvas/order";
import { Palette } from "../canvas/Palette";
import { summarizeCalls } from "../canvas/calls";
import { toRunStep, useRunProgress } from "../canvas/RunOverlay";
import { SettingsPanel } from "../canvas/SettingsPanel";
import { createDirtyTracker, guardLeave, setUnsavedChanges } from "../unsaved";
import { PromoteDialog } from "../components/PromoteDialog";
import { VersionsDialog } from "../components/VersionsDialog";
import { RunDialog } from "../components/RunDialog";
import { StatusBadge, statusLabel } from "../components/StatusBadge";
import { batchActive } from "../batch";

const PROGRESS_CLASS: Partial<Record<StepStatus, string>> = {
  done: "done",
  running: "run",
  failed: "fail",
  skipped: "skip",
  awaiting_approval: "review",
  rejected: "fail",
  blocked: "fail",
};

function withIssues(nodes: BlockNode[], issues: ValidationIssue[]): BlockNode[] {
  return nodes.map((node) => {
    const mine = issues.filter((i) => i.block_id === node.id);
    return { ...node, data: { ...node.data, issues: mine.length ? mine : undefined } };
  });
}

interface ActiveRun {
  runIds: string[];
  batchId: string | null;
  names: string[];
  index: number;
}

function useBatch(batchId: string | null): Batch | null {
  const [batch, setBatch] = useState<Batch | null>(null);
  useEffect(() => {
    if (!batchId) return setBatch(null);
    let timer: number | undefined;
    let active = true;
    const load = () =>
      api
        .getBatch(batchId)
        .then((b) => {
          if (!active) return;
          setBatch(b);
          if (batchActive(b.stats)) timer = window.setTimeout(load, 3000);
        })
        .catch(() => {
          if (active) timer = window.setTimeout(load, 5000);
        });
    load();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [batchId]);
  return batch;
}

function Editor({ flowId }: { flowId: string }) {
  const flow = useReactFlow();
  const [nodes, setNodes, onNodesChange] = useNodesState<BlockNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [name, setName] = useState("");
  const [version, setVersion] = useState(0);
  const [liveVersion, setLiveVersion] = useState<number | null>(null);
  const [promoting, setPromoting] = useState(false);
  const [showVersions, setShowVersions] = useState(false);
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
  const tracker = useRef(createDirtyTracker()).current;
  const markDirty = useCallback(() => {
    tracker.changed();
    setDirty(true);
  }, [tracker]);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [activeRun, setActiveRun] = useState<ActiveRun | null>(null);
  const runId = activeRun ? activeRun.runIds[activeRun.index] : null;
  const blockIds = useMemo(() => nodes.map((n) => n.id), [nodes]);
  const progress = useRunProgress(runId, blockIds);
  const batch = useBatch(activeRun?.batchId ?? null);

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
        setLiveVersion(detail.live_version);
        setLoaded(true);
      })
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : "無法載入這個流程。"));
    api.listModels().then(setModels).catch(() => setModels([]));
    api.listKnowledgeBases().then(setKnowledgeBases).catch(() => setKnowledgeBases([]));
  }, [flowId, setEdges, setNodes]);

  useEffect(() => {
    setUnsavedChanges(dirty);
    return () => setUnsavedChanges(false);
  }, [dirty]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const displayNodes = useMemo(() => {
    if (!progress) return nodes;
    const callees = summarizeCalls(progress.calls);
    return nodes.map((n) => ({
      ...n,
      data: {
        ...n.data,
        step: progress.steps[n.id] ? toRunStep(n.id, progress.steps[n.id]) : undefined,
        calls: callees[n.id],
      },
    }));
  }, [nodes, progress]);
  const selected = useMemo(
    () => displayNodes.find((n) => n.id === selectedId) ?? null,
    [displayNodes, selectedId],
  );
  // 排程觸發的流程也能手動執行：輸入類型照排程積木（收件匣檔案 → 上傳檔案）
  const start = nodes.find((n) => n.data.blockType === "input" || n.data.blockType === "schedule");
  const inputKind = start?.data.settings.kind === "file" ? "file" : "text";

  function openRun() {
    if (dirty) return notify("請先儲存，執行的是已儲存的版本。");
    setDialogOpen(true);
  }

  async function startRun(input: { text: string } | { files: File[] }) {
    const result = await api.startRun(flowId, input, version);
    const names = "files" in input ? input.files.map((f) => f.name) : [input.text.slice(0, 30)];
    setActiveRun({ runIds: result.run_ids, batchId: result.batch_id, names, index: 0 });
    setDialogOpen(false);
  }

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
    markDirty();
  }

  function updateSettings(id: string, settings: Record<string, unknown>) {
    setNodes((current) =>
      current.map((n) => (n.id === id ? { ...n, data: { ...n.data, settings, issues: undefined } } : n)),
    );
    markDirty();
  }

  function deleteBlock(id: string) {
    const next = removeBlock(nodes, edges, id);
    setNodes(next.nodes);
    setEdges(next.edges);
    setSelectedId(null);
    markDirty();
  }

  function applyIssues(issues: ValidationIssue[]) {
    setNodes((current) => withIssues(current, issues));
    setTopIssues(issues.filter((i) => !i.block_id || !nodes.some((n) => n.id === i.block_id)));
  }

  async function save() {
    setSaving(true);
    try {
      const spec = specFromCanvas(nodes, edges);
      const token = tracker.beginSave();
      const result = await api.saveFlow(flowId, spec, name, version);
      setVersion(result.version);
      setDirty(tracker.finishSave(token));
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

  function openPromote() {
    if (dirty) return notify("請先儲存，設為上線版的是已儲存的版本。");
    setPromoting(true);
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
            <Link
              className="btn quiet"
              to="/flows"
              aria-label="回到流程列表"
              onClick={guardLeave}
            >
              ‹ 流程
            </Link>
            <input
              className="title-input"
              aria-label="流程名稱"
              value={name}
              onChange={(e) => (setName(e.target.value), markDirty())}
            />
            {liveVersion !== null && (
              <span className="chip live-version" title="排程與 Webhook 只執行上線版">上線版 v{liveVersion}</span>
            )}
            <span className={dirty ? "dirty" : undefined}>
              {loaded ? (dirty ? "有未儲存的變更" : `第 ${version} 版，已儲存`) : "載入中…"}
            </span>
            <button className="link-btn" type="button" onClick={() => setShowVersions(true)} disabled={!loaded}>
              版本紀錄
            </button>
          </div>
          <button className="btn" type="button" onClick={check} disabled={!loaded}>檢查流程</button>
          <button className="btn" type="button" onClick={exportFlow} disabled={!loaded}>匯出到 Langflow</button>
          <button className="btn" type="button" onClick={save} disabled={!loaded || saving}>
            {saving ? "儲存中…" : "儲存"}
          </button>
          <button className="btn" type="button" onClick={openPromote}
            disabled={!loaded || (!dirty && version === liveVersion)}
            title={version === liveVersion && !dirty ? `第 ${version} 版已經是上線版` : undefined}>
            設為上線版
          </button>
          <button className="btn primary" type="button" onClick={openRun} disabled={!loaded}>執行</button>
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
              nodes={displayNodes}
              edges={edges}
              onNodesChange={(changes) => {
                onNodesChange(changes);
                if (changes.some((c) => c.type === "remove" || (c.type === "position" && c.dragging === false))) markDirty();
              }}
              onEdgesChange={(changes) => {
                onEdgesChange(changes);
                if (changes.some((c) => c.type === "remove")) markDirty();
              }}
              onConnectEdge={(edge) => (setEdges((current) => addEdge(edge, current)), markDirty())}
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
        {activeRun && progress && (
          <div className="runbar" role="status">
            <StatusBadge status={progress.status} />
            <div className="progress" aria-label="積木進度">
              {executionOrder(specFromCanvas(nodes, edges)).map((id) => {
                const status = progress.steps[id]?.status;
                return <i key={id} className={status ? PROGRESS_CLASS[status] ?? "" : ""} />;
              })}
            </div>
            {activeRun.runIds.length > 1 ? (
              <select
                className="select"
                aria-label="切換文件"
                value={activeRun.index}
                onChange={(e) => setActiveRun({ ...activeRun, index: Number(e.target.value) })}
              >
                {activeRun.names.map((name, i) => {
                  const status = batch?.runs.find((r) => r.id === activeRun.runIds[i])?.status;
                  const mark = statusLabel(status ?? "queued");
                  return <option key={i} value={i}>{name}（{mark}）</option>;
                })}
              </select>
            ) : (
              <span className="meta">{activeRun.names[0]}</span>
            )}
            {batch && (
              <span className="meta">
                批次 {batch.stats.done + batch.stats.failed} / {batch.stats.total}，{batch.stats.failed} 份失敗
              </span>
            )}
            {progress.error && <span className="error">{progress.error}</span>}
            <Link to={activeRun.batchId ? `/batches/${activeRun.batchId}` : `/runs/${runId}`} style={{ marginLeft: "auto" }} onClick={guardLeave}>
              在執行紀錄中查看
            </Link>
            <button className="btn quiet" type="button" onClick={() => setActiveRun(null)}>結束檢視</button>
          </div>
        )}
      </div>
      {dialogOpen && <RunDialog kind={inputKind} onSubmit={startRun} onClose={() => setDialogOpen(false)} />}
      {showVersions && <VersionsDialog flowId={flowId} onClose={() => setShowVersions(false)} />}
      {promoting && (
        <PromoteDialog
          flowId={flowId}
          version={version}
          liveVersion={liveVersion}
          onClose={() => setPromoting(false)}
          onPromoted={(promoted) => {
            setLiveVersion(promoted);
            setPromoting(false);
            notify(`第 ${promoted} 版已設為上線版。`);
          }}
        />
      )}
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

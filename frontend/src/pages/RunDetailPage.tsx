import { ReactFlowProvider } from "@xyflow/react";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { RunDetail } from "../api/types";
import { blockLabel } from "../canvas/blockTypes";
import { Canvas } from "../canvas/Canvas";
import { summarizeCalls } from "../canvas/calls";
import { canvasFromSpec } from "../canvas/convert";
import { toRunStep, useRunProgress } from "../canvas/RunOverlay";
import { SettingsPanel } from "../canvas/SettingsPanel";
import { CallList } from "../components/CallList";
import { StatusBadge } from "../components/StatusBadge";
import { StepTimeline } from "../components/StepTimeline";
import { duration, relativeTime, runDuration } from "../format";

function Detail({ runId }: { runId: string }) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    api.getRun(runId).then(setRun).catch((e) => setError(e instanceof ApiError ? e.message : "無法載入這筆執行。"));
  }, [runId]);

  const live = run && (run.status === "queued" || run.status === "running");
  const blockIds = useMemo(() => run?.spec.blocks.map((b) => b.id) ?? [], [run]);
  const progress = useRunProgress(live ? runId : null, blockIds);

  useEffect(() => {
    if (progress && (progress.status === "done" || progress.status === "failed")) {
      api.getRun(runId).then(setRun).catch(() => undefined);
    }
  }, [progress?.status, runId]);

  const calls = progress?.calls.length ? progress.calls : run?.calls ?? [];
  const nodes = useMemo(() => {
    if (!run) return [];
    const steps = new Map(run.steps.map((s) => [s.block_id, s]));
    const callees = summarizeCalls(calls);
    return canvasFromSpec(run.spec).nodes.map((n) => {
      const liveStep = progress?.steps[n.id];
      const step = liveStep && liveStep.status !== "pending" ? toRunStep(n.id, liveStep) : steps.get(n.id);
      return { ...n, selected: n.id === selectedId, data: { ...n.data, step, calls: callees[n.id] } };
    });
  }, [run, progress, selectedId, calls]);
  const edges = useMemo(() => (run ? canvasFromSpec(run.spec).edges : []), [run]);

  if (error) {
    return (
      <section className="page">
        <h1>找不到這筆執行</h1>
        <p className="lede">{error}</p>
        <Link className="btn" to="/runs">回到執行紀錄</Link>
      </section>
    );
  }
  if (!run) return <section className="page loading">載入中…</section>;

  const status = progress?.status ?? run.status;
  const selected = nodes.find((n) => n.id === selectedId) ?? null;
  const labels = new Map(run.spec.blocks.map((b) => [b.id, blockLabel(b.type, b.settings)]));
  const steps = nodes.flatMap((n) => (n.data.step ? [n.data.step] : []));

  return (
    <section className="page full">
      <div className="run-detail">
        <div className="left">
          <div className="summary">
            <div className="head-row" style={{ margin: 0 }}>
              <div>
                <h1>{run.input_name}</h1>
                <p className="muted" style={{ margin: 0 }}>
                  <Link to={`/flows/${run.flow_id}`}>{run.flow_name}</Link> 第 {run.version} 版，
                  {relativeTime(run.created_at)}開始，耗時 {duration(runDuration(run.started_at, run.finished_at))}
                  {run.batch_id && (
                    <>，<Link to={`/batches/${run.batch_id}`}>查看整個批次</Link></>
                  )}
                </p>
              </div>
              <StatusBadge status={status} />
            </div>
            {status === "failed" && (progress?.error ?? run.error) && (
              <div className="alert" style={{ margin: 0 }}><b>執行失敗</b>{progress?.error ?? run.error}</div>
            )}
          </div>
          <div className="canvas-host">
            <ReactFlowProvider>
              <Canvas nodes={nodes} edges={edges} readOnly onSelect={setSelectedId} />
            </ReactFlowProvider>
          </div>
          <div className="below">
            <div>
              <h2>每塊積木的耗時</h2>
              <StepTimeline spec={run.spec} steps={steps} />
            </div>
            {calls.length > 0 && (
              <div>
                <h2>Agent 之間的委派</h2>
                <CallList calls={calls} labels={labels} />
              </div>
            )}
            <div>
              <h2>輸出</h2>
              {run.outputs.length ? (
                <div className="outputs">
                  {run.outputs.map((o) => (
                    <div className="output-block" key={o.block_id}>
                      <header>{labels.get(o.block_id) ?? o.block_id}</header>
                      <pre>{o.content}</pre>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="muted">{status === "done" ? "這次執行沒有走到任何輸出積木。" : "執行完成後會顯示在這裡。"}</p>
              )}
            </div>
          </div>
        </div>
        {selected ? (
          <SettingsPanel key={selected.id} node={selected} models={[]} knowledgeBases={[]} readOnly onChange={() => undefined} onDelete={() => undefined} />
        ) : (
          <aside className="inspector">
            <p className="inspector-empty">點一塊積木，看這一步的輸出、錯誤與耗時。</p>
          </aside>
        )}
      </div>
    </section>
  );
}

export function RunDetailPage() {
  const { id } = useParams();
  return <Detail key={id} runId={id!} />;
}

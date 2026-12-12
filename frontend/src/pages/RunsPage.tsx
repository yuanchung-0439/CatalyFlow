import { Fragment, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { FlowSummary, Run, RunDetail, RunStatus } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { StepTimeline } from "../components/StepTimeline";
import { duration, relativeTime, runDuration } from "../format";

const STATUS_FILTERS: { value: string; label: string }[] = [
  { value: "", label: "全部" },
  { value: "running", label: "執行中" },
  { value: "done", label: "完成" },
  { value: "failed", label: "失敗" },
];

type Row = { kind: "run"; run: Run } | { kind: "batch"; batchId: string; runs: Run[] };

function groupRows(runs: Run[]): Row[] {
  const rows: Row[] = [];
  const batches = new Map<string, Run[]>();
  for (const run of runs) {
    if (!run.batch_id) {
      rows.push({ kind: "run", run });
      continue;
    }
    if (!batches.has(run.batch_id)) {
      batches.set(run.batch_id, []);
      rows.push({ kind: "batch", batchId: run.batch_id, runs: batches.get(run.batch_id)! });
    }
    batches.get(run.batch_id)!.push(run);
  }
  return rows;
}

function BatchBar({ runs }: { runs: Run[] }) {
  const count = (s: RunStatus) => runs.filter((r) => r.status === s).length;
  const pct = (n: number) => `${(n / runs.length) * 100}%`;
  return (
    <>
      <span className="mini-bar">
        <i style={{ width: pct(count("done")), background: "var(--st-done)" }} />
        <i style={{ width: pct(count("failed")), background: "var(--st-fail)" }} />
        <i style={{ width: pct(count("running")), background: "var(--st-run)" }} />
      </span>
      {count("done")} 完成{count("failed") ? `，${count("failed")} 失敗` : ""}
    </>
  );
}

function DetailPanel({ runId }: { runId: string }) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    setRun(null);
    setError(null);
    api
      .getRun(runId)
      .then((r) => active && setRun(r))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : "無法載入這筆執行。"));
    return () => {
      active = false;
    };
  }, [runId]);
  if (error) return <div className="panel detail"><div className="error-banner" role="alert">{error}</div></div>;
  if (!run) return <div className="panel detail loading">載入中…</div>;
  const failedStep = run.steps.find((s) => s.status === "failed");
  const failedBlock = run.spec.blocks.find((b) => b.id === failedStep?.block_id);
  return (
    <div className="panel detail">
      <h2>{run.input_name}</h2>
      <p className="meta">{run.flow_name}第 {run.version} 版，{relativeTime(run.created_at)}</p>
      {run.status === "failed" && (
        <div className="alert">
          <b>{failedBlock ? `「${(failedBlock.settings.label as string) || failedBlock.type}」失敗` : "執行失敗"}</b>
          {run.error}
        </div>
      )}
      <StepTimeline spec={run.spec} steps={run.steps} />
      <Link className="btn" to={`/runs/${run.id}`}>在畫布上查看</Link>
    </div>
  );
}

export function RunsPage() {
  const [params, setParams] = useSearchParams();
  const flowId = params.get("flow_id") ?? "";
  const status = params.get("status") ?? "";
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [flows, setFlows] = useState<FlowSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => {
    api.listFlows().then(setFlows).catch(() => setFlows([]));
  }, []);

  useEffect(() => {
    let timer: number | undefined;
    let active = true;
    const load = () =>
      api
        .listRuns({ flow_id: flowId || undefined, status: status || undefined, limit: 100 })
        .then((list) => {
          if (!active) return;
          setRuns(list);
          setError(null);
          if (list.some((r) => r.status === "queued" || r.status === "running")) timer = window.setTimeout(load, 3000);
        })
        .catch((e) => active && setError(e instanceof ApiError ? e.message : "無法載入執行紀錄。"));
    load();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [flowId, status]);

  const rows = useMemo(() => groupRows(runs ?? []), [runs]);

  function setFilter(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
  }

  function runRow(run: Run, child = false) {
    return (
      <tr
        key={run.id}
        className={child ? "batch-kids" : undefined}
        style={selected === run.id ? { outline: "2px solid var(--catalyst-soft)" } : undefined}
        onClick={() => setSelected(run.id)}
      >
        <td><button className="link-button" type="button" onClick={() => setSelected(run.id)}>{run.input_kind === "text" ? `「${run.input_name}」` : run.input_name}</button></td>
        <td className="hide-sm">{child ? "" : `${run.flow_name} v${run.version}`}</td>
        <td><StatusBadge status={run.status} /></td>
        <td className="num hide-sm">{duration(runDuration(run.started_at, run.finished_at))}</td>
        <td className="hide-sm">{relativeTime(run.created_at)}</td>
      </tr>
    );
  }

  return (
    <section className="page" aria-labelledby="runs-title">
      <div className="head-row">
        <div>
          <h1 id="runs-title">執行紀錄</h1>
          <p className="lede">一份文件或一筆輸入就是一次執行；一次上傳多份文件會建立一個批次。</p>
        </div>
      </div>
      <div className="filters">
        <select className="select" aria-label="流程" value={flowId} onChange={(e) => setFilter("flow_id", e.target.value)}>
          <option value="">所有流程</option>
          {flows.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
        </select>
        <div className="seg-ctl" role="group" aria-label="狀態">
          {STATUS_FILTERS.map((f) => (
            <button key={f.value} type="button" aria-pressed={status === f.value} onClick={() => setFilter("status", f.value)}>
              {f.label}
            </button>
          ))}
        </div>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="runs-layout">
        <div className="panel">
          {runs === null ? (
            <p className={error ? "muted" : "loading"}>{error ? "執行紀錄沒有載入，請確認後端正在執行後重新整理。" : "載入中…"}</p>
          ) : runs.length === 0 ? (
            <div className="empty">
              <h2>沒有符合的執行</h2>
              <p>打開一個流程，按「執行」開始第一次執行。</p>
            </div>
          ) : (
            <table className="table">
              <thead>
                <tr><th>輸入</th><th className="hide-sm">流程</th><th>狀態</th><th className="num hide-sm">耗時</th><th className="hide-sm">開始</th></tr>
              </thead>
              <tbody>
                {rows.map((row) =>
                  row.kind === "run" ? (
                    runRow(row.run)
                  ) : (
                    <Fragment key={row.batchId}>
                      <tr className="batch-row">
                        <td><Link to={`/batches/${row.batchId}`}><b>批次，{row.runs.length} 份文件</b></Link></td>
                        <td className="hide-sm">{row.runs[0].flow_name} v{row.runs[0].version}</td>
                        <td><BatchBar runs={row.runs} /></td>
                        <td className="num hide-sm" />
                        <td className="hide-sm">{relativeTime(row.runs[row.runs.length - 1].created_at)}</td>
                      </tr>
                      {row.runs.map((run) => runRow(run, true))}
                    </Fragment>
                  ),
                )}
              </tbody>
            </table>
          )}
        </div>
        {selected ? (
          <DetailPanel runId={selected} />
        ) : (
          <div className="panel detail muted">點一筆執行，在這裡看每塊積木的耗時與錯誤原因。</div>
        )}
      </div>
    </section>
  );
}

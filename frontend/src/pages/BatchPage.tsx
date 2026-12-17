import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { Batch } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { batchActive, batchBreakdown, batchSettled } from "../batch";
import { duration, relativeTime, runDuration } from "../format";

export function BatchPage() {
  const { id } = useParams();
  const [batch, setBatch] = useState<Batch | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let timer: number | undefined;
    let active = true;
    const load = () =>
      api
        .getBatch(id!)
        .then((b) => {
          if (!active) return;
          setBatch(b);
          if (batchActive(b.stats)) timer = window.setTimeout(load, 3000);
        })
        .catch((e) => active && setError(e instanceof ApiError ? e.message : "無法載入這個批次。"));
    load();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [id]);

  if (error) return <section className="page"><h1>找不到這個批次</h1><p className="lede">{error}</p></section>;
  if (!batch) return <section className="page loading">載入中…</section>;
  const { stats } = batch;
  const breakdown = batchBreakdown(stats);
  const pct = (n: number) => `${(n / Math.max(1, stats.total)) * 100}%`;

  return (
    <section className="page" aria-labelledby="batch-title">
      <div className="head-row">
        <div>
          <h1 id="batch-title">批次，{stats.total} 份文件</h1>
          <p className="lede">
            {batch.runs[0]?.flow_name} 第 {batch.runs[0]?.version} 版，{relativeTime(batch.created_at)}建立。
            已處理 {batchSettled(stats)} / {stats.total}{breakdown && `（${breakdown}）`}。
          </p>
        </div>
        <Link className="btn" to="/runs">全部執行紀錄</Link>
      </div>
      <div className="panel" style={{ padding: "16px 18px", marginBottom: 16 }}>
        <span className="mini-bar" style={{ width: "100%", height: 10 }}>
          <i style={{ width: pct(stats.done), background: "var(--st-done)" }} />
          <i style={{ width: pct(stats.failed), background: "var(--st-fail)" }} />
          <i style={{ width: pct(stats.awaiting_approval ?? 0), background: "var(--catalyst)" }} />
          <i style={{ width: pct(stats.rejected ?? 0), background: "var(--port-doc)" }} />
          <i style={{ width: pct(stats.blocked ?? 0), background: "var(--ink)" }} />
          <i style={{ width: pct(stats.running), background: "var(--st-run)" }} />
        </span>
      </div>
      <div className="panel table-scroll" tabIndex={0} role="region" aria-label="批次文件">
        <table className="table">
          <thead><tr><th>文件</th><th>狀態</th><th className="num">耗時</th><th className="hide-sm">錯誤</th></tr></thead>
          <tbody>
            {batch.runs.map((run) => (
              <tr key={run.id}>
                <td><Link to={`/runs/${run.id}`}>{run.input_name}</Link></td>
                <td><StatusBadge status={run.status} /></td>
                <td className="num">{duration(runDuration(run.started_at, run.finished_at))}</td>
                <td className="hide-sm kb-doc-error">{run.error}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

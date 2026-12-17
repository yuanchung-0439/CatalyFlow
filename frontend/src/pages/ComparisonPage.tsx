import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { ComparisonDetail, ComparisonRow, ComparisonSide, ComparisonStats, FlowDetail, ScoreMode } from "../api/types";
import { blockLabel } from "../canvas/blockTypes";
import { PromoteDialog } from "../components/PromoteDialog";
import { StatusBadge } from "../components/StatusBadge";
import { lineDiff } from "../lineDiff";

const percentage = new Intl.NumberFormat("zh-TW", { style: "percent", maximumFractionDigits: 1 });
const seconds = new Intl.NumberFormat("zh-TW", { maximumFractionDigits: 1 });
const scoreLabels: Record<ScoreMode, string> = { exact: "完全相符", contains: "包含關鍵字", judge: "由模型判斷" };

function VersionMetrics({ label, version, live, stats }: { label: string; version: number; live: boolean; stats: ComparisonStats }) {
  return (
    <div className="metric">
      <h2>版本 {label} · v{version}{live && "（上線版）"}</h2>
      <strong className="score">{percentage.format(stats.accuracy)}</strong>
      <span className="muted">正確率 · 平均耗時 {seconds.format(stats.avg_ms / 1000)} 秒</span>
      <span className="muted">無法評分 {stats.unscorable} 筆</span>
      {stats.execution_failed > 0 && (
        <span className="muted">
          執行失敗 {stats.execution_failed} 筆{stats.execution_failed_without_expected > 0 && `（其中 ${stats.execution_failed_without_expected} 筆無預期答案）`}
        </span>
      )}
    </div>
  );
}

function SideStatus({ side }: { side: ComparisonSide }) {
  if (side.assessment === "execution_failed") return <StatusBadge status="failed" label="執行失敗" />;
  if (side.assessment === "pending") return <StatusBadge status="pending" label="等待結果" />;
  if (side.assessment === "unscorable" || side.passed === null) return <StatusBadge status="skipped" label="無法評分" />;
  return <StatusBadge status={side.passed ? "done" : "failed"} label={side.passed ? "通過" : "不通過"} />;
}

function SideResult({ side }: { side: ComparisonSide }) {
  return (
    <td>
      <div className="case-output">{side.output ?? "—"}</div>
      <SideStatus side={side} />
      <span className="muted case-time">耗時 {side.elapsed_ms === null ? "—" : `${seconds.format(side.elapsed_ms / 1000)} 秒`}</span>
      {side.assessment === "execution_failed" && <div><Link to={`/runs/${side.run_id}`}>查看執行</Link></div>}
    </td>
  );
}

function OutputDiff({ a, b }: { a: string; b: string }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>逐行差異</summary>
      {open && (
        <div className="diff" aria-label="負號為刪除，正號為新增">
          {lineDiff(a, b).map(({ kind, text }, index) => (
            <span key={index} className={kind}>{kind === "removed" ? "− " : kind === "added" ? "+ " : " "}{text}</span>
          ))}
        </div>
      )}
    </details>
  );
}

function CaseRow({ row }: { row: ComparisonRow }) {
  const { a, b, regression } = row;
  const improvement = a.passed === false && b.passed === true;
  const missingAssessment = a.assessment === "unscorable" || b.assessment === "unscorable"
    || a.assessment === "pending" || b.assessment === "pending"
    || (a.assessment === "execution_failed" && row.case.expected === null)
    || (b.assessment === "execution_failed" && row.case.expected === null);
  const unchanged = missingAssessment ? "無法判定" : "無變化";

  return (
    <tr className={regression ? "case-regression" : undefined}>
      <td><div className="case-output">{row.case.input_file ?? row.case.input_text ?? "—"}</div></td>
      <td><div className="case-output">{row.case.expected ?? "未填預期答案"}</div></td>
      <SideResult side={a} />
      <SideResult side={b} />
      <td>
        {regression ? <StatusBadge status="failed" label="退步" />
          : improvement ? <StatusBadge status="done" label="進步" /> : <span className="muted">{unchanged}</span>}
        {(a.output !== b.output || (regression && a.output !== null)) && <OutputDiff a={a.output ?? ""} b={b.output ?? ""} />}
      </td>
    </tr>
  );
}

function ComparisonResults({ id }: { id: string }) {
  const [comparison, setComparison] = useState<ComparisonDetail | null>(null);
  const [flow, setFlow] = useState<FlowDetail | null>(null);
  const [testSetName, setTestSetName] = useState("");
  const [error, setError] = useState("");
  const [contextError, setContextError] = useState("");
  const [retry, setRetry] = useState(0);
  const [contextRetry, setContextRetry] = useState(0);
  const [promoting, setPromoting] = useState(false);
  const [promoted, setPromoted] = useState<number | null>(null);
  const polling = useRef(false);

  useEffect(() => {
    let active = true;
    let timer: number;
    async function load() {
      try {
        const result = await api.getComparison(id);
        if (!active) return;
        setComparison(result);
        setError("");
        polling.current = result.status === "running";
      } catch (error) {
        if (!active) return;
        setError(error instanceof ApiError ? error.message : "無法載入比較結果，請重新載入。");
      }
      if (polling.current) timer = window.setTimeout(load, 3000);
    }
    void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [id, retry]);

  const flowId = comparison?.flow_id;
  const versionB = comparison?.version_b;
  const testSetId = comparison?.test_set_id;

  useEffect(() => {
    if (!flowId || !testSetId || versionB === undefined) return;
    let active = true;
    void Promise.allSettled([api.getFlow(flowId, versionB), api.getTestSet(testSetId)]).then(([flowResult, setResult]) => {
      if (!active) return;
      if (flowResult.status === "fulfilled") setFlow(flowResult.value);
      if (setResult.status === "fulfilled") setTestSetName(setResult.value.name);
      const messages = [];
      if (flowResult.status === "rejected") messages.push("無法取得流程與上線版本，請重新載入流程資料。");
      if (setResult.status === "rejected") messages.push("無法取得測試集名稱，請重新載入測試集資料。");
      setContextError(messages.join(""));
    });
    return () => { active = false; };
  }, [flowId, testSetId, versionB, contextRetry]);

  const back = comparison ? `/tests?${new URLSearchParams({ flow: comparison.flow_id })}` : "/tests";
  const running = comparison?.status === "running";
  const summary = running ? null : comparison?.summary;
  const output = flow?.spec.blocks.find((block) => block.id === comparison?.output_block_id);
  const liveVersion = promoted ?? flow?.live_version ?? null;

  return (
    <section className="page" aria-labelledby="comparison-results-title">
      <div className="head-row">
        <div>
          <h1 id="comparison-results-title">比較結果</h1>
          {comparison && (
            <p className="lede">
              {[flow?.name, testSetName, `v${comparison.version_a} 與 v${comparison.version_b}`,
                scoreLabels[comparison.scoring.mode], output && blockLabel(output.type, output.settings)].filter(Boolean).join(" · ")}
            </p>
          )}
        </div>
        <div className="actions">
          <Link className="btn" to={back} style={{ textDecoration: "none" }}>返回測試比較</Link>
          {summary && comparison && (
            <button className="btn primary" type="button" disabled={!flow || comparison.version_b === liveVersion} onClick={() => setPromoting(true)}>
              {comparison.version_b === liveVersion ? `v${liveVersion} 已上線` : "設為上線版"}
            </button>
          )}
        </div>
      </div>
      <div className="stack">
        {promoted !== null && <div className="notice good" role="status">已將 v{promoted} 設為上線版。</div>}
        {error && (
          <div className="notice warn" role="alert">
            {error} <button className="btn" type="button" onClick={() => setRetry((count) => count + 1)}>重新載入</button>
          </div>
        )}
        {contextError && (
          <div className="notice warn" role="alert">
            {contextError} <button className="btn" type="button" onClick={() => setContextRetry((count) => count + 1)}>重新載入資料</button>
          </div>
        )}
        {!comparison && !error && <p className="empty">載入比較結果…</p>}
        {comparison && running && (
          <section className="panel panel-pad" aria-labelledby="comparison-progress-title">
            <div className="panel-heading">
              <h2 id="comparison-progress-title">比較進行中</h2>
              <span className="muted">
                已執行 {comparison.progress.finished}/{comparison.progress.total}，已評分 {comparison.progress.scored}/{comparison.progress.total}
              </span>
            </div>
            {/* 評分排在所有執行之後，進度條同時計入執行與評分，才不會長時間停在 0 */}
            <progress className="comparison-progress" aria-label="比較進度"
              value={comparison.progress.finished + comparison.progress.scored} max={comparison.progress.total * 2} />
          </section>
        )}
        {comparison && !running && !summary && (
          <div className="panel panel-pad"><h2>尚無比較結果</h2><p>請返回測試比較選擇測試集和版本，再次開始比較。</p></div>
        )}
        {comparison && summary && (
          <>
            <section className="panel panel-pad" aria-labelledby="comparison-summary-title">
              <h2 id="comparison-summary-title">兩版表現</h2>
              <div className="comparison-scores">
                <VersionMetrics label="A" version={comparison.version_a} live={comparison.version_a === liveVersion} stats={summary.a} />
                <VersionMetrics label="B" version={comparison.version_b} live={comparison.version_b === liveVersion} stats={summary.b} />
              </div>
              <div className="chips">
                <span className="chip"><StatusBadge status="failed" label={`退步 ${summary.regressions} 筆`} /></span>
                <span className="chip"><StatusBadge status="done" label={`進步 ${summary.improvements} 筆`} /></span>
              </div>
            </section>
            <section className="panel panel-pad" aria-labelledby="case-title">
              <div className="panel-heading"><h2 id="case-title">逐筆結果</h2><span className="muted">退步案例排在最前面</span></div>
              <div className="table-scroll" role="region" aria-label="逐筆比較結果" tabIndex={0}>
                <table className="table case-table">
                  <thead><tr>
                    <th scope="col" style={{ width: "20%" }}>輸入</th><th scope="col" style={{ width: "16%" }}>預期</th>
                    <th scope="col">A（v{comparison.version_a}）的輸出與結果</th><th scope="col">B（v{comparison.version_b}）的輸出與結果</th>
                    <th scope="col" style={{ width: "19%" }}>變化</th>
                  </tr></thead>
                  <tbody>{[...comparison.items].sort((a, b) => Number(b.regression) - Number(a.regression) || a.case.position - b.case.position)
                    .map((row) => <CaseRow key={row.case.id} row={row} />)}</tbody>
                </table>
              </div>
            </section>
          </>
        )}
      </div>
      {promoting && comparison && flow && (
        <PromoteDialog flowId={comparison.flow_id} version={comparison.version_b} liveVersion={liveVersion}
          onClose={() => setPromoting(false)} onPromoted={(version) => { setPromoted(version); setPromoting(false); }} />
      )}
    </section>
  );
}

export function ComparisonPage() {
  const { id } = useParams<{ id: string }>();
  return id ? <ComparisonResults key={id} id={id} /> : null;
}

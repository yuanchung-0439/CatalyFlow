import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { Dashboard, FlowStats, FlowSummary, OllamaStatus, Run } from "../api/types";
import { EnergyFigure } from "../components/EnergyFigure";
import { StatusBadge } from "../components/StatusBadge";
import { duration, relativeTime, runDuration } from "../format";

const MODEL_ROLES: Record<string, string> = {
  "breeze2:8b": "Agent、分類",
  "qwen3:4b-instruct": "條件判斷",
  "bge-m3": "知識庫向量",
};

type HeroState =
  | { kind: "loading" }
  | { kind: "empty" }
  | { kind: "error"; message: string }
  | { kind: "ready"; flow: FlowSummary; stats: FlowStats };

/** 挑積木最多、而且能算出元件數的流程；某個舊版本無法編譯時改用下一個。 */
async function pickFlow(flows: FlowSummary[]): Promise<HeroState> {
  const bySize = [...flows].sort((a, b) => b.block_types.length - a.block_types.length);
  for (const flow of bySize) {
    try {
      return { kind: "ready", flow, stats: await api.flowStats(flow.id) };
    } catch {
      continue;
    }
  }
  return { kind: "error", message: "目前的流程都無法編譯，請打開流程檢查問題後再儲存。" };
}

function Hero() {
  const [state, setState] = useState<HeroState>({ kind: "loading" });

  useEffect(() => {
    let active = true;
    api
      .listFlows()
      .then((flows) => (flows.length ? pickFlow(flows) : ({ kind: "empty" } as HeroState)))
      .catch((e): HeroState => ({
        kind: "error",
        message: e instanceof ApiError ? e.message : "無法載入流程，請確認後端正在執行。",
      }))
      .then((next) => active && setState(next));
    return () => {
      active = false;
    };
  }, []);

  if (state.kind === "error") {
    return (
      <div className="panel empty" style={{ marginBottom: 28 }}>
        <h2>流程摘要沒有載入</h2>
        <p>{state.message}</p>
        <Link className="btn" to="/flows">前往流程</Link>
      </div>
    );
  }
  if (state.kind === "empty") {
    return (
      <div className="panel empty" style={{ marginBottom: 28 }}>
        <h2>還沒有任何流程</h2>
        <p>到流程頁從範本開始，或新增一個空白流程。</p>
        <Link className="btn primary" to="/flows">前往流程</Link>
      </div>
    );
  }
  if (state.kind === "loading") {
    return <div className="panel loading" style={{ marginBottom: 28 }}>載入流程…</div>;
  }
  const { flow, stats } = state;
  return (
    <div className="panel energy">
      <figure>
        <EnergyFigure stats={stats} />
      </figure>
      <div className="copy">
        <h2 className="hero-title">「{flow.name}」，{stats.blocks} 塊積木就畫完</h2>
        <p>CatalyFlow 把積木編譯成 Langflow 1.9.1 的流程，再交給本機的 Ollama 執行。你只需要決定每一步做什麼。</p>
        <dl className="facts">
          <dt>{stats.blocks}</dt><dd>你在畫布上放的積木</dd>
          <dt>{stats.components}</dt><dd>編譯後的 Langflow 元件</dd>
          <dt>{stats.segments}</dt>
          <dd>{stats.segments > 1 ? "流程檔：文件解析後自動切段" : "流程檔"}</dd>
        </dl>
        <Link className="btn primary" to={`/flows/${flow.id}`}>打開這個流程</Link>
      </div>
    </div>
  );
}

const percent = (value: number) => `${Math.round(value * 100)}%`;

/** 四格數字（設計文件 9.5）：今日自動執行、待人工審核、最新版本測試結果、今日安全攔截。 */
function Metrics() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    api
      .dashboard()
      .then((d) => active && setData(d))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : "儀表板沒有載入，請確認後端正在執行後重新整理。"));
    return () => {
      active = false;
    };
  }, []);
  if (error) return <div className="error-banner" role="alert" style={{ marginBottom: 24 }}>{error}</div>;
  const value = (n: number | undefined) => (n === undefined ? "—" : String(n));
  const latest = data?.latest_comparison;
  return (
    <div className="metrics" aria-busy={data === null}>
      <div className="panel metric">
        <h2>今日自動執行</h2>
        <strong>{value(data?.auto_runs_today)}</strong>
        <span className="muted">排程觸發</span>
        <Link to="/schedules">查看排程</Link>
      </div>
      <div className="panel metric">
        <h2>待人工審核</h2>
        <strong>{value(data?.pending_approvals)}</strong>
        <span className="muted">等待審核決定</span>
        <Link to="/approvals">查看待審核</Link>
      </div>
      <div className="panel metric">
        <h2>最新版本測試結果</h2>
        {latest ? (
          <>
            <strong className="score">{percent(latest.accuracy_a)} → {percent(latest.accuracy_b)}</strong>
            <span className="muted">
              {latest.flow_name} v{latest.version_a} → v{latest.version_b}，
              {latest.regressions ? `退步 ${latest.regressions} 筆` : "沒有退步"}
            </span>
            <Link to={`/comparisons/${latest.id}`}>查看比較結果</Link>
          </>
        ) : (
          <>
            <strong className="score">{data ? "還沒有版本比較" : "—"}</strong>
            <span className="muted">上傳測試集後比較兩個版本</span>
            <Link to="/tests">到測試比較</Link>
          </>
        )}
      </div>
      <div className="panel metric">
        <h2>今日安全攔截</h2>
        <strong>{value(data?.blocked_today)}</strong>
        <span className="muted">疑似提示注入</span>
        <Link to="/audit?kind=security_block">查看安全攔截</Link>
      </div>
    </div>
  );
}

function RecentRuns() {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    api.listRuns({ limit: 5 }).then(setRuns).catch(() => setFailed(true));
  }, []);
  return (
    <div className="panel">
      <div className="head-row" style={{ marginBottom: 6 }}>
        <h2 style={{ margin: 0 }}>最近的執行</h2>
        <Link to="/runs">全部執行紀錄</Link>
      </div>
      {failed ? (
        <p className="muted">執行紀錄沒有載入，請確認後端正在執行後重新整理。</p>
      ) : runs === null ? (
        <p className="loading">載入中…</p>
      ) : runs.length === 0 ? (
        <p className="muted">還沒有執行過任何流程。打開一個流程，按「執行」試試看。</p>
      ) : (
        <ul className="list">
          {runs.map((run) => (
            <li className="run-line" key={run.id}>
              <Link className="what" to={`/runs/${run.id}`} style={{ color: "inherit", textDecoration: "none" }}>
                <b>{run.flow_name}</b>
                <span>第 {run.version} 版，{run.input_name}</span>
              </Link>
              <StatusBadge
                status={run.status}
                label={run.status === "done" ? `完成，${duration(runDuration(run.started_at, run.finished_at))}` : undefined}
              />
              <time dateTime={run.created_at}>{relativeTime(run.created_at)}</time>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Models() {
  const [status, setStatus] = useState<OllamaStatus | null>(null);
  useEffect(() => {
    api.ollamaStatus().then(setStatus).catch(() => setStatus(null));
  }, []);
  const required = Object.keys(MODEL_ROLES);
  return (
    <div className="panel">
      <h2>本機模型</h2>
      <div className="models">
        {required.map((model) => {
          const missing = !status?.reachable || status.missing.includes(model);
          return (
            <div className="model" key={model}>
              <span className={`check${missing ? " missing" : ""}`}>{missing ? "!" : "✓"}</span>
              <b>{model}</b>
              <span>{MODEL_ROLES[model]}</span>
            </div>
          );
        })}
      </div>
      <p className="side-note">
        {!status
          ? "正在檢查 Ollama。"
          : !status.reachable
            ? `連不到 Ollama（${status.url}），請先啟動 Ollama。`
            : status.missing.length
              ? `缺少模型，請執行：${status.missing.map((m) => `ollama pull ${m}`).join("、")}`
              : "範本需要的模型都已下載。"}
      </p>
    </div>
  );
}

export function HomePage() {
  return (
    <section className="page" aria-labelledby="home-title">
      <div className="head-row">
        <div>
          <h1 id="home-title">主控台</h1>
          <p className="lede">查看本機流程的執行、審核與安全狀態。</p>
        </div>
      </div>
      <Metrics />
      <Hero />
      <div className="home-grid">
        <RecentRuns />
        <Models />
      </div>
    </section>
  );
}

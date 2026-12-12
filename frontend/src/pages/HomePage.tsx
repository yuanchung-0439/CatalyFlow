import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { FlowStats, FlowSummary, OllamaStatus, Run } from "../api/types";
import { EnergyFigure } from "../components/EnergyFigure";
import { StatusBadge } from "../components/StatusBadge";
import { duration, relativeTime, runDuration } from "../format";

const MODEL_ROLES: Record<string, string> = {
  "breeze2:8b": "Agent、分類",
  "qwen3:4b-instruct": "條件判斷",
  "bge-m3": "知識庫向量",
};

function Hero() {
  const [flow, setFlow] = useState<FlowSummary | null>(null);
  const [stats, setStats] = useState<FlowStats | null>(null);
  const [empty, setEmpty] = useState(false);

  useEffect(() => {
    api
      .listFlows()
      .then(async (flows) => {
        if (!flows.length) return setEmpty(true);
        const biggest = [...flows].sort((a, b) => b.block_types.length - a.block_types.length)[0];
        setFlow(biggest);
        setStats(await api.flowStats(biggest.id));
      })
      .catch(() => setEmpty(true));
  }, []);

  if (empty) {
    return (
      <div className="panel empty" style={{ marginBottom: 28 }}>
        <h2>還沒有任何流程</h2>
        <p>到流程頁從範本開始，或新增一個空白流程。</p>
        <Link className="btn primary" to="/flows">前往流程</Link>
      </div>
    );
  }
  if (!flow || !stats) return <div className="panel loading" style={{ marginBottom: 28 }}>載入流程…</div>;
  return (
    <div className="panel energy">
      <figure>
        <EnergyFigure stats={stats} />
      </figure>
      <div className="copy">
        <h1 id="home-title">「{flow.name}」，{stats.blocks} 塊積木就畫完</h1>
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

function RecentRuns() {
  const [runs, setRuns] = useState<Run[] | null>(null);
  useEffect(() => {
    api.listRuns({ limit: 5 }).then(setRuns).catch(() => setRuns([]));
  }, []);
  return (
    <div className="panel">
      <div className="head-row" style={{ marginBottom: 6 }}>
        <h2 style={{ margin: 0 }}>最近的執行</h2>
        <Link to="/runs">全部執行紀錄</Link>
      </div>
      {runs === null ? (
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
      <Hero />
      <div className="home-grid">
        <RecentRuns />
        <Models />
      </div>
    </section>
  );
}

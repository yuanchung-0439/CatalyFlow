import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api/client";
import type { OllamaStatus } from "../api/types";
import { guardLeave } from "../unsaved";
import { NotificationBell } from "./NotificationBell";

function OllamaFoot() {
  const [status, setStatus] = useState<OllamaStatus | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () =>
      api
        .ollamaStatus()
        .then((s) => alive && (setStatus(s), setFailed(false)))
        .catch(() => alive && setFailed(true));
    load();
    const timer = window.setInterval(load, 30_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  if (failed) {
    return (
      <div className="rail-foot">
        <div className="down"><span className="dot" style={{ background: "#FF6B76" }} />連不到 CatalyFlow 服務</div>
        <p>請確認後端正在執行。</p>
      </div>
    );
  }
  if (!status) return <div className="rail-foot">檢查 Ollama…</div>;
  const host = status.url.replace(/^https?:\/\//, "");
  if (!status.reachable) {
    return (
      <div className="rail-foot">
        <div className="down"><span className="dot" style={{ background: "#FF6B76" }} />Ollama 連不上</div>
        <p>請在這台電腦啟動 Ollama（{host}）。</p>
      </div>
    );
  }
  if (status.missing.length) {
    return (
      <div className="rail-foot">
        <div className="warn"><span className="dot" style={{ background: "#FFC14D" }} />缺少 {status.missing.length} 個模型</div>
        <p>{status.missing.map((m) => <code key={m} style={{ display: "block" }}>ollama pull {m}</code>)}</p>
      </div>
    );
  }
  return (
    <div className="rail-foot">
      <div className="ok"><span className="dot" style={{ background: "#3DD6A8" }} />Ollama 已連線</div>
      <ul><li><span>{host}</span><span>{status.version}</span></li></ul>
    </div>
  );
}

const NAV = [
  { to: "/", label: "主控台", end: true, icon: <path d="M3 15V8l6-5 6 5v7z" fill="none" stroke="currentColor" strokeWidth="1.6" /> },
  {
    to: "/flows",
    label: "流程",
    icon: (
      <>
        <rect x="1.5" y="3" width="5" height="4" rx="1" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <rect x="11.5" y="11" width="5" height="4" rx="1" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <path d="M6.5 5h3v8h2" fill="none" stroke="currentColor" strokeWidth="1.5" />
      </>
    ),
  },
  { to: "/runs", label: "執行紀錄", icon: <path d="M3 4h12M3 9h12M3 14h7" stroke="currentColor" strokeWidth="1.6" /> },
  {
    to: "/knowledge",
    label: "知識庫",
    icon: (
      <path
        d="M3 3h5a2 2 0 0 1 2 2v10a2 2 0 0 0-2-2H3zM15 3h-3a2 2 0 0 0-2 2v10a2 2 0 0 1 2-2h3z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
      />
    ),
  },
];

const OPS_NAV = [
  {
    to: "/schedules",
    label: "排程",
    icon: (
      <>
        <circle cx="9" cy="9" r="6.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <path d="M9 5v4l2.5 2" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      </>
    ),
  },
  {
    to: "/audit",
    label: "審計紀錄",
    icon: <path d="M9 2 3 4.5V9c0 3.5 2.6 6 6 7 3.4-1 6-3.5 6-7V4.5z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />,
  },
];

const PHASE_TWO = ["審核佇列", "測試比較"];

export function Brand() {
  return (
    <NavLink className="brand" to="/" onClick={guardLeave}>
      <svg width="28" height="28" viewBox="0 0 28 28" aria-hidden="true">
        <path d="M2 22 C 8 22, 9 5, 14 5 S 20 22, 26 22" fill="none" stroke="#5B6479" strokeWidth="2" />
        <path d="M2 22 C 8 22, 10 13, 14 13 S 20 22, 26 22" fill="none" stroke="#A99CFF" strokeWidth="2.4" />
      </svg>
      <span>CatalyFlow</span>
    </NavLink>
  );
}

export function Layout() {
  return (
    <div className="app">
      <nav className="rail" aria-label="主選單">
        <Brand />
        <div className="nav">
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} onClick={guardLeave}>
              <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">{item.icon}</svg>
              {item.label}
            </NavLink>
          ))}
          {PHASE_TWO.map((label) => (
            <a key={label} className="soon" aria-disabled="true">
              {label}
              <small>第二階段</small>
            </a>
          ))}
          {OPS_NAV.map((item) => (
            <NavLink key={item.to} to={item.to} onClick={guardLeave}>
              <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">{item.icon}</svg>
              {item.label}
            </NavLink>
          ))}
        </div>
        <NotificationBell />
        <OllamaFoot />
      </nav>
      <main>
        <Outlet />
      </main>
    </div>
  );
}

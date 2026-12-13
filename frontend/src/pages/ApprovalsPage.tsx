import { type FormEvent, useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { Approval } from "../api/types";
import type { ApprovalQueue } from "../components/Layout";
import { StatusBadge } from "../components/StatusBadge";
import { relativeTime } from "../format";

const dateTime = new Intl.DateTimeFormat("zh-TW", { dateStyle: "short", timeStyle: "short", hourCycle: "h23" });
const piiToken = /^(\[[^\[\]]+_\d+\])$/;

type DecisionMode = "approve" | "edit" | "reject";

function confidenceLabel(value: number | null) {
  return value === null ? "信心未評分" : `信心 ${value}`;
}

function ProcessedStatus({ approval }: { approval: Approval }) {
  if (approval.status === "approved") {
    return <StatusBadge status="done" label={approval.edited ? "修改後核准" : "已核准"} />;
  }
  if (approval.status === "rejected") return <StatusBadge status="rejected" />;
  if (approval.status === "expired") return <StatusBadge status="failed" label="已過期" />;
  return <StatusBadge status="skipped" label="已取消" />;
}

function ReviewDetail({ approval, busy, onDecide }: {
  approval: Approval;
  busy: boolean;
  onDecide: (approval: Approval, mode: DecisionMode, value: string) => Promise<boolean>;
}) {
  const [mode, setMode] = useState<DecisionMode>("approve");
  const [value, setValue] = useState("");

  function changeMode(next: DecisionMode) {
    setValue(next === "edit" ? approval.content : "");
    setMode(next);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!busy && await onDecide(approval, mode, value)) changeMode("approve");
  }

  return (
    <div className="panel panel-pad form-stack">
      <div>
        <div className="panel-heading"><h2>{approval.block_label}</h2><StatusBadge status="awaiting_approval" /></div>
        <div className="muted">
          {approval.flow_name} · v{approval.version} · {confidenceLabel(approval.confidence)}
          {approval.confidence !== null && "（由評審模型評分）"} · <Link to={`/runs/${approval.run_id}`}>查看這次執行</Link>
        </div>
      </div>
      {approval.instructions && <div className="notice"><b>審核說明</b><p>{approval.instructions}</p></div>}
      {mode !== "edit" && (
        <div className="io review-output">
          <header><span>上一步的輸出</span><span>已遮罩</span></header>
          <p>{approval.content.split(/(\[[^\[\]]+_\d+\])/).map((part, index) =>
            piiToken.test(part) ? <mark key={index} className="pii-token">{part}</mark> : part,
          )}</p>
        </div>
      )}
      <form className="form-stack" onSubmit={submit}>
        {mode === "edit" && (
          <div className="field">
            <label htmlFor="review-edit-output">修改上一步的輸出</label>
            <textarea className="textarea" id="review-edit-output" rows={5} maxLength={200_000} autoFocus
              aria-describedby="review-mask-hint" disabled={busy} value={value} onChange={(e) => setValue(e.target.value)} />
            <div className="hint" id="review-mask-hint">保留遮罩標記，系統會在往下傳之前換回原文；刪掉或改寫的標記會照你修改的文字傳下去。</div>
          </div>
        )}
        {mode === "reject" && (
          <div className="field">
            <label htmlFor="review-return-reason">退回原因（選填）</label>
            <textarea className="textarea" id="review-return-reason" placeholder="例如，文件類別需重新確認"
              maxLength={2000} autoFocus disabled={busy} value={value} onChange={(e) => setValue(e.target.value)} />
          </div>
        )}
        <div className="actions">
          <button className="btn primary" type="submit" disabled={busy}>
            {busy ? "處理中…" : { approve: "核准並繼續", edit: "儲存修改並繼續", reject: "確認退回" }[mode]}
          </button>
          {mode === "approve" ? (
            <>
              <button className="btn" type="button" disabled={busy} onClick={() => changeMode("edit")}>修改後核准</button>
              <button className="btn quiet" type="button" disabled={busy} onClick={() => changeMode("reject")}>退回</button>
            </>
          ) : <button className="btn" type="button" disabled={busy} onClick={() => changeMode("approve")}>取消</button>}
        </div>
      </form>
    </div>
  );
}

export function ApprovalsPage() {
  const { pendingApprovals, pendingError, refreshPending } = useOutletContext<ApprovalQueue>();
  const [processed, setProcessed] = useState<Approval[] | null>(null);
  const [historyRevision, setHistoryRevision] = useState(0);
  const [historyError, setHistoryError] = useState("");
  const [selectedId, setSelectedId] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ message: string; error: boolean } | null>(null);

  useEffect(() => {
    let active = true;
    api.listApprovals().then((approvals) => {
      if (!active) return;
      setProcessed(approvals.filter((approval) => approval.status !== "pending"));
      setHistoryError("");
    }).catch((error) => {
      if (active) setHistoryError(error instanceof ApiError ? error.message : "無法載入已處理紀錄，請重新載入。");
    });
    return () => { active = false; };
  }, [historyRevision]);

  const selected = pendingApprovals?.find((approval) => approval.id === selectedId) ?? pendingApprovals?.[0];

  async function decide(approval: Approval, mode: DecisionMode, value: string) {
    setBusy(true);
    setFeedback(null);
    try {
      const result = mode === "reject"
        ? await api.reject(approval.id, { note: value.trim() || undefined })
        : await api.approve(approval.id, mode === "edit" ? { content: value } : {});
      const message = mode === "reject" ? "已退回" : result.edited ? "已儲存修改並繼續執行" : "已核准並繼續執行";
      setFeedback({ message: `${approval.flow_name}：${message}。`, error: false });
    } catch (error) {
      setFeedback({ message: error instanceof ApiError ? error.message : "無法送出審核決定，請再試一次。", error: true });
      if (!(error instanceof ApiError) || (error.status !== 409 && error.status !== 410)) return false;
    } finally {
      setBusy(false);
    }
    refreshPending();
    setHistoryRevision((revision) => revision + 1);
    return true;
  }

  return (
    <section className="page" aria-labelledby="review-title">
      <div className="head-row"><div><h1 id="review-title">審核</h1><p className="lede">確認上一塊積木的輸出，再決定流程是否繼續。</p></div></div>
      {feedback && (
        <div className={`notice ${feedback.error ? "warn" : "good"}`} id="review-feedback" role={feedback.error ? "alert" : "status"}>
          {feedback.message}
        </div>
      )}
      <div className="stack">
        <div className="review-layout">
          <section className="panel review-list" aria-labelledby="pending-title">
            <h2 id="pending-title">待審核</h2>
            {pendingError && <p className="empty" role="alert">{pendingError} <button className="btn" type="button" onClick={refreshPending}>重新載入</button></p>}
            {!pendingError && pendingApprovals === null && <p className="empty">載入待審核清單…</p>}
            {!pendingError && pendingApprovals?.length === 0 && <p className="empty">沒有待審核項目。</p>}
            {pendingApprovals?.map((approval) => (
              <button className="review-item" type="button" key={approval.id} aria-current={selected?.id === approval.id}
                disabled={busy} onClick={() => { setSelectedId(approval.id); setFeedback(null); }}>
                <b>{approval.flow_name} · v{approval.version}</b>
                <span className="muted">{approval.block_label}</span>
                <span className="score">{confidenceLabel(approval.confidence)}</span>
                <span className="muted">建立 <time dateTime={approval.created_at}>{dateTime.format(new Date(approval.created_at))}</time></span>
                <span className="muted">到期 <time dateTime={approval.expires_at}>{dateTime.format(new Date(approval.expires_at))}</time></span>
              </button>
            ))}
          </section>
          {selected && <ReviewDetail key={selected.id} approval={selected} busy={busy} onDecide={decide} />}
          {!pendingError && pendingApprovals?.length === 0 && (
            <div className="panel panel-pad">
              <h2>目前沒有待審核項目</h2>
              <p>流程送審時會出現在這裡。請到編輯器設定人工審核積木與送審條件。</p>
              <Link to="/flows">到流程列表</Link>
            </div>
          )}
        </div>
        <section className="panel panel-pad" aria-labelledby="processed-title">
          <h2 id="processed-title">已處理</h2>
          {historyError && (
            <div className="notice warn" role="alert">
              {historyError} <button className="btn" type="button" onClick={() => setHistoryRevision((revision) => revision + 1)}>重新載入</button>
            </div>
          )}
          {!historyError && processed === null && <p className="empty">載入已處理紀錄…</p>}
          {!historyError && processed?.length === 0 && <p className="empty">目前沒有已處理紀錄。</p>}
          {!!processed?.length && (
            <div className="table-scroll" tabIndex={0}>
              <table className="table">
                <thead><tr><th scope="col">流程／審核積木</th><th scope="col">狀態</th><th scope="col">處理時間</th><th scope="col">備註</th><th scope="col">執行紀錄</th></tr></thead>
                <tbody>{processed.map((approval) => (
                  <tr key={approval.id}>
                    <td>{approval.flow_name} · v{approval.version}<div className="muted">{approval.block_label}</div></td>
                    <td><ProcessedStatus approval={approval} /></td>
                    <td>{relativeTime(approval.decided_at)}</td>
                    <td>{approval.note || "—"}</td>
                    <td><Link to={`/runs/${approval.run_id}`}>查看執行</Link></td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </section>
  );
}

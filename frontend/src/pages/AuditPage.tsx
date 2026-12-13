import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { AuditEvent, AuditKind } from "../api/types";
import { Masked } from "../components/Masked";
import { relativeTime } from "../format";

const KINDS: { value: AuditKind; label: string }[] = [
  { value: "security_block", label: "安全攔截" },
  { value: "approval_decision", label: "審核決定" },
  { value: "version_promoted", label: "版本上線" },
  { value: "schedule_changed", label: "排程變更" },
  { value: "retry_exhausted", label: "重試失敗" },
];
const LABEL = Object.fromEntries(KINDS.map((k) => [k.value, k.label])) as Record<AuditKind, string>;
const ACTOR: Record<AuditEvent["actor"], string> = { system: "系統", console: "主控台", scheduler: "排程" };
const LIMIT = 200;

function isKind(value: string | null): value is AuditKind {
  return KINDS.some((k) => k.value === value);
}

export function AuditPage() {
  const [params, setParams] = useSearchParams();
  const raw = params.get("kind");
  const kind = isKind(raw) ? raw : undefined;
  const [rows, setRows] = useState<AuditEvent[] | null>(null);
  const [flowNames, setFlowNames] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listFlows().then(
      (flows) => setFlowNames(Object.fromEntries(flows.map((f) => [f.id, f.name]))),
      () => undefined,
    );
  }, []);

  useEffect(() => {
    let active = true;
    setRows(null);
    api
      .listAudit({ kind, limit: LIMIT })
      .then((list) => active && (setRows(list), setError(null)))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : "審計紀錄沒有載入，請確認後端正在執行後重新整理。"));
    return () => {
      active = false;
    };
  }, [kind]);

  return (
    <section className="page" aria-labelledby="audit-title">
      <div className="head-row">
        <div>
          <h1 id="audit-title">審計紀錄</h1>
          <p className="lede">查看安全攔截、審核決定、版本上線、排程變更與重試失敗。摘要中的個資已遮罩。</p>
        </div>
      </div>
      <div className="filters">
        <label htmlFor="audit-kind">類型</label>
        <select id="audit-kind" className="select" value={kind ?? ""}
          onChange={(e) => setParams(e.target.value ? { kind: e.target.value } : {})}>
          <option value="">所有類型</option>
          {KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
        </select>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {rows === null && !error && <p className="loading">載入審計紀錄…</p>}
      {rows?.length === 0 && (
        <p className="empty">{kind ? `還沒有「${LABEL[kind]}」的紀錄。` : "還沒有任何審計紀錄。"}</p>
      )}
      {rows && rows.length > 0 && (
        <div className="panel table-scroll audit-table" tabIndex={0} role="region" aria-label="審計紀錄">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">時間</th><th scope="col">類型</th><th scope="col">流程</th>
                <th scope="col">執行</th><th scope="col">摘要（已遮罩）</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td><time dateTime={row.created_at} title={new Date(row.created_at).toLocaleString("zh-TW")}>{relativeTime(row.created_at)}</time></td>
                  <td>{LABEL[row.kind] ?? row.kind}<div className="muted">{ACTOR[row.actor] ?? row.actor}</div></td>
                  <td>{row.flow_id ? <Link to={`/flows/${row.flow_id}`}>{flowNames[row.flow_id] ?? "已刪除的流程"}</Link> : "—"}</td>
                  <td>{row.run_id ? <Link to={`/runs/${row.run_id}`}>{row.run_id.slice(0, 8)}</Link> : "—"}</td>
                  <td><Masked text={row.summary} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rows && rows.length === LIMIT && <p className="muted">只顯示最近 {LIMIT} 筆。</p>}
    </section>
  );
}

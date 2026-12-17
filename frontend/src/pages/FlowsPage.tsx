import { type FormEvent, useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { FlowSummary, Template } from "../api/types";
import { CATEGORY_COLOR } from "../canvas/colors";
import { StatusBadge } from "../components/StatusBadge";
import { relativeTime } from "../format";
import { starterSpec } from "../starter";

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : "發生未預期的錯誤，請重新整理頁面。";
}

function FlowRow({ flow, onChanged, onError }: {
  flow: FlowSummary;
  onChanged: () => void;
  onError: (message: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(flow.name);

  async function rename(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || name.trim() === flow.name) return setEditing(false);
    try {
      await api.renameFlow(flow.id, name.trim());
      setEditing(false);
      onChanged();
    } catch (error) {
      onError(errorText(error));
    }
  }

  async function archive() {
    if (!window.confirm(`封存「${flow.name}」？封存後不會出現在列表，執行紀錄仍會保留。`)) return;
    try {
      await api.archiveFlow(flow.id);
      onChanged();
    } catch (error) {
      onError(errorText(error));
    }
  }

  return (
    <tr>
      <td className="flow-name">
        {editing ? (
          <form onSubmit={rename} style={{ display: "flex", gap: 6 }}>
            <input
              className="input rename-input"
              aria-label="流程名稱"
              value={name}
              autoFocus
              onChange={(e) => setName(e.target.value)}
            />
            <button className="btn" type="submit">儲存名稱</button>
            <button className="btn quiet" type="button" onClick={() => (setName(flow.name), setEditing(false))}>
              取消
            </button>
          </form>
        ) : (
          <Link to={`/flows/${flow.id}`} style={{ color: "inherit", textDecoration: "none" }}>
            <b>{flow.name}</b>
          </Link>
        )}
      </td>
      <td className="hide-sm">
        <span className="chain" aria-label={`${flow.block_types.length} 塊積木`}>
          {flow.block_types.map((type, i) => (
            <i key={i} style={{ background: CATEGORY_COLOR[type] }} />
          ))}
        </span>{" "}
        {flow.block_types.length}
      </td>
      <td className="num hide-sm">{flow.version}</td>
      <td>
        {flow.last_run ? (
          <StatusBadge status={flow.last_run.status} />
        ) : (
          <StatusBadge status="pending" label="尚未執行" />
        )}
      </td>
      <td className="hide-sm">{relativeTime(flow.updated_at)}</td>
      <td>
        <div className="row-actions">
          <Link className="btn" to={`/flows/${flow.id}`}>編輯</Link>
          <button className="btn quiet" type="button" onClick={() => setEditing(true)}>重新命名</button>
          <button className="btn quiet" type="button" onClick={archive}>封存</button>
        </div>
      </td>
    </tr>
  );
}

export function FlowsPage() {
  const navigate = useNavigate();
  const [flows, setFlows] = useState<FlowSummary[] | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");

  const load = useCallback(() => {
    api.listFlows().then(setFlows).catch((e) => setError(errorText(e)));
  }, []);

  useEffect(() => {
    load();
    api.listTemplates().then(setTemplates).catch(() => setTemplates([]));
  }, [load]);

  async function create(event: FormEvent) {
    event.preventDefault();
    try {
      const flow = await api.createFlow(newName.trim() || "未命名流程", starterSpec());
      navigate(`/flows/${flow.id}`);
    } catch (e) {
      setError(errorText(e));
    }
  }

  async function useTemplate(template: Template) {
    try {
      const flow = await api.createFlow(template.name, template.spec);
      navigate(`/flows/${flow.id}`);
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <section className="page" aria-labelledby="flows-title">
      <div className="head-row">
        <div>
          <h1 id="flows-title">流程</h1>
          <p className="lede">每次儲存都會留下新版本；執行會照它開始時的版本跑完。</p>
        </div>
        <button className="btn primary" type="button" onClick={() => setCreating(true)}>新增流程</button>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="panel">
        {creating && (
          <form className="inline-form" onSubmit={create}>
            <input
              className="input"
              aria-label="新流程名稱"
              placeholder="流程名稱，例如：合約與發票分類"
              value={newName}
              autoFocus
              onChange={(e) => setNewName(e.target.value)}
            />
            <button className="btn primary" type="submit">建立並開啟畫布</button>
            <button className="btn quiet" type="button" onClick={() => setCreating(false)}>取消</button>
          </form>
        )}
        {flows === null ? (
          error ? (
            <div className="empty">
              <p>流程清單沒有載入。</p>
              <button className="btn" type="button" onClick={() => (setError(null), load())}>重新載入</button>
            </div>
          ) : (
            <p className="loading">載入流程…</p>
          )
        ) : flows.length === 0 ? (
          <div className="empty">
            <h2>還沒有流程</h2>
            <p>從下面的範本開始，或新增一個空白流程，在畫布上拼積木。</p>
          </div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>名稱</th>
                <th className="hide-sm">積木</th>
                <th className="num hide-sm">版本</th>
                <th>上次執行</th>
                <th className="hide-sm">更新</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {flows.map((flow) => (
                <FlowRow key={flow.id} flow={flow} onChanged={load} onError={setError} />
              ))}
            </tbody>
          </table>
        )}
      </div>
      {templates.length > 0 && (
        <div className="templates">
          {templates.map((template) => (
            <div className="panel template" key={template.key}>
              <div>
                <b>從範本開始：{template.name}</b>
                <p>{template.description}</p>
                <button className="btn" type="button" onClick={() => useTemplate(template)}>使用範本</button>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

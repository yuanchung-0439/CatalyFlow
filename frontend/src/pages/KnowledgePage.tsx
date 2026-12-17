import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { ApiError, api } from "../api/client";
import type { DocumentStatus, KnowledgeBase } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { relativeTime } from "../format";

const DOCUMENT_BADGE = {
  queued: { status: "pending", label: "排隊中" },
  processing: { status: "running", label: "處理中" },
  ready: { status: "done", label: "可查詢" },
  failed: { status: "failed", label: "失敗" },
} satisfies Record<DocumentStatus, Parameters<typeof StatusBadge>[0]>;

const number = new Intl.NumberFormat("zh-TW");

function errorMessage(action: string, error: unknown) {
  const detail = error instanceof ApiError ? error.message : "請確認後端服務正在執行後再試一次。";
  return `${action}失敗。${detail}`;
}

export function KnowledgePage() {
  const [bases, setBases] = useState<KnowledgeBase[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const listState = useRef<{ request?: symbol } | null>(null);

  const selected = bases?.find((base) => base.id === selectedId) ?? bases?.[0];
  const hasPending = bases?.some((base) => base.documents.some(
    ({ status }) => status === "queued" || status === "processing",
  ));

  const reload = useCallback(async () => {
    const state = listState.current;
    if (!state) return;
    const request = Symbol();
    state.request = request;
    try {
      const next = await api.listKnowledgeBases();
      if (listState.current === state && state.request === request) {
        setBases(next);
        setLoadError("");
      }
    } catch (error) {
      if (listState.current === state && state.request === request) {
        setLoadError(errorMessage("載入知識庫", error));
      }
    } finally {
      if (state.request === request) state.request = undefined;
    }
  }, []);

  useEffect(() => {
    listState.current = {};
    void reload();
    return () => { listState.current = null; };
  }, [reload]);

  useEffect(() => {
    if (!hasPending) return;
    const timer = window.setInterval(() => {
      if (!listState.current?.request) void reload();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [hasPending, reload]);

  async function changeKnowledge(action: string, change: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setActionError("");
    try {
      await change();
      await reload();
    } catch (error) {
      setActionError(errorMessage(action, error));
    } finally {
      setBusy(false);
    }
  }

  function createBase(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedName = name.trim();
    if (!trimmedName) return;
    void changeKnowledge("建立知識庫", async () => {
      const base = await api.createKnowledgeBase(trimmedName);
      setSelectedId(base.id);
      setName("");
      setShowCreate(false);
    });
  }

  function uploadFiles(files: File[]) {
    if (!selected || files.length === 0) return;
    void changeKnowledge("上傳文件", () => api.uploadDocuments(selected.id, files));
  }

  function removeDocument(baseId: string, docId: string, filename: string) {
    if (busy || !window.confirm(`要移除「${filename}」嗎？這會從知識庫刪除這份文件的向量。`)) return;
    void changeKnowledge("移除文件", () => api.deleteDocument(baseId, docId));
  }

  return (
    <section className="page" aria-labelledby="kb-title">
      <div className="head-row">
        <div>
          <h1 id="kb-title">知識庫</h1>
          <p className="lede">上傳的文件會在這裡解析、切塊並建立向量。流程裡的「知識庫」積木只負責查詢。</p>
        </div>
      </div>

      {actionError && <div className="error-banner" role="alert">{actionError}</div>}
      {loadError && (
        <div className="error-banner" role="alert">
          {loadError}{" "}
          <button className="btn quiet" type="button" onClick={() => void reload()}>重新載入</button>
        </div>
      )}

      {bases === null ? (
        !loadError && <p className="loading" role="status">正在載入知識庫…</p>
      ) : (
        <div className="kb-layout">
          <div className="panel kb-list">
            {bases.map((base) => {
              const chunks = base.documents.reduce((total, doc) => total + (doc.status === "ready" ? doc.chunks : 0), 0);
              return (
                <button key={base.id} type="button" aria-current={base.id === selected?.id ? "true" : undefined}
                  onClick={() => setSelectedId(base.id)}>
                  <b>{base.name}</b>
                  <span>{base.documents.length === 0
                    ? "還沒有文件"
                    : `${number.format(base.documents.length)} 份文件，${number.format(chunks)} 塊`}</span>
                </button>
              );
            })}
            <button className="new" type="button" aria-expanded={showCreate} onClick={() => setShowCreate(!showCreate)}>
              ＋ 建立知識庫
            </button>
            {showCreate && (
              <form className="inline-form" onSubmit={createBase}>
                <input className="input" aria-label="知識庫名稱" placeholder="知識庫名稱" autoFocus
                  value={name} onChange={(event) => setName(event.currentTarget.value)} disabled={busy} />
                <button className="btn" type="submit" disabled={busy || !name.trim()} style={{ width: "auto", whiteSpace: "nowrap" }}>
                  建立
                </button>
              </form>
            )}
          </div>

          {selected ? (
            <div className="panel kb-main">
              <h2>{selected.name}</h2>
              <div className="kb-facts">
                <span>向量模型 <b>bge-m3</b></span>
                <span>每塊 <b>1,000 字</b>，相鄰重疊 <b>150 字</b></span>
              </div>
              <div className="drop" onDragOver={(event) => event.preventDefault()} onDrop={(event) => {
                event.preventDefault();
                uploadFiles(Array.from(event.dataTransfer.files));
              }}>
                <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
                  <path d="M17 23V8M11 14l6-6 6 6" fill="none" style={{ stroke: "var(--accent)" }} strokeWidth="2" />
                  <path d="M6 22v5h22v-5" fill="none" style={{ stroke: "var(--mute)" }} strokeWidth="2" />
                </svg>
                <p><b>把文件拖到這裡</b><br />PDF、Word、PowerPoint、Excel、Markdown、純文字或圖片，單檔 50 MB 以內。</p>
                <input ref={fileInput} type="file" hidden multiple accept=".pdf,.docx,.pptx,.xlsx,.md,.txt,.png,.jpg,.jpeg"
                  onChange={(event) => {
                    const input = event.currentTarget;
                    uploadFiles(Array.from(input.files ?? []));
                    input.value = "";
                  }} />
                <button className="btn" type="button" disabled={busy} onClick={() => fileInput.current?.click()}>
                  選擇檔案
                </button>
              </div>
              <table className="table">
                <thead>
                  <tr>
                    <th>文件</th><th>狀態</th><th className="num">切塊</th><th className="hide-sm">上傳時間</th><th></th>
                  </tr>
                </thead>
                <tbody>
                  {selected.documents.length === 0 && (
                    <tr><td colSpan={5} className="muted">還沒有文件。把文件拖到上方，或按「選擇檔案」開始建立向量。</td></tr>
                  )}
                  {selected.documents.map((doc) => (
                    <tr key={doc.id}>
                      <td>
                        {doc.filename}
                        {doc.status === "failed" && doc.error && <div className="kb-doc-error">{doc.error}</div>}
                      </td>
                      <td><StatusBadge {...DOCUMENT_BADGE[doc.status]} /></td>
                      <td className="num">{doc.status === "ready" ? number.format(doc.chunks) : doc.status === "failed" ? "0" : "—"}</td>
                      <td className="hide-sm">{relativeTime(doc.created_at)}</td>
                      <td>
                        <button className="btn quiet" type="button" disabled={busy}
                          onClick={() => removeDocument(selected.id, doc.id, doc.filename)}>移除</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="panel empty">
              <h2>還沒有知識庫</h2>
              <p>按「＋ 建立知識庫」新增第一個知識庫，就可以上傳文件。</p>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

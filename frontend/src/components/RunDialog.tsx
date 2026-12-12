import { type FormEvent, useEffect, useRef, useState } from "react";

const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.md,.txt,.png,.jpg,.jpeg";

interface Props {
  kind: "text" | "file";
  onSubmit: (input: { text: string } | { files: File[] }) => Promise<void>;
  onClose: () => void;
}

export function RunDialog({ kind, onSubmit, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal?.();
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (kind === "text" && !text.trim()) return setError("請輸入要處理的文字。");
    if (kind === "file" && !files.length) return setError("請選擇至少一個檔案。");
    setBusy(true);
    setError(null);
    try {
      await onSubmit(kind === "text" ? { text } : { files });
    } catch (e) {
      setError(e instanceof Error ? e.message : "無法開始執行，請再試一次。");
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} className="run-dialog" onClose={onClose} aria-labelledby="run-dialog-title">
      <form onSubmit={submit}>
        <h2 id="run-dialog-title">執行這個流程</h2>
        {kind === "text" ? (
          <div className="field">
            <label htmlFor="run-text">輸入內容</label>
            <textarea id="run-text" className="textarea" value={text} autoFocus onChange={(e) => setText(e.target.value)} />
          </div>
        ) : (
          <div className="field">
            <label htmlFor="run-files">上傳文件</label>
            <input id="run-files" type="file" multiple accept={ACCEPT} onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
            <div className="hint">
              每份文件各自執行一次；一次選多份會建立一個批次。支援 PDF、Word、PowerPoint、Excel、Markdown、純文字與圖片，單檔 50 MB 以內。
            </div>
            {files.length > 1 && <div className="hint">將建立一個批次，共 {files.length} 份文件。</div>}
          </div>
        )}
        {error && <div className="error-banner" role="alert">{error}</div>}
        <div className="dialog-actions">
          <button className="btn quiet" type="button" onClick={onClose}>取消</button>
          <button className="btn primary" type="submit" disabled={busy}>{busy ? "送出中…" : "開始執行"}</button>
        </div>
      </form>
    </dialog>
  );
}

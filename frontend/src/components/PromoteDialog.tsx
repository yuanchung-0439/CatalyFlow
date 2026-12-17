import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { PromotionCheck } from "../api/types";

interface Props {
  flowId: string;
  version: number;
  liveVersion: number | null;
  onClose: () => void;
  onPromoted: (version: number) => void;
}

const TITLES: Record<PromotionCheck["code"], string> = {
  ok: "上線檢查通過",
  first_version: "上線檢查通過",
  no_test_sets: "這個流程還沒有測試集",
  needs_comparison: "還需要先比較",
  incomplete: "比較結果無法使用",
  regression: "上線檢查未通過",
};

function asCheck(detail: unknown): PromotionCheck | null {
  const d = detail as Partial<PromotionCheck> | null;
  return d && typeof d === "object" && typeof d.allowed === "boolean" && typeof d.code === "string" && d.code in TITLES
    ? (d as PromotionCheck)
    : null;
}

/** 設為上線版：先顯示檢查結果；只有已知退步可以附理由強制上線（設計文件 9.3）。 */
export function PromoteDialog({ flowId, version, liveVersion, onClose, onPromoted }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [check, setCheck] = useState<PromotionCheck | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const el = dialog.current;
    if (!el || el.open) return;
    if (typeof el.showModal === "function") el.showModal();
    else el.setAttribute("open", ""); // 不支援 showModal 的環境（例如測試）
  }, []);

  useEffect(() => {
    let active = true;
    api
      .promotionCheck(flowId, version)
      .then((result) => active && setCheck(result))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : "無法取得上線檢查結果，請再試一次。"));
    return () => {
      active = false;
    };
  }, [flowId, version]);

  const forcing = check !== null && !check.allowed && check.code === "regression";
  const ready = check !== null && (check.allowed || (forcing && reason.trim() !== ""));

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      await api.promote(flowId, version, forcing ? reason.trim() : undefined);
      onPromoted(version);
    } catch (e) {
      const latest = e instanceof ApiError && e.status === 409 ? asCheck(e.detail) : null;
      if (latest) {
        setCheck(latest); // 上線版或比較在這段時間變了：改依最新檢查決定能不能上線
        setError("上線檢查結果已經變更，請依最新結果處理。");
      } else {
        setError(e instanceof ApiError ? e.message : "無法設為上線版，請再試一次。");
      }
      setBusy(false);
    }
  }

  const tone = check?.allowed ? "good" : "warn";
  return (
    <dialog ref={dialog} className="run-dialog" onClose={onClose} aria-labelledby="promote-title">
      <form onSubmit={submit}>
        <h2 id="promote-title">設為上線版</h2>
        <p className="muted" style={{ margin: 0 }}>
          {liveVersion ? `上線版 v${liveVersion} → v${version}` : `v${version} 將成為第一個上線版`}。排程與 Webhook 只執行上線版。
        </p>
        {check ? (
          <div className={`notice ${tone}`} role="status">
            <b>{TITLES[check.code]}</b>
            <p>{check.message}</p>
            {check.comparison_id && <Link to={`/comparisons/${check.comparison_id}`}>查看比較結果</Link>}
            {!check.comparison_id && check.code === "needs_comparison" && <Link to={`/tests?flow=${flowId}`}>到測試比較</Link>}
          </div>
        ) : (
          !error && <p className="muted" style={{ margin: 0 }}>正在檢查…</p>
        )}
        {forcing && (
          <fieldset className="force-fieldset">
            <legend>強制上線</legend>
            <div className="field">
              <label htmlFor="force-reason">上線理由</label>
              <textarea id="force-reason" className="textarea" placeholder="說明為何仍要上線"
                aria-describedby="force-reason-hint" value={reason} onChange={(e) => setReason(e.target.value)} />
              <div className="hint" id="force-reason-hint">理由會記在版本紀錄中（個資會遮罩）。</div>
            </div>
          </fieldset>
        )}
        {error && <div className="error-banner" role="alert">{error}</div>}
        <div className="dialog-actions">
          <button className="btn quiet" type="button" onClick={onClose}>取消</button>
          <button className="btn primary" type="submit" disabled={!ready || busy}>
            {busy ? "處理中…" : forcing ? "強制上線" : "確認設為上線版"}
          </button>
        </div>
      </form>
    </dialog>
  );
}

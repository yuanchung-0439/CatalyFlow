import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { FlowVersion } from "../api/types";
import { relativeTime } from "../format";
import { Masked } from "./Masked";

interface Props {
  flowId: string;
  onClose: () => void;
}

function state(v: FlowVersion): string {
  if (v.live) return v.promotion?.forced ? "目前上線版，強制上線" : "目前上線版";
  if (v.promotion) return v.promotion.forced ? "曾強制上線" : "曾設為上線版";
  return "未上線";
}

/** 版本紀錄：每一版何時建立、是否上線過；強制上線的理由（已遮罩）記在這裡（設計文件 9.3）。 */
export function VersionsDialog({ flowId, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [versions, setVersions] = useState<FlowVersion[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const el = dialog.current;
    if (!el || el.open) return;
    if (typeof el.showModal === "function") el.showModal();
    else el.setAttribute("open", ""); // 不支援 showModal 的環境（例如測試）
  }, []);

  useEffect(() => {
    let active = true;
    api
      .listVersions(flowId)
      .then((result) => active && setVersions(result))
      .catch((e) => active && setError(e instanceof ApiError ? e.message : "無法載入版本紀錄，請再試一次。"));
    return () => {
      active = false;
    };
  }, [flowId]);

  return (
    <dialog ref={dialog} className="run-dialog" onClose={onClose} aria-labelledby="versions-title">
      <h2 id="versions-title">版本紀錄</h2>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!versions && !error && <p className="muted" style={{ margin: 0 }}>載入中…</p>}
      {versions && (
        <ul className="version-records">
          {versions.map((v) => (
            <li key={v.id} className={v.live ? "live" : undefined}>
              <b>v{v.number}</b>
              <span className="muted">
                {state(v)}。{relativeTime(v.created_at)}建立
                {v.promotion && `，${relativeTime(v.promotion.created_at)}設為上線版`}
              </span>
              {v.promotion?.reason && (
                <p>理由：<Masked text={v.promotion.reason} /></p>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="dialog-actions">
        <button className="btn" type="button" onClick={onClose}>關閉</button>
      </div>
    </dialog>
  );
}

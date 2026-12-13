import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { Notification } from "../api/types";
import { relativeTime } from "../format";
import { guardLeave } from "../unsaved";

const POLL_MS = 30_000;

/** 左側選單底部的通知中心：排程重試仍失敗等事件。 */
export function NotificationBell() {
  const [items, setItems] = useState<Notification[] | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      api
        .listNotifications()
        .then((rows) => (setItems(rows), setError(null)))
        .catch((e) => setError(e instanceof ApiError ? e.message : "通知沒有載入，請確認後端正在執行。")),
    [],
  );

  useEffect(() => {
    load();
    const timer = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const unread = items?.filter((n) => !n.read_at).length ?? 0;

  async function readAll() {
    try {
      await api.readAllNotifications();
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "無法標為已讀，請再試一次。");
    }
  }

  function follow(item: Notification) {
    setOpen(false);
    if (!item.read_at) api.readNotification(item.id).then(load, () => undefined);
  }

  return (
    <div className="bell-wrap">
      <button className="bell" type="button" aria-expanded={open} aria-controls="notifications"
        aria-label={unread ? `通知，${unread} 則未讀` : "通知"} onClick={() => setOpen((v) => !v)}>
        <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
          <path d="M4.5 7a4.5 4.5 0 0 1 9 0v3l1.5 2.5H3l1.5-2.5zM7.5 15h3" fill="none" stroke="currentColor"
            strokeWidth="1.5" strokeLinejoin="round" />
        </svg>
        通知
        {unread > 0 && <span className="nav-count" aria-hidden="true">{unread}</span>}
      </button>
      {open && (
        <section className="panel panel-pad notifications" id="notifications" aria-labelledby="notification-title">
          <div className="panel-heading">
            <h2 id="notification-title">通知</h2>
            {unread > 0 && <button type="button" className="link-btn" onClick={readAll}>全部標為已讀</button>}
          </div>
          {error && <p className="error-banner" role="alert">{error}</p>}
          {items && items.length === 0 && <p className="muted">目前沒有通知。排程重試仍失敗時會出現在這裡。</p>}
          <ul className="list">
            {items?.map((item) => (
              <li key={item.id} className={`notification${item.read_at ? "" : " unread"}`}>
                <b>{item.title}</b>
                <p>{item.body}</p>
                <div className="meta">
                  <time dateTime={item.created_at}>{relativeTime(item.created_at)}</time>
                  <Link to={item.link} onClick={(e) => {
                    guardLeave(e);
                    if (!e.defaultPrevented) follow(item);
                  }}>查看</Link>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

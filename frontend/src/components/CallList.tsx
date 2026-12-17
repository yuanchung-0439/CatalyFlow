import type { RunCall } from "../api/types";
import { duration } from "../format";

/** 每個 Agent 發出的呼叫：交辦了什麼、拿回什麼、花了多久。 */
export function CallList({ calls, labels }: { calls: RunCall[]; labels: Map<string, string> }) {
  const callers = [...new Set(calls.map((c) => c.caller))];
  const name = (id: string) => labels.get(id) ?? id;
  return (
    <div className="call-list">
      {callers.map((caller) => (
        <section key={caller}>
          <h3>{name(caller)}</h3>
          <ol>
            {calls
              .filter((c) => c.caller === caller)
              .map((c) =>
                c.status === "limit" ? (
                  <li key={c.seq} className="limit">已達工具呼叫上限，以目前資料收尾</li>
                ) : (
                  <li key={c.seq} className={c.status}>
                    <div>→ {name(c.callee)}：{c.task_preview ?? ""}</div>
                    <div className="muted">
                      {c.status === "running"
                        ? "執行中…"
                        : c.status === "failed"
                          ? `✕ ${c.error ?? "失敗"}`
                          : `← ${c.result_preview ?? ""}`}
                      {c.elapsed_ms !== null && `（${duration(c.elapsed_ms)}）`}
                    </div>
                  </li>
                ),
              )}
          </ol>
        </section>
      ))}
    </div>
  );
}

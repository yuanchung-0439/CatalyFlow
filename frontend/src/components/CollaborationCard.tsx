import { useEffect, useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { BlockType, Dashboard } from "../api/types";
import { CATEGORY_COLOR } from "../canvas/colors";
import { duration, relativeTime } from "../format";

type Collaboration = NonNullable<Dashboard["latest_collaboration"]>;

/** 首頁的「最近一次 Agent 協作」：主管把工作交給哪些下屬、各找了幾次、花多久。 */
export function CollaborationCard({ collaboration }: { collaboration: Collaboration | null }) {
  return (
    <div className="panel panel-pad collab">
      <div className="collab-head">
        <h2>最近一次 Agent 協作</h2>
        {collaboration && (
          <>
            <span className="muted">{collaboration.flow_name}，{relativeTime(collaboration.started_at)}</span>
            <Link to={`/runs/${collaboration.run_id}`}>查看這次執行</Link>
          </>
        )}
      </div>
      {collaboration ? <Tree calls={collaboration.calls} /> : <Empty />}
    </div>
  );
}

type Call = Collaboration["calls"][number];

const color = (call: Call) => ({ "--c": CATEGORY_COLOR[call.callee_type as BlockType] ?? "var(--port-tool)" }) as CSSProperties;

/** 交辦樹：第一個發出呼叫的是主管；下屬自己用的工具畫在那位下屬底下。 */
function Tree({ calls }: { calls: Call[] }) {
  const lead = calls[0];
  if (!lead) return null;
  const delegated = calls.filter((c) => c.caller === lead.caller);
  const longest = Math.max(1, ...delegated.map((c) => c.elapsed_ms));
  return (
    <div className="collab-tree">
      <div className="collab-node lead" style={{ "--c": CATEGORY_COLOR.agent } as CSSProperties}>
        <b>{lead.caller_label}</b>
        <small>主管，交辦 {delegated.length} 項工作</small>
      </div>
      <ul className="collab-branches" aria-label={`${lead.caller_label}交辦的工作`}>
        {delegated.map((c) => {
          const own = calls.filter((sub) => sub.caller === c.callee);
          return (
            <li key={c.callee} style={color(c)}>
              <div className="collab-node" title={`${c.caller_label} 交給 ${c.callee_label} ${c.count} 次，共 ${duration(c.elapsed_ms)}`}>
                <b>{c.callee_label}</b>
                <span className="collab-count">×{c.count}</span>
                <span className="collab-bar" aria-hidden="true">
                  <i style={{ width: `${Math.round((c.elapsed_ms / longest) * 100)}%` }} />
                </span>
                <span className="collab-time">{duration(c.elapsed_ms)}</span>
              </div>
              {own.length > 0 && (
                <ul className="collab-subs" aria-label={`${c.callee_label} 用到的工具`}>
                  {own.map((sub) => (
                    <li key={sub.callee} style={color(sub)}>
                      <b>{sub.callee_label}</b>
                      <span className="collab-count">×{sub.count}</span>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Empty() {
  const [flowId, setFlowId] = useState<string | null>(null);
  useEffect(() => {
    api
      .listFlows()
      .then((flows) => setFlowId(flows.find((f) => f.name === "研究助理")?.id ?? null))
      .catch(() => undefined);
  }, []);
  return (
    <>
      <p className="muted">還沒有 Agent 協作的紀錄。打開「研究助理」問一個問題試試看。</p>
      <Link className="btn primary" to={flowId ? `/flows/${flowId}` : "/flows"}>打開研究助理</Link>
    </>
  );
}

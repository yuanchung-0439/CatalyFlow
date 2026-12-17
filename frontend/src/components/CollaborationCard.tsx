import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Dashboard } from "../api/types";
import { duration, relativeTime } from "../format";

type Collaboration = NonNullable<Dashboard["latest_collaboration"]>;

/** 首頁的「最近一次 Agent 協作」：主管把工作交給哪些下屬、各找了幾次。 */
export function CollaborationCard({ collaboration }: { collaboration: Collaboration | null }) {
  return (
    <div className="panel collab">
      <h2>最近一次 Agent 協作</h2>
      {collaboration ? <Timeline collaboration={collaboration} /> : <Empty />}
    </div>
  );
}

function Timeline({ collaboration }: { collaboration: Collaboration }) {
  // 第一個發出呼叫的是主管；下屬自己用的工具不算主管交辦的
  const leadId = collaboration.calls[0]?.caller;
  const lead = collaboration.calls[0]?.caller_label ?? "";
  const delegated = collaboration.calls.filter((c) => c.caller === leadId);
  return (
    <>
      <p className="muted">
        {collaboration.flow_name}，{relativeTime(collaboration.started_at)}
      </p>
      <ol className="collab-line">
        <li className="lead">{lead}</li>
        {delegated.map((c) => (
          <li key={`${c.caller}>${c.callee}`} title={`${c.caller_label} 交給 ${c.callee_label}，共 ${duration(c.elapsed_ms)}`}>
            {c.callee_label} ×{c.count}
          </li>
        ))}
      </ol>
      <Link to={`/runs/${collaboration.run_id}`}>查看這次執行</Link>
    </>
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

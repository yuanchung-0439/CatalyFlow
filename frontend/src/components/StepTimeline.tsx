import type { FlowSpec, RunStep } from "../api/types";
import { blockLabel } from "../canvas/blockTypes";
import { executionOrder } from "../canvas/order";
import { duration } from "../format";

const COLORS: Record<string, string> = {
  done: "var(--st-done)",
  failed: "var(--st-fail)",
  running: "var(--st-run)",
  pending: "var(--st-wait)",
  skipped: "transparent",
};

/** 每塊積木的耗時橫條，依流程中的積木順序排列。 */
export function StepTimeline({ spec, steps }: { spec: FlowSpec; steps: RunStep[] }) {
  const byBlock = new Map(steps.map((s) => [s.block_id, s]));
  const total = Math.max(1, steps.reduce((sum, s) => sum + (s.elapsed_ms ?? 0), 0));
  const blocks = new Map(spec.blocks.map((b) => [b.id, b]));
  let offset = 0;
  return (
    <div className="gantt" aria-label="每塊積木的耗時">
      {executionOrder(spec)
        .map((id) => blocks.get(id)!)
        .filter((b) => b.type !== "tool")
        .map((block) => {
          const step = byBlock.get(block.id);
          const width = step?.elapsed_ms ? Math.max(1.5, (step.elapsed_ms / total) * 100) : step ? 1.5 : 0;
          const left = Math.min(offset, 100 - width);
          offset += width;
          return (
            <div className="row" key={block.id}>
              <span title={blockLabel(block.type, block.settings)}>{blockLabel(block.type, block.settings)}</span>
              <div className="track">
                {step && <i style={{ left: `${left}%`, width: `${width}%`, background: COLORS[step.status] }} />}
              </div>
              <span className="t">
                {!step ? "未執行" : step.status === "running" ? "執行中" : duration(step.elapsed_ms)}
              </span>
            </div>
          );
        })}
    </div>
  );
}

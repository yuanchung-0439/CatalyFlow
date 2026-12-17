import type { RunCall } from "../api/types";

export interface CalleeView {
  count: number;
  running: boolean;
  lastElapsedMs: number | null;
}

/** 依被呼叫的積木統計：被找了幾次、是否正在執行、最近一次完成的耗時。上限紀錄不算。 */
export function summarizeCalls(calls: RunCall[]): Record<string, CalleeView> {
  const views: Record<string, CalleeView> = {};
  for (const call of calls) {
    if (call.status === "limit") continue;
    const view = (views[call.callee] ??= { count: 0, running: false, lastElapsedMs: null });
    view.count += 1;
    view.running ||= call.status === "running";
    if (call.elapsed_ms !== null) view.lastElapsedMs = call.elapsed_ms;
  }
  return views;
}

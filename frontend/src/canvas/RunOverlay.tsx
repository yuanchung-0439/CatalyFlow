import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { RunCall, RunEvent, RunStatus, RunStep, StepStatus } from "../api/types";

export interface StepView {
  status: StepStatus;
  outputPreview: string | null;
  error: string | null;
  elapsedMs: number | null;
}

export type StepMap = Record<string, StepView>;

const EMPTY: StepView = { status: "pending", outputPreview: null, error: null, elapsedMs: null };
const FINAL: StepStatus[] = ["done", "failed", "skipped", "awaiting_approval", "rejected", "blocked"];

export function initialSteps(blockIds: string[]): StepMap {
  return Object.fromEntries(blockIds.map((id) => [id, EMPTY]));
}

/** 套用一個步驟事件。未知積木忽略；已結束的積木不會被晚到的 running 事件改回執行中。 */
export function applyStepEvent(state: StepMap, event: RunStep): StepMap {
  const current = state[event.block_id];
  if (!current) return state;
  if (FINAL.includes(current.status) && !FINAL.includes(event.status)) return state;
  return {
    ...state,
    [event.block_id]: {
      status: event.status,
      outputPreview: event.output_preview ?? current.outputPreview,
      error: event.error ?? current.error,
      elapsedMs: event.elapsed_ms ?? current.elapsedMs,
    },
  };
}

export function toRunStep(blockId: string, view: StepView): RunStep {
  return {
    block_id: blockId,
    status: view.status,
    output_preview: view.outputPreview,
    error: view.error,
    elapsed_ms: view.elapsedMs,
  };
}

export interface RunProgress {
  status: RunStatus;
  error: string | null;
  steps: StepMap;
  calls: RunCall[];
}

/** 同一個 caller 與 seq 的呼叫只保留最新的狀態。 */
function upsertCall(calls: RunCall[], call: RunCall): RunCall[] {
  const index = calls.findIndex((c) => c.caller === call.caller && c.seq === call.seq);
  return index < 0 ? [...calls, call] : calls.map((c, i) => (i === index ? call : c));
}

/** 這些狀態下串流會結束；等待審核的執行在核准後重新訂閱。 */
export const ENDED: RunStatus[] = ["done", "failed", "rejected", "blocked", "awaiting_approval"];

/** 套用一個 SSE 事件。執行結束後，晚到的 snapshot 或步驟事件不會把整體狀態改回去。 */
export function applyRunEvent(progress: RunProgress, event: RunEvent): RunProgress {
  const ended = ENDED.includes(progress.status);
  if (event.type === "snapshot") {
    return {
      status: ended ? progress.status : event.status,
      error: ended ? progress.error : event.error,
      steps: event.steps.reduce(applyStepEvent, progress.steps),
      calls: event.calls ?? progress.calls,
    };
  }
  if (event.type === "run_end") return { ...progress, status: event.status, error: event.error };
  if (event.type === "call") {
    const { type: _type, ...call } = event;
    return { ...progress, calls: upsertCall(progress.calls, call) };
  }
  return {
    ...progress,
    status: progress.status === "queued" ? "running" : progress.status,
    steps: applyStepEvent(progress.steps, event),
  };
}

/** 訂閱一筆執行的即時進度（SSE）。連線中斷時改用輪詢補上狀態；切換執行後舊的回應一律丟棄。 */
export function useRunProgress(runId: string | null, blockIds: string[]): RunProgress | null {
  const [progress, setProgress] = useState<RunProgress | null>(null);
  const key = blockIds.join(",");

  useEffect(() => {
    if (!runId) {
      setProgress(null);
      return;
    }
    let active = true;
    const ids = key ? key.split(",") : [];
    const initial: RunProgress = { status: "queued", error: null, steps: initialSteps(ids), calls: [] };
    setProgress(initial);
    const apply = (event: RunEvent) => {
      if (active) setProgress((current) => applyRunEvent(current ?? initial, event));
    };
    let timer: number | undefined;
    const poll = () =>
      api
        .getRun(runId)
        .then((run) => {
          if (!active) return;
          apply({ type: "snapshot", status: run.status, error: run.error, steps: run.steps, calls: run.calls });
          if (run.status === "queued" || run.status === "running") timer = window.setTimeout(poll, 3000);
        })
        .catch(() => {
          if (active) timer = window.setTimeout(poll, 3000);
        });
    const unsubscribe = api.subscribeRun(runId, apply, poll);
    return () => {
      active = false;
      unsubscribe();
      window.clearTimeout(timer);
    };
  }, [runId, key]);

  return progress;
}

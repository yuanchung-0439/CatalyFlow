import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { RunEvent, RunStatus, RunStep, StepStatus } from "../api/types";

export interface StepView {
  status: StepStatus;
  outputPreview: string | null;
  error: string | null;
  elapsedMs: number | null;
}

export type StepMap = Record<string, StepView>;

const EMPTY: StepView = { status: "pending", outputPreview: null, error: null, elapsedMs: null };
const FINAL: StepStatus[] = ["done", "failed"];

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
}

/** 訂閱一筆執行的即時進度（SSE）。連線中斷時改用一次查詢補上最終狀態。 */
export function useRunProgress(runId: string | null, blockIds: string[]): RunProgress | null {
  const [progress, setProgress] = useState<RunProgress | null>(null);
  const key = blockIds.join(",");

  useEffect(() => {
    if (!runId) {
      setProgress(null);
      return;
    }
    const ids = key ? key.split(",") : [];
    setProgress({ status: "queued", error: null, steps: initialSteps(ids) });
    const apply = (event: RunEvent) =>
      setProgress((current) => {
        const base = current ?? { status: "queued" as RunStatus, error: null, steps: initialSteps(ids) };
        if (event.type === "snapshot") {
          return {
            status: event.status,
            error: event.error,
            steps: event.steps.reduce(applyStepEvent, base.steps),
          };
        }
        if (event.type === "run_end") return { ...base, status: event.status, error: event.error };
        return { ...base, status: base.status === "queued" ? "running" : base.status, steps: applyStepEvent(base.steps, event) };
      });
    let timer: number | undefined;
    const poll = () =>
      api
        .getRun(runId)
        .then((run) => {
          apply({ type: "snapshot", status: run.status, error: run.error, steps: run.steps });
          if (run.status === "queued" || run.status === "running") timer = window.setTimeout(poll, 3000);
        })
        .catch(() => (timer = window.setTimeout(poll, 3000)));
    const unsubscribe = api.subscribeRun(runId, apply, poll);
    return () => {
      unsubscribe();
      window.clearTimeout(timer);
    };
  }, [runId, key]);

  return progress;
}

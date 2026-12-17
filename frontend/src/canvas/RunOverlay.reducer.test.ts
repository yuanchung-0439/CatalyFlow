import { describe, expect, it } from "vitest";
import type { RunCall } from "../api/types";
import { summarizeCalls } from "./calls";
import { applyRunEvent, initialSteps } from "./RunOverlay";

const start = { status: "running" as const, error: null, steps: initialSteps(["in", "out"]), calls: [] as RunCall[] };

describe("applyRunEvent", () => {
  it("結束後晚到的 snapshot 不會把狀態改回執行中", () => {
    const ended = applyRunEvent(start, { type: "run_end", status: "done", error: null });
    const late = applyRunEvent(ended, { type: "snapshot", status: "running", error: null, steps: [] });
    expect(late.status).toBe("done");
  });

  it("snapshot 帶來的步驟會套用，且仍忽略狀態倒退", () => {
    const done = applyRunEvent(start, { type: "snapshot", status: "running", error: null, steps: [
      { block_id: "in", status: "done", output_preview: "hi", error: null, elapsed_ms: 3 },
    ] });
    const late = applyRunEvent(done, { type: "snapshot", status: "running", error: null, steps: [
      { block_id: "in", status: "running", output_preview: null, error: null, elapsed_ms: null },
    ] });
    expect(late.steps.in.status).toBe("done");
  });

  it("排隊中收到第一個步驟事件時改為執行中", () => {
    const queued = { ...start, status: "queued" as const };
    const next = applyRunEvent(queued, { block_id: "in", status: "running", output_preview: null, error: null, elapsed_ms: null });
    expect(next.status).toBe("running");
  });

  it("沒走到的積木標為未經過後，晚到的事件不會改回執行中", () => {
    const skipped = applyRunEvent(start, { block_id: "out", status: "skipped", output_preview: null, error: null, elapsed_ms: null });
    const late = applyRunEvent(skipped, { block_id: "out", status: "running", output_preview: null, error: null, elapsed_ms: null });
    expect(late.steps.out.status).toBe("skipped");
  });
});

describe("第二階段的狀態", () => {
  const three = { status: "running" as const, error: null, steps: initialSteps(["in", "ap", "out"]), calls: [] as RunCall[] };

  it("審核積木進入等待審核時，其他積木狀態不變", () => {
    let next = applyRunEvent(three, { block_id: "in", status: "done", output_preview: "hi", error: null, elapsed_ms: 3 });
    next = applyRunEvent(next, { block_id: "ap", status: "awaiting_approval", output_preview: null, error: null, elapsed_ms: null });
    next = applyRunEvent(next, { type: "run_end", status: "awaiting_approval", error: null });
    expect(next.status).toBe("awaiting_approval");
    expect(next.steps.ap.status).toBe("awaiting_approval");
    expect(next.steps.in.status).toBe("done");
    expect(next.steps.out.status).toBe("pending");
  });

  it.each(["awaiting_approval", "rejected", "blocked"] as const)("%s 視為串流結束，晚到的 snapshot 不改回執行中", (status) => {
    const ended = applyRunEvent(three, { type: "run_end", status, error: "停下" });
    const late = applyRunEvent(ended, { type: "snapshot", status: "running", error: null, steps: [] });
    expect(late.status).toBe(status);
  });

  it("已攔下或已退回的積木不會被晚到的 running 改回去", () => {
    const blocked = applyRunEvent(three, { block_id: "ap", status: "blocked", output_preview: null, error: "疑似提示注入", elapsed_ms: null });
    const late = applyRunEvent(blocked, { block_id: "ap", status: "running", output_preview: null, error: null, elapsed_ms: null });
    expect(late.steps.ap.status).toBe("blocked");
  });
});

function call(seq: number, callee: string, status: RunCall["status"], elapsed: number | null = null): RunCall {
  return { caller: "sup", callee, seq, status, task_preview: `任務 ${seq}`, result_preview: null, error: null, elapsed_ms: elapsed };
}

describe("Agent 的呼叫紀錄", () => {
  it("call 事件更新進度，同一個 caller 與 seq 只保留最新的", () => {
    let next = applyRunEvent(start, { type: "call", ...call(1, "res", "running") });
    next = applyRunEvent(next, { type: "call", ...call(2, "wri", "running") });
    next = applyRunEvent(next, { type: "call", ...call(1, "res", "done", 120) });
    expect(next.calls.map((c) => [c.seq, c.callee, c.status])).toEqual([[1, "res", "done"], [2, "wri", "running"]]);
    expect(next.status).toBe("running");
  });

  it("snapshot 帶來的呼叫紀錄會取代目前的", () => {
    const next = applyRunEvent(start, { type: "snapshot", status: "running", error: null, steps: [], calls: [call(1, "res", "done", 5)] });
    expect(next.calls).toHaveLength(1);
  });

  it("summarizeCalls 依被呼叫的積木統計次數，略過上限紀錄", () => {
    const summary = summarizeCalls([
      call(1, "res", "done", 100), call(2, "res", "running"), call(3, "wri", "done", 40), call(4, "sup", "limit"),
    ]);
    expect(summary).toEqual({
      res: { count: 2, running: true, lastElapsedMs: 100 },
      wri: { count: 1, running: false, lastElapsedMs: 40 },
    });
  });
});

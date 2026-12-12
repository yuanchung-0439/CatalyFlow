import { describe, expect, it } from "vitest";
import { applyRunEvent, initialSteps } from "./RunOverlay";

const start = { status: "running" as const, error: null, steps: initialSteps(["in", "out"]) };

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

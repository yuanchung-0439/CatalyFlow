import { describe, expect, it } from "vitest";
import { applyStepEvent, initialSteps } from "./RunOverlay";

const blocks = ["in", "ag", "out"];

describe("applyStepEvent", () => {
  it("running → done 時保留先前的 outputPreview（done 沒帶輸出時）", () => {
    let state = initialSteps(blocks);
    state = applyStepEvent(state, { block_id: "ag", status: "running", output_preview: "部分", error: null, elapsed_ms: null });
    state = applyStepEvent(state, { block_id: "ag", status: "done", output_preview: null, error: null, elapsed_ms: 1200 });
    expect(state.ag).toEqual({ status: "done", outputPreview: "部分", error: null, elapsedMs: 1200 });
  });

  it("done 帶新輸出時使用新輸出", () => {
    let state = initialSteps(blocks);
    state = applyStepEvent(state, { block_id: "ag", status: "done", output_preview: "台北", error: null, elapsed_ms: 900 });
    expect(state.ag.outputPreview).toBe("台北");
  });

  it("收到 failed 事件後其他積木狀態不變", () => {
    let state = initialSteps(blocks);
    state = applyStepEvent(state, { block_id: "in", status: "done", output_preview: "hi", error: null, elapsed_ms: 3 });
    const before = state;
    state = applyStepEvent(state, { block_id: "ag", status: "failed", output_preview: null, error: "模型 x 尚未下載", elapsed_ms: null });
    expect(state.ag.status).toBe("failed");
    expect(state.ag.error).toBe("模型 x 尚未下載");
    expect(state.in).toBe(before.in);
    expect(state.out).toEqual({ status: "pending", outputPreview: null, error: null, elapsedMs: null });
  });

  it("未知 block_id 的事件被忽略", () => {
    const state = initialSteps(blocks);
    expect(applyStepEvent(state, { block_id: "ghost", status: "done", output_preview: null, error: null, elapsed_ms: 1 })).toBe(state);
  });

  it("已完成的積木不會被晚到的 running 事件改回執行中", () => {
    let state = initialSteps(blocks);
    state = applyStepEvent(state, { block_id: "in", status: "done", output_preview: "hi", error: null, elapsed_ms: 3 });
    const after = applyStepEvent(state, { block_id: "in", status: "running", output_preview: null, error: null, elapsed_ms: null });
    expect(after.in.status).toBe("done");
  });
});

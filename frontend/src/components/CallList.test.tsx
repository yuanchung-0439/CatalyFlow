import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CallList } from "./CallList";

describe("CallList", () => {
  it("列出主管交辦的工作、拿回的結果與上限紀錄", () => {
    const labels = new Map([["lead", "研究主管"], ["res", "查資料 Agent"]]);
    render(
      <CallList
        labels={labels}
        calls={[
          { caller: "lead", callee: "res", seq: 1, status: "done", task_preview: "查積木", result_preview: "十種", error: null, elapsed_ms: 1200 },
          { caller: "lead", callee: "lead", seq: 2, status: "limit", task_preview: null, result_preview: "已達上限", error: null, elapsed_ms: null },
        ]}
      />,
    );
    expect(screen.getByRole("heading", { name: "研究主管" })).toBeTruthy();
    expect(screen.getByText("→ 查資料 Agent：查積木")).toBeTruthy();
    expect(screen.getByText(/← 十種/)).toBeTruthy();
    expect(screen.getByText("已達工具呼叫上限，以目前資料收尾")).toBeTruthy();
  });
});

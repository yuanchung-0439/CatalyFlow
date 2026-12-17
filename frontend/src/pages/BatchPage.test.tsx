import { act, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { Batch, Run } from "../api/types";
import { BatchPage } from "./BatchPage";

function run(id: string, status: Run["status"]): Run {
  return {
    id, flow_id: "f1", flow_name: "文件處理", version: 1, batch_id: "b1", trigger: "manual",
    attempt: 1, retry_of: null, status, input_kind: "file", input_name: `${id}.docx`, error: null,
    created_at: "2026-12-13T01:00:00Z", started_at: "2026-12-13T01:00:01Z", finished_at: null,
  };
}

function batch(stats: Partial<Batch["stats"]>, runs: Run[]): Batch {
  return {
    id: "b1", created_at: "2026-12-13T01:00:00Z", runs,
    stats: { total: runs.length, queued: 0, running: 0, done: 0, failed: 0, ...stats },
  };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function renderPage() {
  render(
    <MemoryRouter initialEntries={["/batches/b1"]}>
      <Routes><Route path="/batches/:id" element={<BatchPage />} /></Routes>
    </MemoryRouter>,
  );
}

describe("BatchPage", () => {
  it("文件都停在等待審核、已退回或已攔下時停止輪詢，並列出各狀態份數", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi.spyOn(api, "getBatch").mockResolvedValue(
      batch({ awaiting_approval: 1, rejected: 1, blocked: 1 },
        [run("a", "awaiting_approval"), run("b", "rejected"), run("c", "blocked")]),
    );
    renderPage();
    expect(await screen.findByText(/已處理 3 \/ 3/)).toHaveTextContent("等待審核 1、已退回 1、已攔下 1");
    await act(() => vi.advanceTimersByTimeAsync(10000));
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("還有排隊或執行中的文件時繼續輪詢", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi.spyOn(api, "getBatch").mockResolvedValue(
      batch({ running: 1, done: 1 }, [run("a", "running"), run("b", "done")]),
    );
    renderPage();
    expect(await screen.findByText(/已處理 1 \/ 2/)).toHaveTextContent("完成 1");
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(get).toHaveBeenCalledTimes(2);
  });
});

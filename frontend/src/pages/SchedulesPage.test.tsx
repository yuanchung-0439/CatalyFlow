import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { Run, Schedule } from "../api/types";
import { SchedulesPage } from "./SchedulesPage";

function run(id: string, attempt: number, retryOf: string | null, status: Run["status"]): Run {
  return {
    id, flow_id: "f1", flow_name: "收件匣每日摘要", version: 2, batch_id: null, trigger: "schedule",
    attempt, retry_of: retryOf, status, input_kind: "text", input_name: "請整理今天的待辦事項。",
    error: status === "failed" ? "Ollama 連不上" : null,
    created_at: "2026-12-13T01:00:00Z", started_at: "2026-12-13T01:00:01Z", finished_at: "2026-12-13T01:00:05Z",
  };
}

const schedule: Schedule = {
  flow_id: "f1", flow_name: "收件匣每日摘要", live_version: 2, cron: "*/5 * * * *", kind: "file", paused: false,
  next_fires: ["2026-12-13T18:05:00+08:00", "2026-12-13T18:10:00+08:00", "2026-12-13T18:15:00+08:00"],
  last_fired_at: "2026-12-13T10:00:00Z", inbox_pending: 2,
  recent_runs: [run("r2", 2, "r1", "done"), run("r1", 1, null, "failed")],
};

beforeEach(() => {
  vi.spyOn(api, "listSchedules").mockResolvedValue([schedule]);
  vi.spyOn(api, "getInbox").mockResolvedValue({ folder: "data/inbox/f1", pending: ["a.txt", "b.txt"], processed_count: 4 });
});
afterEach(() => vi.restoreAllMocks());

function renderPage() {
  render(<MemoryRouter><SchedulesPage /></MemoryRouter>);
}

describe("SchedulesPage", () => {
  it("排程時間以白話顯示，並列出下次觸發", async () => {
    renderPage();
    const row = (await screen.findByText("每 5 分鐘")).closest("tr")!;
    expect(within(row).getByText("收件匣每日摘要")).toBeInTheDocument();
    expect(within(row).getByText("上線版 v2")).toBeInTheDocument();
    expect(within(row).getAllByRole("time")).toHaveLength(3);
    expect(within(row).getByText("待處理 2 份")).toBeInTheDocument();
  });

  it("暫停後列表狀態跟著更新，再按恢復", async () => {
    const pause = vi.spyOn(api, "pauseSchedule").mockResolvedValue({ paused: true });
    const resume = vi.spyOn(api, "resumeSchedule").mockResolvedValue({ paused: false });
    renderPage();
    const row = (await screen.findByText("每 5 分鐘")).closest("tr")!;
    expect(within(row).getByText("啟用中")).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "暫停" }));
    await waitFor(() => expect(within(row).getByText("已暫停")).toBeInTheDocument());
    expect(pause).toHaveBeenCalledWith("f1");
    expect(screen.getByRole("status")).toHaveTextContent("收件匣每日摘要已暫停排程。");
    fireEvent.click(within(row).getByRole("button", { name: "恢復" }));
    await waitFor(() => expect(within(row).getByText("啟用中")).toBeInTheDocument());
    expect(resume).toHaveBeenCalledWith("f1");
  });

  it("重試的執行顯示第幾次，並連到第一筆", async () => {
    renderPage();
    const runs = await screen.findByRole("region", { name: "排程執行紀錄" });
    const retry = within(runs).getByText("第 2 次").closest("tr")!;
    expect(within(retry).getByRole("link", { name: "第一次執行" })).toHaveAttribute("href", "/runs/r1");
    expect(within(runs).getByText("第 1 次")).toBeInTheDocument();
    expect(screen.getByText("data/inbox/f1")).toBeInTheDocument();
  });

  it("沒有排程時說明怎麼建立", async () => {
    vi.spyOn(api, "listSchedules").mockResolvedValue([]);
    renderPage();
    expect(await screen.findByText(/還沒有上線版含「排程觸發」積木的流程/)).toBeInTheDocument();
  });
});

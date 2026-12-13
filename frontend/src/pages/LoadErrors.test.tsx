import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import type { FlowSummary } from "../api/types";
import { FlowsPage } from "./FlowsPage";
import { HomePage } from "./HomePage";

function flow(id: string, name: string, blocks: number): FlowSummary {
  return {
    id,
    name,
    version: 1,
    created_at: "2026-12-08T00:00:00Z",
    updated_at: "2026-12-08T00:00:00Z",
    block_types: Array(blocks).fill("agent"),
    last_run: null,
    live_version: 1,
  };
}

function renderIn(page: ReactNode) {
  return render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>{page}</MemoryRouter>,
  );
}

function quietHome() {
  vi.spyOn(api, "listRuns").mockResolvedValue([]);
  vi.spyOn(api, "ollamaStatus").mockResolvedValue({ reachable: true, url: "", version: "0.40.1", missing: [] });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("載入失敗時不停在載入中", () => {
  it("主控台讀不到流程時說明原因，不顯示「還沒有任何流程」", async () => {
    quietHome();
    vi.spyOn(api, "listFlows").mockRejectedValue(new ApiError(503, "資料庫沒有回應。"));
    renderIn(<HomePage />);
    expect(await screen.findByText("資料庫沒有回應。")).toBeTruthy();
    expect(screen.queryByText("還沒有任何流程")).toBeNull();
  });

  it("最大的流程算不出統計時改用下一個流程", async () => {
    quietHome();
    vi.spyOn(api, "listFlows").mockResolvedValue([flow("big", "舊流程", 5), flow("small", "問答", 3)]);
    vi.spyOn(api, "flowStats").mockImplementation(async (id: string) => {
      if (id === "big") throw new ApiError(422, "無法編譯");
      return { blocks: 3, components: 4, links: 3, segments: 1 };
    });
    renderIn(<HomePage />);
    expect(await screen.findByText("「問答」，3 塊積木就畫完")).toBeTruthy();
  });

  it("主控台讀不到執行紀錄時說明原因", async () => {
    vi.spyOn(api, "listFlows").mockResolvedValue([]);
    vi.spyOn(api, "ollamaStatus").mockResolvedValue({ reachable: true, url: "", version: "0.40.1", missing: [] });
    vi.spyOn(api, "listRuns").mockRejectedValue(new TypeError("Failed to fetch"));
    renderIn(<HomePage />);
    expect(await screen.findByText(/執行紀錄沒有載入/)).toBeTruthy();
  });

  it("流程清單載入失敗時提供重新載入", async () => {
    vi.spyOn(api, "listTemplates").mockResolvedValue([]);
    const listFlows = vi
      .spyOn(api, "listFlows")
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce([flow("a", "問答", 3)]);
    renderIn(<FlowsPage />);
    const retry = await screen.findByRole("button", { name: "重新載入" });
    expect(screen.queryByText("載入流程…")).toBeNull();
    retry.click();
    expect(await screen.findByText("問答")).toBeTruthy();
    expect(listFlows).toHaveBeenCalledTimes(2);
  });
});

import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { Dashboard } from "../api/types";
import { HomePage } from "./HomePage";

const base: Dashboard = {
  auto_runs_today: 24,
  pending_approvals: 2,
  blocked_today: 1,
  latest_comparison: { id: "c1", flow_name: "合約與發票分類", version_a: 1, version_b: 2, accuracy_a: 0.85, accuracy_b: 0.9, regressions: 1 },
  recent_runs: [],
};

beforeEach(() => {
  vi.spyOn(api, "listFlows").mockResolvedValue([]);
  vi.spyOn(api, "listRuns").mockResolvedValue([]);
  vi.spyOn(api, "ollamaStatus").mockResolvedValue({ url: "http://localhost:11434", reachable: true, version: "0.40.1", missing: [] } as never);
});
afterEach(() => vi.restoreAllMocks());

function metric(name: string) {
  return screen.getByRole("heading", { name }).closest(".metric") as HTMLElement;
}

describe("HomePage 儀表板", () => {
  it("四格數字對應 /api/dashboard 的欄位", async () => {
    vi.spyOn(api, "dashboard").mockResolvedValue(base);
    render(<MemoryRouter><HomePage /></MemoryRouter>);
    expect(await screen.findByText("24")).toBeInTheDocument();
    expect(within(metric("今日自動執行")).getByText("24")).toBeInTheDocument();
    expect(within(metric("待人工審核")).getByText("2")).toBeInTheDocument();
    expect(within(metric("今日安全攔截")).getByText("1")).toBeInTheDocument();
    const test = metric("最新版本測試結果");
    expect(within(test).getByText("85% → 90%")).toBeInTheDocument();
    expect(within(test).getByText("合約與發票分類 v1 → v2，退步 1 筆")).toBeInTheDocument();
    expect(within(test).getByRole("link", { name: "查看比較結果" })).toHaveAttribute("href", "/comparisons/c1");
    expect(within(metric("待人工審核")).getByRole("link")).toHaveAttribute("href", "/approvals");
    expect(within(metric("今日安全攔截")).getByRole("link")).toHaveAttribute("href", "/audit?kind=security_block");
  });

  it("還沒有比較時顯示提示與測試比較頁連結", async () => {
    vi.spyOn(api, "dashboard").mockResolvedValue({ ...base, latest_comparison: null });
    render(<MemoryRouter><HomePage /></MemoryRouter>);
    expect(await screen.findByText("還沒有版本比較")).toBeInTheDocument();
    expect(within(metric("最新版本測試結果")).getByRole("link", { name: "到測試比較" })).toHaveAttribute("href", "/tests");
  });
});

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
  latest_collaboration: null,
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

describe("最近一次 Agent 協作", () => {
  const call = (caller: string, callee: string, caller_label: string, callee_label: string, count: number, elapsed_ms: number, callee_type = "agent") =>
    ({ caller, callee, caller_label, callee_label, callee_type, count, elapsed_ms });
  const team = {
    run_id: "r9",
    flow_name: "研究助理",
    started_at: "2026-12-18T02:00:00Z",
    calls: [
      call("lead", "res", "研究主管", "查資料 Agent", 2, 12000),
      call("res", "docs", "查資料 Agent", "使用說明", 3, 1500, "knowledge"),
      call("lead", "wri", "研究主管", "寫稿 Agent", 1, 6000),
    ],
  };
  const card = async () =>
    (await screen.findByRole("heading", { name: "最近一次 Agent 協作" })).closest(".collab") as HTMLElement;
  const branches = (el: HTMLElement) =>
    Array.from(el.querySelectorAll(".collab-branches > li")) as HTMLElement[];

  it("首頁用交辦樹顯示主管把工作交給哪些下屬、各找幾次、花多久", async () => {
    vi.spyOn(api, "dashboard").mockResolvedValue({ ...base, latest_collaboration: team });
    render(<MemoryRouter><HomePage /></MemoryRouter>);
    const el = await card();
    expect(el.querySelector(".collab-node.lead")).toHaveTextContent("研究主管");
    const [res, wri] = branches(el);
    expect(branches(el)).toHaveLength(2);
    expect(res.querySelector(".collab-node")).toHaveTextContent("查資料 Agent×212 秒");
    expect(wri.querySelector(".collab-node")).toHaveTextContent("寫稿 Agent×16 秒");
    // 耗時長條以最久的那位為滿格
    expect((res.querySelector(".collab-bar i") as HTMLElement).style.width).toBe("100%");
    expect((wri.querySelector(".collab-bar i") as HTMLElement).style.width).toBe("50%");
    expect(within(el).getByRole("link", { name: "查看這次執行" })).toHaveAttribute("href", "/runs/r9");
  });

  it("下屬自己查的資料畫在那位下屬底下，不算成主管交辦的", async () => {
    vi.spyOn(api, "dashboard").mockResolvedValue({ ...base, latest_collaboration: team });
    render(<MemoryRouter><HomePage /></MemoryRouter>);
    const [res, wri] = branches(await card());
    expect(within(res).getByRole("list", { name: "查資料 Agent 用到的工具" })).toHaveTextContent("使用說明×3");
    expect(within(wri).queryByRole("list")).toBeNull();
  });

  it("沒有協作紀錄時引導打開研究助理", async () => {
    vi.spyOn(api, "dashboard").mockResolvedValue(base);
    vi.spyOn(api, "listFlows").mockResolvedValue([
      { id: "f7", name: "研究助理", version: 1, created_at: "", updated_at: "", block_types: [], last_run: null, live_version: null },
    ]);
    render(<MemoryRouter><HomePage /></MemoryRouter>);
    expect(await screen.findByText("還沒有 Agent 協作的紀錄。打開「研究助理」問一個問題試試看。")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "打開研究助理" })).toHaveAttribute("href", "/flows/f7");
  });
});

import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

const pending = {
  id: "approval-1",
  run_id: "run-1",
  flow_id: "flow-1",
  flow_name: "合約分類",
  version: 2,
  block_id: "review",
  block_label: "分類複核",
  status: "pending",
  content: "證號 [身分證字號_1]，電話 [手機號碼_2]",
  confidence: 58,
  instructions: "請確認文件類別。",
  edited: false,
  note: null,
  created_at: "2026-12-10T00:00:00Z",
  decided_at: null,
  expires_at: "2026-12-13T00:00:00Z",
};

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function setup() {
  const state = {
    pending: [pending, { ...pending, id: "approval-2", flow_name: "收件分類", confidence: null }],
    processed: [] as unknown[],
  };
  const decide = vi.fn<(path: string, body: unknown) => Response>();
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/system/ollama") return response({ reachable: true, url: "", missing: [] });
    if (path === "/api/approvals?status=pending") return response(state.pending);
    if (path === "/api/approvals") return response([...state.pending, ...state.processed]);
    if (init?.method === "POST") return decide(path, JSON.parse(String(init.body)));
    return response({ detail: "找不到資料。" }, 404);
  });
  vi.stubGlobal("fetch", fetch);
  const view = render(
    <MemoryRouter initialEntries={["/approvals"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <App />
    </MemoryRouter>,
  );
  return { state, decide, fetch, ...view };
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("審核佇列", () => {
  it("顯示信心、審核說明、到期時間及執行連結，沒有信心時顯示未評分", async () => {
    setup();

    const review = await screen.findByRole("button", { name: /合約分類/ });
    expect(review).toHaveTextContent("信心 58");
    expect(review.querySelector("time[datetime='2026-12-13T00:00:00Z']")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /收件分類/ })).toHaveTextContent("未評分");
    expect(screen.getByText(pending.instructions)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "查看這次執行" })).toHaveAttribute("href", "/runs/run-1");
  });

  it("以醒目樣式呈現每個遮罩標記", async () => {
    setup();

    for (const token of ["[身分證字號_1]", "[手機號碼_2]"]) {
      expect(await screen.findByText(token, { selector: "mark.pii-token" })).toBeInTheDocument();
    }
  });

  it("開啟已填入遮罩內容的編輯框，核准後重載清單及審核數", async () => {
    const { state, decide, fetch } = setup();
    const content = `已複核\n${pending.content}`;
    decide.mockImplementation(() => {
      const approved = { ...pending, status: "approved", edited: true, content };
      state.pending.shift();
      state.processed.push(approved);
      return response(approved);
    });

    fireEvent.click(await screen.findByRole("button", { name: "修改後核准" }));
    const editor = screen.getByRole("textbox", { name: "修改上一步的輸出" });
    expect(editor).toHaveValue(pending.content);
    expect(editor).toHaveAccessibleDescription(/保留遮罩標記.*換回原文/);
    fireEvent.change(editor, { target: { value: content } });
    fireEvent.click(screen.getByRole("button", { name: "儲存修改並繼續" }));

    const history = screen.getByRole("region", { name: "已處理" });
    expect(await within(history).findByText("修改後核准")).toBeInTheDocument();
    expect(decide).toHaveBeenCalledWith("/api/approvals/approval-1/approve", { content });
    expect(fetch.mock.calls.filter(([url]) => url === "/api/approvals?status=pending")).toHaveLength(2);
    expect(screen.getByLabelText("1 筆待審核")).toHaveTextContent("1");
  });

  it("退回可附備註，並在已處理清單中顯示", async () => {
    const { state, decide } = setup();
    const note = "請重新確認文件類別。";
    decide.mockImplementation(() => {
      const rejected = { ...pending, status: "rejected", note };
      state.pending.shift();
      state.processed.push(rejected);
      return response(rejected);
    });

    fireEvent.click(await screen.findByRole("button", { name: "退回" }));
    fireEvent.change(screen.getByRole("textbox", { name: "退回原因（選填）" }), { target: { value: note } });
    fireEvent.click(screen.getByRole("button", { name: "確認退回" }));

    expect(await within(screen.getByRole("region", { name: "已處理" })).findByText(note)).toBeInTheDocument();
    expect(decide).toHaveBeenCalledWith("/api/approvals/approval-1/reject", { note });
  });

  it.each([
    [409, "這筆審核已經處理過了（已核准）。", "approved", "已核准"],
    [410, "原文已過期，請重新執行流程。", "expired", "已過期"],
  ])("收到 %i 時顯示 API 訊息，並重載待審核和已處理清單", async (status, message, nextStatus, label) => {
    const { state, decide, fetch } = setup();
    decide.mockImplementation(() => {
      state.pending.shift();
      state.processed.push({ ...pending, status: nextStatus });
      return response({ detail: message }, status);
    });

    fireEvent.click(await screen.findByRole("button", { name: "核准並繼續" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(await within(screen.getByRole("region", { name: "已處理" })).findByText(label)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /合約分類/ })).not.toBeInTheDocument();
    expect(decide).toHaveBeenCalledWith("/api/approvals/approval-1/approve", {});
    expect(fetch.mock.calls.filter(([url]) => url === "/api/approvals?status=pending")).toHaveLength(2);
    expect(fetch.mock.calls.filter(([url]) => url === "/api/approvals")).toHaveLength(2);
  });

  it("每三十秒更新選單審核數，清空時隱藏", async () => {
    vi.useFakeTimers();
    const { state, fetch } = setup();
    await act(async () => {});
    expect(screen.getByLabelText("2 筆待審核")).toHaveTextContent("2");

    state.pending = [];
    await act(() => vi.advanceTimersByTimeAsync(29_999));
    expect(fetch.mock.calls.filter(([url]) => url === "/api/approvals?status=pending")).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(screen.getByRole("link", { name: "審核" }).querySelector(".nav-count")).toBeNull();
    expect(fetch.mock.calls.filter(([url]) => url === "/api/approvals?status=pending")).toHaveLength(2);
  });
});

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ComparisonDetail, ComparisonSide } from "../api/types";
import { App } from "../App";

const created = "2026-12-10T00:00:00Z";
const testSet = { id: "suite-1", flow_id: "flow-1", name: "合約樣本", input_kind: "file", created_at: created };
const example = { id: "case-1", position: 1, input_text: null, input_file: "合約.pdf", expected: "甲\n乙" };
const passed: ComparisonSide = { run_id: "run-1", status: "done", assessment: "scored", output: "甲\n乙", passed: true, elapsed_ms: 2000 };
const failed = { ...passed, output: "甲\n丙", passed: false };
const statsA = { accuracy: 1, avg_ms: 2000, passed: 1, scored: 1, unscorable: 0, execution_failed: 0, execution_failed_without_expected: 0 };
const statsB = { ...statsA, accuracy: 0.5, avg_ms: 3000, scored: 2 };
const comparison: ComparisonDetail = {
  id: "comparison-1",
  flow_id: "flow-1",
  test_set_id: testSet.id,
  version_a: 1,
  version_b: 3,
  output_block_id: "output",
  scoring: { mode: "exact" },
  created_at: created,
  finished_at: created,
  status: "done",
  summary: { a: statsA, b: statsB, regressions: 1, improvements: 0 },
  items: [
    { case: example, a: passed, b: passed, regression: false },
    { case: { ...example, id: "case-2", input_file: "退步合約.pdf", position: 2 }, a: passed, b: failed, regression: true },
  ],
  progress: { finished: 4, scored: 4, total: 4 },
};

const flow = { id: "flow-1", name: "合約分類", version: 3, live_version: 1, created_at: created, updated_at: created };
const otherFlow = { ...flow, id: "flow-2", name: "問答流程" };
const spec = {
  format_version: 1,
  links: [],
  blocks: [
    { id: "input", type: "input", settings: { kind: "file" }, position: { x: 0, y: 0 } },
    { id: "output", type: "output", settings: { label: "分類結果" }, position: { x: 0, y: 0 } },
  ],
};

function Location() {
  const { pathname, search } = useLocation();
  return <div data-testid="location">{pathname}{search}</div>;
}

function setup(path = "/comparisons/comparison-1", initial = comparison) {
  const state = { comparison: initial, testSets: [testSet] };
  const check = vi.fn().mockReturnValue({ allowed: true, code: "ok", message: "上線檢查通過。", comparison_id: null, test_set_id: null });
  const mutate = vi.fn<(path: string, init: RequestInit) => Response>();
  const respond = (body: unknown) => new Response(JSON.stringify(body));
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") return mutate(url, init);
    if (url === "/api/approvals?status=pending") return respond([]);
    if (url === "/api/system/ollama") return respond({ reachable: true, url: "", missing: [] });
    if (url === "/api/comparisons/comparison-1") return respond(state.comparison);
    if (url.startsWith("/api/test-sets/")) return respond({ ...testSet, cases: [example] });
    if (url === "/api/flows") return respond([otherFlow, flow]);
    if (url === "/api/flows/flow-1/comparisons") return respond([comparison]);
    if (url === "/api/flows/flow-1/test-sets") return respond(state.testSets);
    if (url === "/api/flows/flow-2/comparisons" || url === "/api/flows/flow-2/test-sets") return respond([]);
    if (url.endsWith("/versions")) return respond([3, 2, 1].map((number) => ({ number, live: number === 1 })));
    if (url.endsWith("/promotion-check")) return respond(check(url));
    if (url.startsWith("/api/flows/flow-1")) return respond({ ...flow, spec });
    if (url.startsWith("/api/flows/flow-2")) return respond({ ...otherFlow, spec: { ...spec, blocks: spec.blocks.slice(1) } });
    return new Response(JSON.stringify({ detail: "找不到資料。" }), { status: 404 });
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <App />
      <Location />
    </MemoryRouter>,
  );
  return { state, fetch, check, mutate, respond };
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("版本比較結果", () => {
  it("顯示兩版的正確率與平均耗時", async () => {
    setup();

    const summary = within(await screen.findByRole("region", { name: "兩版表現" }));
    expect(summary.getByText("100%")).toBeInTheDocument();
    expect(summary.getByText("50%")).toBeInTheDocument();
    expect(summary.getByText(/平均耗時 2 秒/)).toBeInTheDocument();
    expect(summary.getByText(/平均耗時 3 秒/)).toBeInTheDocument();
  });

  it("把標為退步的案例排在最前面，展開後顯示逐行差異", async () => {
    setup();

    const table = within(await screen.findByRole("table"));
    const [, first, second] = table.getAllByRole("row");
    expect(first).toHaveClass("case-regression");
    expect(first).toHaveTextContent("退步合約.pdf");
    expect(within(first).getByText("退步")).toBeInTheDocument();
    expect(second).not.toHaveClass("case-regression");

    fireEvent.click(within(first).getByText("逐行差異"));
    await waitFor(() => expect(first.querySelector(".diff .same")).toHaveTextContent("甲"));
    expect(first.querySelector(".diff .removed")).toHaveTextContent("乙");
    expect(first.querySelector(".diff .added")).toHaveTextContent("丙");
  });

  it("每筆兩版各自顯示耗時，沒有耗時的顯示破折號", async () => {
    setup("/comparisons/comparison-1", { ...comparison, items: [{ case: example, a: passed, b: { ...passed, elapsed_ms: 30000 }, regression: false },
      { case: { ...example, id: "case-3", input_file: "未完成.pdf" }, a: passed, b: { ...passed, elapsed_ms: null }, regression: false }] });
    const table = within(await screen.findByRole("table"));
    const [, slow, missing] = table.getAllByRole("row");
    const [, , aCell, bCell] = within(slow).getAllByRole("cell");
    expect(aCell).toHaveTextContent("耗時 2 秒");
    expect(bCell).toHaveTextContent("耗時 30 秒");
    expect(within(missing).getAllByRole("cell")[3]).toHaveTextContent("耗時 —");
  });

  it("進行中顯示進度，每三秒查詢，完成後停止", async () => {
    vi.useFakeTimers();
    const { state, fetch } = setup(undefined, { ...comparison, status: "running", summary: null, progress: { finished: 3, scored: 1, total: 4 } });
    await act(async () => {});

    const progress = screen.getByRole("progressbar", { name: "比較進度" });
    expect(progress).toHaveAttribute("value", "4");
    expect(progress).toHaveAttribute("max", "8");
    expect(screen.getByText("已執行 3/4，已評分 1/4")).toBeInTheDocument();
    const requests = () => fetch.mock.calls.filter(([url]) => url === "/api/comparisons/comparison-1").length;
    expect(requests()).toBe(1);
    state.comparison = { ...state.comparison, progress: { finished: 4, scored: 2, total: 4 } };
    await act(() => vi.advanceTimersByTimeAsync(2999));
    expect(requests()).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(requests()).toBe(2);
    expect(progress).toHaveAttribute("value", "6");
    state.comparison = comparison;
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(requests()).toBe(3);
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "兩版表現" })).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(requests()).toBe(3);
  });

  it("用比較的新版本與流程目前的上線版開啟上線檢查", async () => {
    const { check } = setup();

    const promote = await screen.findByRole("button", { name: "設為上線版" });
    await waitFor(() => expect(promote).toBeEnabled());
    fireEvent.click(promote);

    const dialog = screen.getByRole("dialog", { name: "設為上線版" });
    expect(within(dialog).getByText(/上線版 v1 → v3/)).toBeInTheDocument();
    expect(await within(dialog).findByRole("button", { name: "確認設為上線版" })).toBeEnabled();
    expect(check).toHaveBeenCalledWith("/api/flows/flow-1/versions/3/promotion-check");
  });

  it("分別呈現無法評分與執行失敗，兩者皆不列為通過", async () => {
    const skipped: ComparisonSide = { ...passed, assessment: "unscorable", passed: null };
    const noExpected: ComparisonSide = { ...passed, assessment: "execution_failed", status: "failed", passed: null, output: null };
    const result: ComparisonDetail = {
      ...comparison,
      summary: {
        regressions: 0,
        improvements: 0,
        a: { ...statsA, unscorable: 1 },
        b: { ...statsB, execution_failed: 1, execution_failed_without_expected: 1 },
      },
      items: [{ case: { ...example, expected: null }, a: skipped, b: noExpected, regression: false }],
    };
    setup(undefined, result);

    const row = within(await screen.findByRole("row", { name: /合約\.pdf/ }));
    expect(row.getByText("無法評分")).toBeInTheDocument();
    expect(row.getByText("執行失敗")).toBeInTheDocument();
    expect(row.queryByText(/^通過$/)).not.toBeInTheDocument();
    const summary = within(screen.getByRole("region", { name: "兩版表現" }));
    expect(summary.getByText(/無法評分 1 筆/)).toBeInTheDocument();
    expect(summary.getByText(/執行失敗 1 筆（其中 1 筆無預期答案）/)).toBeInTheDocument();
  });
});

describe("測試集與比較設定", () => {
  it("依網址選流程，帶出 API 的測試集、歷次比較與預設版本，再送出選定的評分方式", async () => {
    const { mutate, respond } = setup("/tests?flow=flow-1");
    mutate.mockReturnValue(respond(comparison));

    const suites = within(await screen.findByRole("region", { name: "測試集列表" }));
    expect(suites.getByRole("row", { name: /合約樣本/ })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "流程" })).toHaveValue("flow-1");
    expect(screen.getByRole("combobox", { name: "版本 A" })).toHaveValue("1");
    expect(screen.getByRole("combobox", { name: "版本 B" })).toHaveValue("3");
    expect(await screen.findByRole("link", { name: "查看結果" })).toHaveAttribute("href", "/comparisons/comparison-1");
    await waitFor(() => expect(screen.getByRole("combobox", { name: "要評分的輸出積木" })).toHaveValue("output"));
    fireEvent.change(screen.getByRole("combobox", { name: "評分方式" }), { target: { value: "judge" } });
    fireEvent.change(screen.getByRole("textbox", { name: "評審模型（選填）" }), { target: { value: " 評審模型 " } });
    fireEvent.click(screen.getByRole("button", { name: "開始比較" }));

    expect(await screen.findByRole("heading", { name: "比較結果" })).toBeInTheDocument();
    const [url, init] = mutate.mock.calls[0];
    expect(url).toBe("/api/flows/flow-1/comparisons");
    expect(JSON.parse(String(init.body))).toEqual({
      test_set_id: testSet.id, version_a: 1, version_b: 3, output_block_id: "output",
      scoring: { mode: "judge", judge_model: "評審模型" },
    });
  });

  it("以 multipart 上傳名稱、案例檔及檔案型流程的附件，切換流程後更新網址", async () => {
    const { mutate, respond } = setup("/tests?flow=flow-1");
    const suite = { ...testSet, id: "suite-2", name: "第二份測試集" };
    mutate.mockReturnValue(respond(suite));

    fireEvent.click(await screen.findByRole("button", { name: "上傳測試集" }));
    const dialog = within(screen.getByRole("dialog", { name: "上傳測試集" }));
    fireEvent.change(dialog.getByRole("textbox", { name: "測試集名稱" }), { target: { value: ` ${suite.name} ` } });
    fireEvent.change(dialog.getByLabelText("CSV 或 JSON 檔案"), { target: { files: [new File([], "cases.csv")] } });
    fireEvent.change(dialog.getByLabelText("測試文件"), { target: { files: [new File([], "合約.pdf")] } });
    const upload = dialog.getByRole<HTMLButtonElement>("button", { name: "加入測試集" });
    expect(upload).toBeEnabled();
    fireEvent.submit(upload.form!);

    expect(await screen.findByRole("row", { name: /第二份測試集/ })).toBeInTheDocument();
    const [url, init] = mutate.mock.calls[0];
    const form = init.body as FormData;
    expect(url).toBe("/api/flows/flow-1/test-sets");
    expect(init.headers).toBeUndefined();
    expect(form.get("name")).toBe(suite.name);
    expect((form.get("cases") as File).name).toBe("cases.csv");
    expect(form.getAll("files").map((file) => (file as File).name)).toEqual(["合約.pdf"]);

    fireEvent.change(screen.getByRole("combobox", { name: "流程" }), { target: { value: "flow-2" } });
    expect(await screen.findByText(/這個流程還沒有測試集/)).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/tests?flow=flow-2");
  });
});

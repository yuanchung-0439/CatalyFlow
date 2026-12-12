import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import type { KbDocument, KnowledgeBase } from "../api/types";
import { KnowledgePage } from "./KnowledgePage";

const createdAt = "2026-12-08T00:00:00Z";
const knowledgeBase: KnowledgeBase = {
  id: "kb-1",
  name: "公司合約範本",
  created_at: createdAt,
  documents: [],
};
const document: KbDocument = {
  id: "doc-1",
  filename: "採購合約.pdf",
  status: "processing",
  error: null,
  chunks: 0,
  created_at: createdAt,
};

function renderPage() {
  return render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <KnowledgePage />
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("知識庫頁面", () => {
  it("在處理中的文件列顯示「處理中」", async () => {
    vi.spyOn(api, "listKnowledgeBases").mockResolvedValue([{ ...knowledgeBase, documents: [document] }]);
    renderPage();

    const row = await screen.findByRole("row", { name: /採購合約\.pdf/ });
    expect(within(row).getByText("處理中")).toBeInTheDocument();
  });

  it("在失敗的文件名稱下顯示錯誤，切塊數為零", async () => {
    const failed: KbDocument = {
      ...document,
      status: "failed",
      error: "解析後沒有任何文字，請改上傳可選取文字的 PDF。",
      chunks: 3,
    };
    vi.spyOn(api, "listKnowledgeBases").mockResolvedValue([{ ...knowledgeBase, documents: [failed] }]);
    renderPage();

    const row = within(await screen.findByRole("row", { name: /採購合約\.pdf/ }));
    expect(row.getByText("失敗")).toBeInTheDocument();
    expect(row.getByText(failed.error!)).toHaveClass("kb-doc-error");
    expect(row.getByRole("cell", { name: "0" })).toBeInTheDocument();
  });

  it("在可查詢的文件列顯示切塊數", async () => {
    const ready: KbDocument = { ...document, status: "ready", chunks: 96 };
    vi.spyOn(api, "listKnowledgeBases").mockResolvedValue([{ ...knowledgeBase, documents: [ready] }]);
    renderPage();

    const row = within(await screen.findByRole("row", { name: /採購合約\.pdf/ }));
    expect(row.getByText("可查詢")).toBeInTheDocument();
    expect(row.getByRole("cell", { name: "96" })).toBeInTheDocument();
  });

  it("每三秒重新載入其他知識庫的處理進度，全部完成後停止", async () => {
    vi.useFakeTimers();
    const otherBase = { ...knowledgeBase, id: "kb-2", name: "產品手冊" };
    const list = vi.spyOn(api, "listKnowledgeBases")
      .mockResolvedValueOnce([knowledgeBase, { ...otherBase, documents: [document] }])
      .mockResolvedValueOnce([knowledgeBase, otherBase]);
    renderPage();
    await act(async () => {});

    expect(screen.getByRole("heading", { name: knowledgeBase.name })).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(2999));
    expect(list).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(list).toHaveBeenCalledTimes(2);
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("卸載後停止輪詢排隊中的文件", async () => {
    vi.useFakeTimers();
    const queued: KbDocument = { ...document, status: "queued" };
    const list = vi.spyOn(api, "listKnowledgeBases").mockResolvedValue([{ ...knowledgeBase, documents: [queued] }]);
    const { unmount } = renderPage();
    await act(async () => {});

    expect(screen.getByText("排隊中")).toBeInTheDocument();
    unmount();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("從空白頁建立知識庫後重新載入並選取它", async () => {
    const list = vi.spyOn(api, "listKnowledgeBases")
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([knowledgeBase]);
    const create = vi.spyOn(api, "createKnowledgeBase").mockResolvedValue(knowledgeBase);
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "＋ 建立知識庫" }));
    fireEvent.change(screen.getByRole("textbox", { name: "知識庫名稱" }), {
      target: { value: ` ${knowledgeBase.name} ` },
    });
    fireEvent.click(screen.getByRole("button", { name: "建立" }));

    expect(await screen.findByRole("heading", { name: knowledgeBase.name })).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(knowledgeBase.name);
    expect(list).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: /公司合約範本/ })).toHaveAttribute("aria-current", "true");
  });

  it("將拖放的多份文件上傳到目前選取的知識庫並重新載入", async () => {
    const list = vi.spyOn(api, "listKnowledgeBases").mockResolvedValue([knowledgeBase]);
    const upload = vi.spyOn(api, "uploadDocuments").mockResolvedValue({ document_ids: ["doc-1", "doc-2"] });
    const files = [new File(["合約"], "合約.pdf"), new File(["附註"], "附註.txt")];
    renderPage();

    const drop = (await screen.findByText("把文件拖到這裡")).closest(".drop")!;
    await act(async () => {
      fireEvent.drop(drop, { dataTransfer: { files } });
    });

    expect(upload).toHaveBeenCalledWith(knowledgeBase.id, files);
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("確認移除向量後才呼叫 API，並顯示處理中的移除衝突", async () => {
    const message = "文件正在處理中，請等處理完成後再移除。";
    vi.spyOn(api, "listKnowledgeBases").mockResolvedValue([{ ...knowledgeBase, documents: [document] }]);
    const remove = vi.spyOn(api, "deleteDocument").mockRejectedValue(new ApiError(409, message));
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    renderPage();

    const button = await screen.findByRole("button", { name: "移除" });
    fireEvent.click(button);
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(button);

    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("向量"));
    expect(remove).toHaveBeenCalledWith(knowledgeBase.id, document.id);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveClass("error-banner");
    expect(alert).toHaveTextContent(message);
  });
});

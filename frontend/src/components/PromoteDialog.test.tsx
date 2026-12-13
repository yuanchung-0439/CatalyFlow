import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { PromotionCheck } from "../api/types";
import { PromoteDialog } from "./PromoteDialog";

function open(check: PromotionCheck) {
  vi.spyOn(api, "promotionCheck").mockResolvedValue(check);
  const promote = vi.spyOn(api, "promote").mockResolvedValue({ live_version: 2 });
  const onPromoted = vi.fn();
  render(
    <MemoryRouter>
      <PromoteDialog flowId="f1" version={2} liveVersion={1} onClose={() => {}} onPromoted={onPromoted} />
    </MemoryRouter>,
  );
  return { promote, onPromoted };
}

afterEach(() => vi.restoreAllMocks());

describe("PromoteDialog", () => {
  it("退步被擋下時，要填理由才能強制上線，送出時帶上理由", async () => {
    const { promote, onPromoted } = open({
      allowed: false, code: "regression", message: "v2 有 1 筆案例由通過變成不通過。",
      comparison_id: "c1", test_set_id: "t1",
    });
    expect(await screen.findByText("v2 有 1 筆案例由通過變成不通過。")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "查看比較結果" })).toHaveAttribute("href", "/comparisons/c1");
    const button = screen.getByRole("button", { name: "強制上線" });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("上線理由"), { target: { value: "   " } });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("上線理由"), { target: { value: "客戶急件，下週補修正" } });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => expect(promote).toHaveBeenCalledWith("f1", 2, "客戶急件，下週補修正"));
    await waitFor(() => expect(onPromoted).toHaveBeenCalledWith(2));
  });

  it("還沒比較時不能強制上線，也沒有理由欄", async () => {
    open({ allowed: false, code: "needs_comparison", message: "請先在「測試集」上比較 v1 與 v2。",
      comparison_id: null, test_set_id: "t1" });
    expect(await screen.findByText("請先在「測試集」上比較 v1 與 v2。")).toBeInTheDocument();
    expect(screen.queryByLabelText("上線理由")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "確認設為上線版" })).toBeDisabled();
  });

  it("檢查通過時直接上線，不帶理由", async () => {
    const { promote } = open({ allowed: true, code: "ok", message: "v2 沒有退步。",
      comparison_id: "c1", test_set_id: "t1" });
    const button = await screen.findByRole("button", { name: "確認設為上線版" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    await waitFor(() => expect(promote).toHaveBeenCalledWith("f1", 2, undefined));
  });
});

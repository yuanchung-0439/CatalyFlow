import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { AuditPage } from "./AuditPage";

afterEach(() => vi.restoreAllMocks());

describe("AuditPage", () => {
  it("依網址的類型篩選，切換類型時重新查詢，並標出遮罩標記", async () => {
    vi.spyOn(api, "listFlows").mockResolvedValue([{ id: "f1", name: "合約與發票分類" } as never]);
    const list = vi.spyOn(api, "listAudit").mockResolvedValue([
      { id: "a1", created_at: "2026-12-13T05:42:00Z", kind: "security_block", run_id: "r1", flow_id: "f1",
        actor: "system", summary: "疑似提示注入，來源 [電子郵件_1]", detail: {} },
    ]);
    render(<MemoryRouter initialEntries={["/audit?kind=security_block"]}><AuditPage /></MemoryRouter>);
    expect(await screen.findByText("合約與發票分類")).toBeInTheDocument();
    expect(list).toHaveBeenCalledWith({ kind: "security_block", limit: 200 });
    expect(screen.getByText("[電子郵件_1]").tagName).toBe("MARK");
    expect(screen.getByRole("link", { name: "r1".slice(0, 8) })).toHaveAttribute("href", "/runs/r1");
    fireEvent.change(screen.getByLabelText("類型"), { target: { value: "" } });
    await waitFor(() => expect(list).toHaveBeenLastCalledWith({ kind: undefined, limit: 200 }));
  });
});

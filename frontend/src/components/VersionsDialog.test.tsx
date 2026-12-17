import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { FlowVersion } from "../api/types";
import { VersionsDialog } from "./VersionsDialog";

const versions: FlowVersion[] = [
  { id: "v3", number: 3, created_at: "2026-12-13T03:00:00Z", live: true,
    promotion: { created_at: "2026-12-13T04:00:00Z", forced: true, reason: "客戶急件，請洽 [手機號碼_1]" } },
  { id: "v2", number: 2, created_at: "2026-12-13T02:00:00Z", live: false,
    promotion: { created_at: "2026-12-13T02:30:00Z", forced: false, reason: null } },
  { id: "v1", number: 1, created_at: "2026-12-13T01:00:00Z", live: false, promotion: null },
];

afterEach(() => vi.restoreAllMocks());

describe("VersionsDialog", () => {
  it("列出每一版的上線狀態，強制上線附上遮罩後的理由", async () => {
    const list = vi.spyOn(api, "listVersions").mockResolvedValue(versions);
    const onClose = vi.fn();
    render(<VersionsDialog flowId="f1" onClose={onClose} />);
    expect(list).toHaveBeenCalledWith("f1");
    const items = await screen.findAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent("v3");
    expect(items[0]).toHaveTextContent("目前上線版");
    expect(items[0]).toHaveTextContent("強制上線");
    expect(within(items[0]).getByText("[手機號碼_1]").tagName).toBe("MARK");
    expect(items[1]).toHaveTextContent("曾設為上線版");
    expect(items[1]).not.toHaveTextContent("理由");
    expect(items[2]).toHaveTextContent("未上線");
    fireEvent.click(screen.getByRole("button", { name: "關閉" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("載入失敗時顯示原因", async () => {
    vi.spyOn(api, "listVersions").mockRejectedValue(new Error("x"));
    render(<VersionsDialog flowId="f1" onClose={() => {}} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("無法載入版本紀錄");
  });
});

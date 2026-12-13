import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { Notification } from "../api/types";
import { NotificationBell } from "./NotificationBell";

const unread: Notification[] = [
  { id: "n1", created_at: "2026-12-13T01:02:00Z", kind: "retry_exhausted", title: "排程執行失敗：收件匣每日摘要",
    body: "重試 3 次仍然失敗。", link: "/runs/r4", read_at: null },
  { id: "n2", created_at: "2026-12-13T01:01:00Z", kind: "retry_exhausted", title: "排程執行失敗：週報",
    body: "重試 1 次仍然失敗。", link: "/runs/r9", read_at: null },
];

afterEach(() => vi.restoreAllMocks());

describe("NotificationBell", () => {
  it("顯示未讀數，按「全部標為已讀」後歸零", async () => {
    const list = vi.spyOn(api, "listNotifications").mockResolvedValue(unread);
    const readAll = vi.spyOn(api, "readAllNotifications").mockResolvedValue({ ok: true });
    render(<MemoryRouter><NotificationBell /></MemoryRouter>);
    const bell = await screen.findByRole("button", { name: /通知，2 則未讀/ });
    fireEvent.click(bell);
    expect(bell).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("排程執行失敗：收件匣每日摘要")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "查看" })[0]).toHaveAttribute("href", "/runs/r4");
    list.mockResolvedValue(unread.map((n) => ({ ...n, read_at: "2026-12-13T02:00:00Z" })));
    fireEvent.click(screen.getByRole("button", { name: "全部標為已讀" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "通知" })).toBeInTheDocument());
    expect(readAll).toHaveBeenCalled();
    expect(screen.queryByText("2")).not.toBeInTheDocument();
  });

  it("沒有通知時說明", async () => {
    vi.spyOn(api, "listNotifications").mockResolvedValue([]);
    render(<MemoryRouter><NotificationBell /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "通知" }));
    expect(screen.getByText("目前沒有通知。排程重試仍失敗時會出現在這裡。")).toBeInTheDocument();
  });
});

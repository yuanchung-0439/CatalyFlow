import { afterEach, describe, expect, it, vi } from "vitest";
import { confirmLeave, createDirtyTracker, guardLeave, setUnsavedChanges } from "./unsaved";

afterEach(() => {
  setUnsavedChanges(false);
  vi.restoreAllMocks();
});

describe("離開前確認", () => {
  it("沒有未儲存變更時直接離開", () => {
    const ask = vi.spyOn(window, "confirm");
    expect(confirmLeave()).toBe(true);
    expect(ask).not.toHaveBeenCalled();
  });

  it("有未儲存變更時詢問，取消就留下", () => {
    setUnsavedChanges(true);
    vi.spyOn(window, "confirm").mockReturnValue(false);
    expect(confirmLeave()).toBe(false);
  });
});

describe("createDirtyTracker", () => {
  it("儲存期間又有修改時，儲存完成後仍是未儲存", () => {
    const tracker = createDirtyTracker();
    tracker.changed();
    const token = tracker.beginSave();
    tracker.changed();
    expect(tracker.finishSave(token)).toBe(true);
  });

  it("儲存期間沒有修改時，儲存完成後就是已儲存", () => {
    const tracker = createDirtyTracker();
    tracker.changed();
    expect(tracker.finishSave(tracker.beginSave())).toBe(false);
  });
});

describe("guardLeave", () => {
  it("有未儲存變更且選擇留下時取消連結的導覽", () => {
    setUnsavedChanges(true);
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const event = { preventDefault: vi.fn() };
    guardLeave(event);
    expect(event.preventDefault).toHaveBeenCalled();
  });

  it("沒有未儲存變更時不攔截", () => {
    const event = { preventDefault: vi.fn() };
    guardLeave(event);
    expect(event.preventDefault).not.toHaveBeenCalled();
  });
});

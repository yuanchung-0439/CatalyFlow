/** 編輯器的未儲存狀態，讓站內導覽也能在離開前確認。 */
let unsaved = false;

export function setUnsavedChanges(value: boolean): void {
  unsaved = value;
}

/** 有未儲存變更時詢問是否離開；回傳 true 表示可以離開。 */
export function confirmLeave(): boolean {
  return !unsaved || window.confirm("有未儲存的變更，離開後會遺失。確定要離開嗎？");
}

/** 追蹤儲存期間是否又有修改：儲存完成時只有內容沒再變動才算已儲存。 */
export function createDirtyTracker() {
  let edits = 0;
  return {
    changed() {
      edits += 1;
    },
    beginSave(): number {
      return edits;
    },
    /** 回傳儲存完成後是否仍有未儲存的變更。 */
    finishSave(token: number): boolean {
      return edits !== token;
    },
  };
}

/** 連結的 onClick：有未儲存變更且使用者選擇留下時，取消這次導覽。 */
export function guardLeave(event: { preventDefault(): void }): void {
  if (!confirmLeave()) event.preventDefault();
}

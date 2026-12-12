import type { FlowSpec } from "./api/types";

/** 新流程的起點：一個文字輸入接到一個輸出，存檔時就能通過檢查。 */
export function starterSpec(): FlowSpec {
  return {
    format_version: 1,
    blocks: [
      { id: "input", type: "input", settings: { kind: "text" }, position: { x: 80, y: 160 } },
      { id: "output", type: "output", settings: {}, position: { x: 520, y: 160 } },
    ],
    links: [{ source: "input", source_port: "out", target: "output", target_port: "in" }],
  };
}

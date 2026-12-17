import type { BlockType } from "../api/types";

/** 每種積木的類別色：積木上緣、圖示與流程列表的色塊都用它。 */
export const CATEGORY_COLOR: Record<BlockType, string> = {
  agent: "var(--cat-agent)",
  approval: "var(--cat-review)",
  safety: "var(--cat-danger)",
  knowledge: "var(--cat-kb)",
  input: "var(--cat-io)",
  output: "var(--cat-io)",
  schedule: "var(--cat-io)",
  doc_parse: "var(--port-doc)",
  tool: "var(--port-tool)",
  condition: "var(--mute)",
};

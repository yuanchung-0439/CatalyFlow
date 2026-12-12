import type { BlockType } from "../api/types";

/** 每種積木在列表與畫布上使用的代表色。 */
export const BLOCK_COLORS: Record<BlockType, string> = {
  input: "#2F6BDE",
  doc_parse: "#B26A2E",
  agent: "#4C3BCF",
  tool: "#14866D",
  knowledge: "#2F6BDE",
  condition: "#8A93A6",
  approval: "#C3CAD8",
  safety: "#C3CAD8",
  schedule: "#C3CAD8",
  output: "#C3CAD8",
};

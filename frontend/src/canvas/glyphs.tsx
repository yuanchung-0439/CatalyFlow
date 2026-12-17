import type { BlockType } from "../api/types";
import { CATEGORY_COLOR } from "./colors";

/** 每種積木的小圖示（線條風格，與成品稿一致）。 */
export function Glyph({ type, size = 12 }: { type: BlockType; size?: number }) {
  const common = { width: size, height: size, viewBox: "0 0 14 14", "aria-hidden": true, style: { color: CATEGORY_COLOR[type] } } as const;
  switch (type) {
    case "input":
      return <svg {...common}><path d="M2 7h8M7 3l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="2" /></svg>;
    case "output":
      return <svg {...common}><path d="M3 3h8v8H3z" fill="none" stroke="currentColor" strokeWidth="1.7" /><path d="M5 7h4" stroke="currentColor" strokeWidth="1.6" /></svg>;
    case "doc_parse":
      return <svg {...common}><path d="M3 1.5h6l2.5 2.5v8.5H3z" fill="none" stroke="currentColor" strokeWidth="1.6" /><path d="M5 7h4M5 9.5h4" stroke="currentColor" strokeWidth="1.4" /></svg>;
    case "agent":
      return <svg {...common}><circle cx="7" cy="5" r="2.6" fill="none" stroke="currentColor" strokeWidth="1.8" /><path d="M2.5 12.5c.8-2.4 2.6-3.6 4.5-3.6s3.7 1.2 4.5 3.6" fill="none" stroke="currentColor" strokeWidth="1.8" /></svg>;
    case "tool":
      return <svg {...common}><path d="M9.5 1.8a3 3 0 0 0-3.2 4.1L1.8 10.4l1.8 1.8 4.5-4.5a3 3 0 0 0 4.1-3.2l-1.8 1.8-1.6-.4-.4-1.6z" fill="none" stroke="currentColor" strokeWidth="1.4" /></svg>;
    case "knowledge":
      return <svg {...common}><ellipse cx="7" cy="3.5" rx="4.5" ry="1.8" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M2.5 3.5v7c0 1 2 1.8 4.5 1.8s4.5-.8 4.5-1.8v-7" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
    case "condition":
      return <svg {...common}><path d="M1.5 7H6l3-4h3.5M6 7l3 4h3.5" fill="none" stroke="currentColor" strokeWidth="1.8" /></svg>;
    case "approval":
      return <svg {...common}><circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M4.5 7l2 2 3-4" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
    case "safety":
      return <svg {...common}><path d="M7 1.5l5 2v3.5c0 3-2.2 5-5 5.5-2.8-.5-5-2.5-5-5.5V3.5z" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
    case "schedule":
      return <svg {...common}><circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M7 4v3l2 1.5" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>;
  }
}

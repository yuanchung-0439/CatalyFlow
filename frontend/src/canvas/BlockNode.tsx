import { Handle, type NodeProps, Position } from "@xyflow/react";
import type { CSSProperties } from "react";
import type { PortType } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { duration } from "../format";
import { describeCron } from "../cron";
import { BLOCKS, blockLabel } from "./blockTypes";
import { CATEGORY_COLOR } from "./colors";
import type { BlockNode as BlockNodeType } from "./convert";
import { Glyph } from "./glyphs";
import { outputPortType } from "./ports";

const PORT_CLASS: Record<PortType, string> = { text: "text", document: "doc", data: "tool" };

function portTops(count: number): number[] {
  return count === 1 ? [40] : [24, 58];
}

function subtitle(type: string, s: Record<string, unknown>): string {
  switch (type) {
    case "input":
      return s.kind === "file" ? "類型：檔案" : "類型：文字";
    case "doc_parse":
      return s.ocr ? "OCR 開啟" : "OCR 關閉";
    case "agent":
      return String(s.model || "尚未選模型");
    case "tool":
      return s.tool_kind === "url_reader" ? "讀取網頁" : "計算機";
    case "knowledge":
      return s.knowledge_base_id ? `取 ${s.top_k ?? 4} 段` : "尚未選知識庫";
    case "condition": {
      const value = String(s.value || "…");
      const mode: Record<string, string> = {
        contains: `內容包含「${value}」`,
        equals: `內容等於「${value}」`,
        regex: `符合 ${value}`,
        llm_judge: `模型判斷：${value}`,
      };
      return mode[String(s.mode)] ?? "尚未設定條件";
    }
    case "output":
      return "格式：文字";
    case "approval":
      return s.mode === "always" ? "一律送審" : `信心低於 ${s.threshold ?? 70} 送審`;
    case "safety": {
      const checks = [s.injection === false ? "" : "提示注入", s.mask_pii ? "遮罩個資" : ""].filter(Boolean);
      return checks.length ? checks.join("、") : "沒有開啟任何檢查";
    }
    case "schedule":
      return `${describeCron(String(s.cron ?? ""))}・${s.kind === "file" ? "收件匣檔案" : "固定文字"}`;
    default:
      return "";
  }
}

/** Agent 的工具口在下緣、「當作工具」在上緣：委派關係畫成上下，主線維持左右。 */
const BOTTOM_PORT = "tools";
const TOP_PORT = "as_tool";

function callNote(calls: BlockNodeType["data"]["calls"]): string | null {
  if (!calls?.count) return null;
  return calls.running ? `第 ${calls.count} 次…` : `被找了 ${calls.count} 次`;
}

export function BlockNode({ data, selected }: NodeProps<BlockNodeType>) {
  const def = BLOCKS[data.blockType];
  const inputs = Object.entries(def.inputs).filter(([port]) => port !== BOTTOM_PORT);
  const outputs = Object.keys(def.outputs).filter((port) => port !== TOP_PORT);
  const hasTools = BOTTOM_PORT in def.inputs;
  const asTool = TOP_PORT in def.outputs;
  const note = callNote(data.calls);
  const step = data.step;
  const hasIssue = Boolean(data.issues?.length);
  const classes = ["node", selected ? "selected" : "", hasIssue ? "has-issue" : ""];
  if (step?.status === "done") classes.push("st-done");
  if (step?.status === "running") classes.push("st-run");
  if (step?.status === "failed") classes.push("st-fail");
  if (step?.status === "skipped") classes.push("st-skip");
  if (step?.status === "awaiting_approval") classes.push("st-review");
  if (step?.status === "rejected") classes.push("st-return");
  if (step?.status === "blocked") classes.push("st-block");

  return (
    <div className={classes.join(" ")} style={{ "--c": CATEGORY_COLOR[data.blockType] } as CSSProperties}>
      <header>
        <span className="glyph"><Glyph type={data.blockType} /></span>
        <b>{blockLabel(data.blockType, data.settings)}</b>
        <em>{def.label}</em>
      </header>
      <div className="sub">{subtitle(data.blockType, data.settings)}</div>
      <div className="foot">
        {note ? <span className="expands">{note}</span> : <span />}
        {step ? (
          <StatusBadge
            status={step.status}
            label={step.status === "done" && step.elapsed_ms !== null ? `完成，${duration(step.elapsed_ms)}` : undefined}
          />
        ) : null}
      </div>
      {hasIssue && (
        <ul className="node-issues">
          {data.issues!.map((issue) => <li key={issue.code + issue.message}>{issue.message}</li>)}
        </ul>
      )}
      {hasTools && (
        <span>
          <Handle id={BOTTOM_PORT} type="target" position={Position.Bottom} className="port bottom tool" />
          <span className="port-name bottom">{def.portLabels?.[BOTTOM_PORT]}</span>
        </span>
      )}
      {asTool && (
        <span>
          <Handle id={TOP_PORT} type="source" position={Position.Top} className="port top tool" />
          <span className="port-name top">{def.portLabels?.[TOP_PORT]}</span>
        </span>
      )}
      {inputs.map(([port, type], i) => (
        <span key={port}>
          <Handle
            id={port}
            type="target"
            position={Position.Left}
            className={`port in ${PORT_CLASS[type]}`}
            style={{ top: portTops(inputs.length)[i] }}
          />
          {inputs.length > 1 && (
            <span className="port-name left" style={{ top: portTops(inputs.length)[i] - 9 }}>
              {def.portLabels?.[port] ?? port}
            </span>
          )}
        </span>
      ))}
      {outputs.map((port, i) => {
        const type = outputPortType(data.blockType, port, data.settings) ?? "text";
        return (
          <span key={port}>
            <Handle
              id={port}
              type="source"
              position={Position.Right}
              className={`port out ${PORT_CLASS[type]}`}
              style={{ top: portTops(outputs.length)[i] }}
            />
            {outputs.length > 1 && (
              <span className="port-name right" style={{ top: portTops(outputs.length)[i] - 9 }}>
                {def.portLabels?.[port] ?? port}
              </span>
            )}
          </span>
        );
      })}
    </div>
  );
}

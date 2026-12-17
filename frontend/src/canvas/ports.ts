import type { BlockType, PortType } from "../api/types";
import { BLOCKS } from "./blockTypes";

export type ConnectResult = { ok: true } | { ok: false; reason: string };

/** 與後端 output_port_type 一致：輸入或排程積木設為檔案時，輸出的是文件。 */
export function outputPortType(type: BlockType, port: string, settings: Record<string, unknown>): PortType | undefined {
  if ((type === "input" || type === "schedule") && port === "out") return settings.kind === "file" ? "document" : "text";
  return BLOCKS[type].outputs[port];
}

export function canConnect(
  sourceType: BlockType,
  sourcePort: string,
  targetType: BlockType,
  targetPort: string,
  sourceSettings: Record<string, unknown>,
): ConnectResult {
  const from = outputPortType(sourceType, sourcePort, sourceSettings);
  const to = BLOCKS[targetType].inputs[targetPort];
  const target = BLOCKS[targetType].label;
  if (!from || !to) return { ok: false, reason: "這個連接埠不存在。" };
  if (from === to) return { ok: true };
  if (from === "document") return { ok: false, reason: `文件需要先經過『文件解析』才能交給 ${target}` };
  if (from === "data") return { ok: false, reason: "工具、當作工具的 Agent 與知識庫只能接到 Agent 的工具口。" };
  if (to === "data") return { ok: false, reason: "Agent 的工具口只能接工具，或其他 Agent、知識庫的「當作工具」。" };
  if (to === "document") return { ok: false, reason: "文件解析需要檔案：請把「輸入」積木的類型設為檔案。" };
  return { ok: false, reason: `型別不符，無法接到「${target}」。` };
}

/** 除了 Agent 的工具口，每個輸入只能接一條連線。 */
export function inputAlreadyLinked(
  edges: { target: string; targetHandle?: string | null }[],
  target: string,
  targetPort: string,
): boolean {
  return targetPort !== "tools" && edges.some((e) => e.target === target && (e.targetHandle ?? "in") === targetPort);
}

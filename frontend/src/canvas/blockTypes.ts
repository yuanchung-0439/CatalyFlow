// 與後端 catalyflow/flowspec/blocks.py 相同的積木表，再加上畫布需要的中文說明與設定欄位。
import type { BlockType, PortType } from "../api/types";

export type FieldKind =
  | "text"
  | "textarea"
  | "select"
  | "model"
  | "knowledge"
  | "number"
  | "range"
  | "checkbox"
  | "switch"
  | "schedule";

export interface SettingField {
  key: string;
  label: string;
  kind: FieldKind;
  required?: boolean;
  options?: { value: string; label: string }[];
  hint?: string;
  min?: number;
  max?: number;
  step?: number;
  /** range 顯示的小數位數，預設 1。 */
  decimals?: number;
  /** 只有在這個條件成立時才顯示。 */
  showIf?: (settings: Record<string, unknown>) => boolean;
}

export interface BlockDef {
  type: BlockType;
  label: string;
  description: string;
  inputs: Record<string, PortType>;
  outputs: Record<string, PortType>;
  portLabels?: Record<string, string>;
  /** 編譯後展開成幾個 Langflow 元件（與後端 compiler/expand.py 一致）。 */
  components: (settings: Record<string, unknown>) => number;
  fields: SettingField[];
  defaults: Record<string, unknown>;
}

const LABEL_FIELD: SettingField = { key: "label", label: "名稱", kind: "text", hint: "顯示在畫布上的名字，可留白。" };

export const BLOCKS: Record<BlockType, BlockDef> = {
  input: {
    type: "input",
    label: "輸入",
    description: "流程起點：一段文字或上傳的檔案。",
    inputs: {},
    outputs: { out: "text" },
    components: () => 1,
    fields: [
      LABEL_FIELD,
      {
        key: "kind",
        label: "輸入類型",
        kind: "select",
        required: true,
        options: [
          { value: "text", label: "文字" },
          { value: "file", label: "檔案（PDF、Word、圖片…）" },
        ],
      },
    ],
    defaults: { kind: "text" },
  },
  doc_parse: {
    type: "doc_parse",
    label: "文件解析",
    description: "把 PDF、Word、圖片轉成文字。之後會自動切段。",
    inputs: { in: "document" },
    outputs: { out: "text" },
    components: () => 3,
    fields: [LABEL_FIELD, { key: "ocr", label: "掃描檔要做文字辨識（OCR）", kind: "checkbox", hint: "掃描的 PDF 或圖片才需要，會比較慢。" }],
    defaults: { ocr: false },
  },
  agent: {
    type: "agent",
    label: "Agent",
    description: "一個有指示、可以使用工具的模型。",
    inputs: { in: "text", tools: "data" },
    outputs: { out: "text", as_tool: "data" },
    portLabels: { in: "內容", tools: "工具", as_tool: "當作工具" },
    components: () => 2,
    fields: [
      LABEL_FIELD,
      { key: "instructions", label: "指示", kind: "textarea", required: true, hint: "告訴模型它的角色與要做的事。" },
      { key: "model", label: "模型", kind: "model", required: true, hint: "清單來自本機 Ollama 已下載的模型。" },
      { key: "temperature", label: "溫度", kind: "range", min: 0, max: 1, step: 0.1, hint: "分類建議用低溫度，結果比較穩定。" },
      { key: "when_to_use", label: "什麼時候找它", kind: "text", hint: "當作工具時，呼叫它的 Agent 依這句話決定要不要找它。" },
    ],
    defaults: { instructions: "", model: "breeze2:8b", temperature: 0.2 },
  },
  tool: {
    type: "tool",
    label: "工具",
    description: "給 Agent 使用的能力，只能接到 Agent 的工具口。",
    inputs: {},
    outputs: { out: "data" },
    components: () => 1,
    fields: [
      LABEL_FIELD,
      {
        key: "tool_kind",
        label: "工具種類",
        kind: "select",
        required: true,
        options: [
          { value: "calculator", label: "計算機" },
          { value: "url_reader", label: "讀取網頁" },
        ],
      },
    ],
    defaults: { tool_kind: "calculator" },
  },
  knowledge: {
    type: "knowledge",
    label: "知識庫",
    description: "從知識庫找出相關段落，連同問題一起往下傳。",
    inputs: { in: "text" },
    outputs: { out: "text", as_tool: "data" },
    portLabels: { as_tool: "當作工具" },
    components: () => 4,
    fields: [
      LABEL_FIELD,
      { key: "knowledge_base_id", label: "知識庫", kind: "knowledge", required: true },
      { key: "top_k", label: "取回段落數", kind: "number", min: 1, max: 20, step: 1 },
      { key: "when_to_use", label: "什麼時候找它", kind: "text", hint: "當作工具時，呼叫它的 Agent 依這句話決定要不要找它。" },
    ],
    defaults: { knowledge_base_id: "", top_k: 4 },
  },
  condition: {
    type: "condition",
    label: "條件分支",
    description: "依內容走「是」或「否」兩條路，原文會原封不動往下傳。",
    inputs: { in: "text" },
    outputs: { true: "text", false: "text" },
    portLabels: { true: "是", false: "否" },
    components: (s) => (s.mode === "llm_judge" ? 3 : 1),
    fields: [
      LABEL_FIELD,
      {
        key: "mode",
        label: "條件方式",
        kind: "select",
        required: true,
        options: [
          { value: "contains", label: "內容包含" },
          { value: "equals", label: "內容等於" },
          { value: "regex", label: "符合正規表示式" },
          { value: "llm_judge", label: "由模型判斷" },
        ],
      },
      { key: "value", label: "條件內容", kind: "text", required: true, hint: "由模型判斷時，寫成一句條件，例如「這是一份合約」。" },
    ],
    defaults: { mode: "contains", value: "" },
  },
  approval: {
    type: "approval",
    label: "人工審核",
    description: "符合送審條件時暫停，等人核准、修改或退回後再繼續。",
    inputs: { in: "text" },
    outputs: { out: "text" },
    components: () => 0,
    fields: [
      LABEL_FIELD,
      {
        key: "mode",
        label: "送審條件",
        kind: "select",
        required: true,
        options: [
          { value: "low_confidence", label: "信心低於門檻" },
          { value: "always", label: "一律送審" },
        ],
      },
      {
        key: "threshold",
        label: "信心門檻（0–100）",
        kind: "range",
        min: 0,
        max: 100,
        step: 1,
        decimals: 0,
        hint: "信心由評審模型對照原文評分。原文超過 6000 字或評分失敗時一律送審。",
        showIf: (s) => s.mode !== "always",
      },
      { key: "instructions", label: "審核說明", kind: "textarea", hint: "審核者會在審核頁看到這段說明。" },
    ],
    defaults: { mode: "low_confidence", threshold: 70, instructions: "" },
  },
  safety: {
    type: "safety",
    label: "安全檢查",
    description: "在流程中多加一道提示注入檢查，也可以在往下傳之前遮罩個資。",
    inputs: { in: "text" },
    outputs: { out: "text" },
    components: () => 0,
    fields: [
      LABEL_FIELD,
      { key: "injection", label: "檢查提示注入", kind: "switch", hint: "偵測到疑似提示注入時，攔下執行並記錄原因。" },
      { key: "mask_pii", label: "往下傳之前遮罩個資", kind: "switch", hint: "例如把手機號碼換成 [手機號碼_1]，下一塊積木只看到遮罩後的內容。" },
    ],
    defaults: { injection: true, mask_pii: false },
  },
  schedule: {
    type: "schedule",
    label: "排程觸發",
    description: "依時間自動執行上線版，輸入是固定文字或收件匣裡的檔案。",
    inputs: {},
    outputs: { out: "text" },
    components: () => 1,
    fields: [
      LABEL_FIELD,
      { key: "cron", label: "時間", kind: "schedule", required: true },
      {
        key: "kind",
        label: "輸入類型",
        kind: "select",
        required: true,
        options: [
          { value: "text", label: "固定文字" },
          { value: "file", label: "收件匣檔案" },
        ],
      },
      {
        key: "text",
        label: "固定文字",
        kind: "textarea",
        required: true,
        hint: "每次觸發都用這段文字當作輸入。",
        showIf: (s) => s.kind !== "file",
      },
      { key: "retries", label: "重試次數（0–5）", kind: "number", min: 0, max: 5, step: 1 },
      {
        key: "retry_base_seconds",
        label: "重試間隔秒數（10–3600）",
        kind: "number",
        min: 10,
        max: 3600,
        step: 1,
        hint: "第一次重試等這麼久，之後每次加倍。全部失敗時會通知。",
      },
    ],
    defaults: { cron: "0 9 * * *", kind: "text", text: "", retries: 3, retry_base_seconds: 30 },
  },
  output: {
    type: "output",
    label: "輸出",
    description: "流程的結果。",
    inputs: { in: "text" },
    outputs: {},
    components: () => 1,
    fields: [LABEL_FIELD],
    defaults: {},
  },
};

export const PORT_TYPE_LABELS: Record<PortType, string> = { text: "文字", document: "文件", data: "工具" };

export const PALETTE_GROUPS: { title: string; types: BlockType[] }[] = [
  { title: "起點與終點", types: ["input", "output"] },
  { title: "處理", types: ["doc_parse", "agent", "tool", "knowledge", "condition"] },
  { title: "審核、安全與排程", types: ["approval", "safety", "schedule"] },
];

export function blockLabel(type: BlockType, settings: Record<string, unknown>): string {
  const label = typeof settings.label === "string" ? settings.label.trim() : "";
  return label || BLOCKS[type].label;
}

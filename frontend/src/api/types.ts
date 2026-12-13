// 與後端 catalyflow.flowspec.model 及各 API 回應對應的型別。

export type BlockType =
  | "input"
  | "doc_parse"
  | "agent"
  | "tool"
  | "knowledge"
  | "condition"
  | "approval"
  | "safety"
  | "schedule"
  | "output";

export type PortType = "text" | "document" | "data";

export interface Block {
  id: string;
  type: BlockType;
  settings: Record<string, unknown>;
  position: { x: number; y: number };
}

export interface Link {
  source: string;
  source_port: string;
  target: string;
  target_port: string;
}

export interface FlowSpec {
  format_version: 1;
  blocks: Block[];
  links: Link[];
}

export interface ValidationIssue {
  block_id: string | null;
  code: string;
  message: string;
}

export interface LastRun {
  status: RunStatus;
  created_at: string;
}

export interface FlowSummary {
  id: string;
  name: string;
  version: number;
  created_at: string;
  updated_at: string;
  block_types: BlockType[];
  last_run: LastRun | null;
  live_version: number | null;
}

export interface Template {
  key: string;
  name: string;
  description: string;
  spec: FlowSpec;
}

export interface FlowDetail {
  id: string;
  name: string;
  version: number;
  created_at: string;
  updated_at: string;
  spec: FlowSpec;
  live_version: number | null;
}

/** 同一個流程在 CatalyFlow 與編譯後 Langflow 的規模比較（由後端實際編譯算出）。 */
export interface FlowStats {
  blocks: number;
  components: number;
  links: number;
  segments: number;
}

export interface FlowVersion {
  id: string;
  number: number;
  created_at: string;
  live: boolean;
  promotion: { created_at: string; forced: boolean; reason: string | null } | null;
}

/** 設為上線版前的檢查（設計文件 9.3）：只有 regression 可以附理由強制上線。 */
export interface PromotionCheck {
  allowed: boolean;
  code: "ok" | "first_version" | "no_test_sets" | "needs_comparison" | "incomplete" | "regression";
  message: string;
  comparison_id: string | null;
  test_set_id: string | null;
}

export type RunStatus =
  | "queued"
  | "running"
  | "done"
  | "failed"
  | "awaiting_approval"
  | "rejected"
  | "blocked";
/** skipped：執行成功結束時沒有走到的積木，例如條件分支沒走的路線。 */
export type StepStatus =
  | "pending"
  | "running"
  | "done"
  | "failed"
  | "skipped"
  | "awaiting_approval"
  | "rejected"
  | "blocked";

export interface RunStep {
  block_id: string;
  status: StepStatus;
  output_preview: string | null;
  error: string | null;
  elapsed_ms: number | null;
}

export interface RunOutput {
  block_id: string;
  content: string;
}

export interface Run {
  id: string;
  flow_id: string;
  flow_name: string;
  version: number;
  batch_id: string | null;
  trigger: string;
  status: RunStatus;
  input_kind: "text" | "file";
  input_name: string;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RunDetail extends Run {
  spec: FlowSpec;
  steps: RunStep[];
  outputs: RunOutput[];
}

export interface Batch {
  id: string;
  created_at: string;
  stats: { total: number; queued: number; running: number; done: number; failed: number };
  runs: Run[];
}

export interface StartRunResult {
  batch_id: string | null;
  run_ids: string[];
}

export type ApprovalStatus = "pending" | "approved" | "rejected" | "expired" | "cancelled";

export interface Approval {
  id: string;
  run_id: string;
  flow_id: string;
  flow_name: string;
  version: number;
  block_id: string;
  block_label: string;
  status: ApprovalStatus;
  content: string;
  confidence: number | null;
  instructions: string;
  edited: boolean;
  note: string | null;
  created_at: string;
  decided_at: string | null;
  expires_at: string;
}

export interface TestSet {
  id: string;
  flow_id: string;
  name: string;
  input_kind: "file" | "text";
  created_at: string;
}

export interface TestCase {
  id: string;
  position: number;
  input_text: string | null;
  input_file: string | null;
  expected: string | null;
}

export interface TestSetDetail extends TestSet {
  cases: TestCase[];
}

export type ScoreMode = "exact" | "contains" | "judge";

export interface ComparisonRequest {
  test_set_id: string;
  version_a: number;
  version_b: number;
  output_block_id?: string;
  scoring: { mode: ScoreMode; judge_model?: string };
}

export interface ComparisonStats {
  accuracy: number;
  avg_ms: number;
  passed: number;
  scored: number;
  unscorable: number;
  execution_failed: number;
  execution_failed_without_expected: number;
}

export interface ComparisonSummary {
  a: ComparisonStats;
  b: ComparisonStats;
  regressions: number;
  improvements: number;
}

export interface Comparison {
  id: string;
  flow_id: string;
  test_set_id: string;
  version_a: number;
  version_b: number;
  output_block_id: string;
  scoring: { mode: ScoreMode; judge_model?: string };
  status: "running" | "done";
  created_at: string;
  finished_at: string | null;
  summary: ComparisonSummary | null;
}

export interface ComparisonSide {
  run_id: string;
  status: RunStatus;
  assessment: "pending" | "scored" | "unscorable" | "execution_failed";
  output: string | null;
  passed: boolean | null;
  elapsed_ms: number | null;
}

export interface ComparisonRow {
  case: TestCase;
  a: ComparisonSide;
  b: ComparisonSide;
  regression: boolean;
}

export interface ComparisonDetail extends Comparison {
  items: ComparisonRow[];
  progress: { scored: number; total: number };
}

/** SSE 事件：先送 snapshot，之後是步驟事件，最後是 run_end。 */
export type RunEvent =
  | { type: "snapshot"; status: RunStatus; error: string | null; steps: RunStep[] }
  | { type: "run_end"; status: RunStatus; error: string | null }
  | (RunStep & { type?: undefined });

export interface OllamaStatus {
  reachable: boolean;
  version: string | null;
  missing: string[];
  url: string;
}

export type DocumentStatus = "queued" | "processing" | "ready" | "failed";

export interface KbDocument {
  id: string;
  filename: string;
  status: DocumentStatus;
  error: string | null;
  chunks: number;
  created_at: string;
}

export interface KnowledgeBase {
  id: string;
  name: string;
  created_at: string;
  documents: KbDocument[];
}

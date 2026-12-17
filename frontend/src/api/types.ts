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

/** Agent 使用一次工具或委派一位下屬；seq 在同一次執行、同一個 caller 內從 1 起算。 */
export interface RunCall {
  caller: string;
  callee: string;
  seq: number;
  status: "running" | "done" | "failed" | "limit";
  task_preview: string | null;
  result_preview: string | null;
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
  /** 第幾次嘗試；排程失敗重試時從 2 起算。 */
  attempt: number;
  /** 重試的執行指向第一次的執行。 */
  retry_of: string | null;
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
  calls: RunCall[];
}

export interface Batch {
  id: string;
  created_at: string;
  stats: {
    total: number; queued: number; running: number; done: number; failed: number;
    awaiting_approval?: number; rejected?: number; blocked?: number;
  };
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
  progress: { finished: number; scored: number; total: number };
}

/** SSE 事件：先送 snapshot，之後是步驟事件，最後是 run_end。 */
export type RunEvent =
  | { type: "snapshot"; status: RunStatus; error: string | null; steps: RunStep[]; calls?: RunCall[] }
  | { type: "run_end"; status: RunStatus; error: string | null }
  | ({ type: "call" } & RunCall)
  | (RunStep & { type?: undefined });

/** 排程：時間與輸入跟著上線版的排程積木，這裡只管暫停、恢復、立即執行與收件匣。 */
export interface Schedule {
  flow_id: string;
  flow_name: string;
  live_version: number;
  cron: string;
  kind: "text" | "file";
  paused: boolean;
  next_fires: string[];
  last_fired_at: string | null;
  inbox_pending: number;
  recent_runs: Run[];
}

export interface Inbox {
  folder: string;
  pending: string[];
  processed_count: number;
}

export interface Notification {
  id: string;
  created_at: string;
  kind: string;
  title: string;
  body: string;
  link: string;
  read_at: string | null;
}

export type AuditKind =
  | "security_block"
  | "approval_decision"
  | "version_promoted"
  | "schedule_changed"
  | "retry_exhausted";

export interface AuditEvent {
  id: string;
  created_at: string;
  kind: AuditKind;
  run_id: string | null;
  flow_id: string | null;
  actor: "system" | "console" | "scheduler";
  /** 已遮罩的摘要。 */
  summary: string;
  detail: Record<string, unknown>;
}

export interface Dashboard {
  auto_runs_today: number;
  pending_approvals: number;
  latest_comparison: {
    id: string;
    flow_name: string;
    version_a: number;
    version_b: number;
    accuracy_a: number;
    accuracy_b: number;
    regressions: number;
  } | null;
  blocked_today: number;
  recent_runs: Run[];
  latest_collaboration: {
    run_id: string;
    flow_name: string;
    started_at: string;
    calls: { caller: string; callee: string; caller_label: string; callee_label: string; count: number; elapsed_ms: number }[];
  } | null;
}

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

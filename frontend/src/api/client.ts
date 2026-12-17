import type {
  Approval,
  ApprovalStatus,
  AuditEvent,
  AuditKind,
  Batch,
  Comparison,
  ComparisonDetail,
  ComparisonRequest,
  Dashboard,
  FlowDetail,
  FlowSpec,
  FlowStats,
  FlowSummary,
  FlowVersion,
  Inbox,
  KnowledgeBase,
  Notification,
  OllamaStatus,
  PromotionCheck,
  Run,
  RunDetail,
  RunEvent,
  Schedule,
  StartRunResult,
  Template,
  TestSet,
  TestSetDetail,
  ValidationIssue,
} from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public issues?: ValidationIssue[],
    /** 409 等回應附帶的結構化內容（例如最新的上線檢查） */
    public detail?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const UNREACHABLE = "無法連線到 CatalyFlow 服務，請確認後端正在執行（./catalyflow status）。";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError(0, UNREACHABLE);
  }
  if (response.status === 204) return undefined as T;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const issues: ValidationIssue[] | undefined = body?.issues;
    const message =
      (issues && issues.map((i) => i.message).join(" ")) ||
      (typeof body?.detail === "string" ? body.detail : null) ||
      (typeof body?.detail?.message === "string" ? body.detail.message : null) ||
      `服務回應錯誤（HTTP ${response.status}）。`;
    throw new ApiError(response.status, message, issues, body?.detail);
  }
  return body as T;
}

function json(method: string, data: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
}

function query(params: Record<string, string | number | undefined>): string {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== "");
  return entries.length ? `?${new URLSearchParams(entries.map(([k, v]) => [k, String(v)]))}` : "";
}

function filesForm(files: File[]): FormData {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  return form;
}

export const api = {
  listTemplates: () => request<Template[]>("/templates"),
  listFlows: () => request<FlowSummary[]>("/flows"),
  getFlow: (id: string, version?: number) =>
    request<FlowDetail>(`/flows/${id}${query({ version })}`),
  createFlow: (name: string, spec: FlowSpec) =>
    request<{ id: string; name: string; version: number }>("/flows", json("POST", { name, spec })),
  /** baseVersion：編輯時所根據的版號；流程已在別處更新時後端回 409。 */
  saveFlow: (id: string, spec: FlowSpec, name?: string, baseVersion?: number) =>
    request<{ version: number }>(`/flows/${id}`, json("PUT", { name, spec, base_version: baseVersion })),
  renameFlow: (id: string, name: string) =>
    request<{ id: string; name: string; version: number }>(`/flows/${id}`, json("PATCH", { name })),
  archiveFlow: (id: string) => request<void>(`/flows/${id}`, { method: "DELETE" }),
  listVersions: (id: string) => request<FlowVersion[]>(`/flows/${id}/versions`),
  validateFlow: (id: string, spec?: FlowSpec) =>
    request<{ issues: ValidationIssue[] }>(`/flows/${id}/validate`, json("POST", { spec })),
  flowStats: (id: string) => request<FlowStats>(`/flows/${id}/stats`),
  promotionCheck: (id: string, version: number) =>
    request<PromotionCheck>(`/flows/${id}/versions/${version}/promotion-check`),
  /** forceReason：只有檢查結果是退步時才能附理由強制上線。 */
  promote: (id: string, version: number, forceReason?: string) =>
    request<{ live_version: number }>(
      `/flows/${id}/versions/${version}/promote`,
      json("POST", forceReason ? { force_reason: forceReason } : {}),
    ),
  exportFlowUrl: (id: string, version?: number) => `/api/flows/${id}/export${query({ version })}`,

  /** version：要執行的版本（編輯器畫面上的版本）；不指定時用最新版。 */
  startRun: (id: string, input: { text: string } | { files: File[] }, version?: number) =>
    request<StartRunResult>(
      `/flows/${id}/runs${query({ version })}`,
      "files" in input
        ? { method: "POST", body: filesForm(input.files) }
        : json("POST", { text: input.text }),
    ),
  listRuns: (params: { flow_id?: string; status?: string; trigger?: string; limit?: number } = {}) =>
    request<Run[]>(`/runs${query(params)}`),
  getRun: (id: string) => request<RunDetail>(`/runs/${id}`),
  getBatch: (id: string) => request<Batch>(`/batches/${id}`),
  /** 訂閱執行進度；連線中斷時關閉並呼叫 onLost，讓呼叫端改用查詢補上狀態。 */
  subscribeRun: (id: string, onEvent: (event: RunEvent) => void, onLost?: () => void): (() => void) => {
    const source = new EventSource(`/api/runs/${id}/events`);
    let ended = false;
    source.onmessage = (message) => {
      const event = JSON.parse(message.data) as RunEvent;
      onEvent(event);
      if (event.type === "run_end") {
        ended = true;
        source.close();
      }
    };
    source.onerror = () => {
      if (ended) return;
      source.close();
      onLost?.();
    };
    return () => {
      ended = true;
      source.close();
    };
  },

  listApprovals: (status?: ApprovalStatus) => request<Approval[]>(`/approvals${query({ status })}`),
  approve: (id: string, decision: { content?: string; note?: string } = {}) =>
    request<Approval>(`/approvals/${id}/approve`, json("POST", decision)),
  reject: (id: string, decision: { note?: string } = {}) =>
    request<Approval>(`/approvals/${id}/reject`, json("POST", decision)),

  listTestSets: (flowId: string) => request<TestSet[]>(`/flows/${flowId}/test-sets`),
  getTestSet: (id: string) => request<TestSetDetail>(`/test-sets/${id}`),
  uploadTestSet: (flowId: string, name: string, cases: File, files: File[]) => {
    const form = filesForm(files);
    form.append("name", name);
    form.append("cases", cases);
    return request<TestSet>(`/flows/${flowId}/test-sets`, { method: "POST", body: form });
  },
  listComparisons: (flowId: string) => request<Comparison[]>(`/flows/${flowId}/comparisons`),
  createComparison: (flowId: string, comparison: ComparisonRequest) =>
    request<Comparison>(`/flows/${flowId}/comparisons`, json("POST", comparison)),
  getComparison: (id: string) => request<ComparisonDetail>(`/comparisons/${id}`),

  listModels: () => request<{ models: string[] }>("/system/models").then((r) => r.models),
  ollamaStatus: () => request<OllamaStatus>("/system/ollama"),

  listKnowledgeBases: () => request<KnowledgeBase[]>("/knowledge-bases"),
  createKnowledgeBase: (name: string) =>
    request<{ id: string; name: string }>("/knowledge-bases", json("POST", { name })),
  uploadDocuments: (kbId: string, files: File[]) =>
    request<{ document_ids: string[] }>(`/knowledge-bases/${kbId}/documents`, {
      method: "POST",
      body: filesForm(files),
    }),
  deleteDocument: (kbId: string, docId: string) =>
    request<void>(`/knowledge-bases/${kbId}/documents/${docId}`, { method: "DELETE" }),

  listSchedules: () => request<Schedule[]>("/schedules"),
  pauseSchedule: (flowId: string) => request<{ paused: boolean }>(`/schedules/${flowId}/pause`, { method: "POST" }),
  resumeSchedule: (flowId: string) => request<{ paused: boolean }>(`/schedules/${flowId}/resume`, { method: "POST" }),
  runScheduleNow: (flowId: string) =>
    request<{ batch_id: string | null; run_ids: string[] }>(`/schedules/${flowId}/run-now`, { method: "POST" }),
  getInbox: (flowId: string) => request<Inbox>(`/flows/${flowId}/inbox`),
  uploadInbox: (flowId: string, files: File[]) =>
    request<Inbox>(`/flows/${flowId}/inbox`, { method: "POST", body: filesForm(files) }),

  listNotifications: () => request<Notification[]>("/notifications"),
  readNotification: (id: string) => request<Notification>(`/notifications/${id}/read`, { method: "POST" }),
  readAllNotifications: () => request<{ ok: boolean }>("/notifications/read-all", { method: "POST" }),

  listAudit: (params: { kind?: AuditKind; run_id?: string; limit?: number } = {}) =>
    request<AuditEvent[]>(`/audit${query(params)}`),
  dashboard: () => request<Dashboard>("/dashboard"),
};

import type { RunStatus, StepStatus } from "../api/types";

const LABELS: Record<RunStatus | StepStatus, string> = {
  queued: "排隊中",
  pending: "等待",
  running: "執行中",
  done: "完成",
  failed: "失敗",
  skipped: "未經過",
};

const CLASSES: Record<RunStatus | StepStatus, string> = {
  queued: "s-wait",
  pending: "s-wait",
  running: "s-run",
  done: "s-done",
  failed: "s-fail",
  skipped: "s-skip",
};

export function StatusBadge({ status, label }: { status: RunStatus | StepStatus; label?: string }) {
  return (
    <span className={`status ${CLASSES[status]}`}>
      <span className="dot" />
      {label ?? LABELS[status]}
    </span>
  );
}

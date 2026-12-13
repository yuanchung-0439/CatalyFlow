from dataclasses import dataclass
from enum import StrEnum


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"  # 執行結束時沒有走到的積木（例如條件分支沒走的路線）
    AWAITING = "awaiting_approval"
    REJECTED = "rejected"
    BLOCKED = "blocked"


FINISHED_STEPS = {
    StepStatus.DONE, StepStatus.FAILED, StepStatus.SKIPPED, StepStatus.REJECTED, StepStatus.BLOCKED
}


@dataclass
class StepEvent:
    block_id: str
    status: StepStatus
    output: str | None = None
    error: str | None = None
    elapsed_ms: int | None = None

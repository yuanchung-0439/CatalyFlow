from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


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


@dataclass
class CallEvent:
    """Agent 使用一次工具（或委派一位下屬）；seq 在同一次執行、同一個 caller 內從 1 起算。"""

    caller: str
    callee: str
    seq: int
    status: Literal["running", "done", "failed", "limit"]
    task: str | None = None
    result: str | None = None
    error: str | None = None
    elapsed_ms: int | None = None

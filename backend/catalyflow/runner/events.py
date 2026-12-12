from dataclasses import dataclass
from enum import StrEnum


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"  # 執行成功結束時沒有走到的積木（例如條件分支沒走的路線）


@dataclass
class StepEvent:
    block_id: str
    status: StepStatus
    output: str | None = None
    error: str | None = None
    elapsed_ms: int | None = None

from dataclasses import dataclass
from enum import StrEnum


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StepEvent:
    block_id: str
    status: StepStatus
    output: str | None = None
    error: str | None = None
    elapsed_ms: int | None = None

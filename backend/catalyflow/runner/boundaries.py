"""切段點的閘道：每段結束後，交給下一段之前要先經過這裡（繼續、暫停等人審、攔下）。"""

import uuid
from dataclasses import dataclass
from typing import Literal

from catalyflow.flowspec.model import Block


@dataclass
class BoundaryOutcome:
    action: Literal["continue", "pause", "block"]
    text: str | None = None  # 繼續時交給下一段的文字；None 表示原樣交出
    reason: str | None = None  # 攔下的原因（已遮罩，會顯示給使用者）


async def check_run_input(run_id: uuid.UUID, text: str) -> BoundaryOutcome:
    """文字輸入在跑第一段之前的檢查。"""
    return BoundaryOutcome("continue")


async def handle_boundary(run_id: uuid.UUID, block: Block, text: str) -> BoundaryOutcome:
    """文件解析之後、人工審核與安全檢查積木的處理。"""
    return BoundaryOutcome("continue")

"""照段落執行積木：依連線順序把每塊積木的輸出交給下一塊。"""

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from catalyflow.engine.blocks import execute_block
from catalyflow.engine.ollama_api import OllamaUnavailable
from catalyflow.engine.plan import PlannedSegment, topological_order
from catalyflow.flowspec.model import BlockType
from catalyflow.runner.events import CallEvent, StepEvent, StepStatus

logger = logging.getLogger(__name__)

OnEvent = Callable[[StepEvent | CallEvent], Awaitable[None]]


@dataclass
class SegmentResult:
    outputs: dict[str, str] = field(default_factory=dict)
    handoffs: dict[str, str] = field(default_factory=dict)  # 切段點 id → 交給下一段的文字
    failed_block: str | None = None
    error: str | None = None


class StepEventError(Exception):
    def __init__(self, block_id: str):
        super().__init__(f"無法儲存積木「{block_id}」的執行狀態，請確認資料庫連線後重試。")
        self.block_id = block_id


def humanize_error(exc: Exception, block_id: str) -> str:
    if isinstance(exc, OllamaUnavailable | StepEventError):
        return str(exc)
    lines = str(exc).strip().splitlines()
    reason = f"：{lines[0][:300]}" if lines else ""
    if block_id:
        return f"這一步執行失敗{reason}。請檢查積木設定與輸入後重試。"
    return f"流程執行失敗{reason}。請檢查流程設定與輸入後重試。"


async def run_segment(seg: PlannedSegment, input_value: str, on_event: OnEvent) -> SegmentResult:
    spec = seg.spec
    blocks = {b.id: b for b in spec.blocks}
    members = set(seg.block_ids)
    tool_blocks = {link.source for link in spec.links if link.target_port == "tools"}
    feeding = {link.target: link for link in spec.links if link.target_port == "in"}
    values: dict[tuple[str, str], str] = {}
    received: dict[str, str] = {}
    result = SegmentResult()

    async def report(event: StepEvent | CallEvent) -> None:
        try:
            await on_event(event)
        except Exception as exc:
            raise StepEventError(
                event.block_id if isinstance(event, StepEvent) else event.caller
            ) from exc

    for block_id in topological_order(spec):
        if block_id not in members or block_id in tool_blocks:
            continue
        block = blocks[block_id]
        link = feeding.get(block_id)
        if link is None or link.source == seg.entry_block:
            text = input_value
        elif (link.source, link.source_port) in values:
            text = values[(link.source, link.source_port)]
        else:
            continue  # 條件分支沒有走到這塊積木
        received[block_id] = text
        started = time.monotonic()
        try:
            await report(StepEvent(block_id, StepStatus.RUNNING))
            outputs = await execute_block(block, text, seg, report)
            for port, value in outputs.items():
                values[(block_id, port)] = value
            elapsed = int((time.monotonic() - started) * 1000)
            first = next(iter(outputs.values()), None)
            await report(StepEvent(block_id, StepStatus.DONE, output=first, elapsed_ms=elapsed))
        except Exception as exc:
            failed = exc.block_id if isinstance(exc, StepEventError) else block_id
            message = humanize_error(exc, failed)
            if block.type == BlockType.DOC_PARSE and not isinstance(exc, StepEventError):
                logger.warning("文件解析失敗：%s", exc)
                message = f"無法解析「{Path(text).name}」，請檢查檔案是否損毀，或開啟 OCR 後重試。"
            result.failed_block, result.error = failed, message
            try:
                await on_event(StepEvent(failed, StepStatus.FAILED, error=message))
            except Exception:
                logger.warning("無法儲存積木 %s 的失敗狀態", failed)
            return result

    result.outputs = {b: received[b] for b in seg.output_blocks if b in received}
    for boundary in seg.exits:
        if boundary in seg.passthrough:
            continue
        if boundary in members:
            handed = values.get((boundary, "out"))
        else:
            upstream = feeding[boundary]
            handed = values.get((upstream.source, upstream.source_port))
        if handed is not None:
            result.handoffs[boundary] = handed
    return result

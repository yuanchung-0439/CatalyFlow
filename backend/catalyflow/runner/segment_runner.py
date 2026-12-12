import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from catalyflow.compiler.compile import CompiledSegment
from catalyflow.compiler.expand import block_id_of
from catalyflow.config import get_settings
from catalyflow.runner.events import StepEvent, StepStatus

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
Execute = Callable[[dict[str, Any], str, Emit], Awaitable[None]]
OnEvent = Callable[[StepEvent], Awaitable[None]]

SYNTHETIC_NODE = re.compile(r"^seg\d+__(input|handoff)$")
MODEL_MISSING = re.compile(r"model ['\"]?([\w.:/\-]+)['\"]? not found", re.IGNORECASE)
UNREACHABLE = ("connection refused", "connecterror", "failed to connect", "cannot connect")


@dataclass
class SegmentResult:
    outputs: dict[str, str] = field(default_factory=dict)
    failed_block: str | None = None
    error: str | None = None


def humanize_error(exc: Exception, block_id: str) -> str:
    text = f"{type(exc).__name__}: {exc}"
    missing = MODEL_MISSING.search(text)
    if missing:
        name = missing.group(1)
        return f"模型 {name} 尚未下載，請執行 ollama pull {name}"
    if any(marker in text.lower() for marker in UNREACHABLE):
        return f"無法連線到 Ollama（{get_settings().ollama_url}），請確認 Ollama 正在執行"
    first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{type(exc).__name__}：{first_line}" if first_line else type(exc).__name__


async def lfx_execute(flow: dict[str, Any], input_value: str, emit: Emit) -> None:
    """以 lfx 執行流程，並把 event manager 的事件轉交給 emit。"""
    from lfx.events.event_manager import create_default_event_manager
    from lfx.run.base import run_flow

    queue: asyncio.Queue[tuple[Any, bytes, float]] = asyncio.Queue()
    manager = create_default_event_manager(queue=queue)

    async def pump() -> None:
        while True:
            _, data, _ = await queue.get()
            message = json.loads(data)
            await emit(message.get("event", ""), message.get("data") or {})
            queue.task_done()

    pumper = asyncio.create_task(pump())
    try:
        await run_flow(
            flow_json=json.dumps(flow),
            input_value=input_value,
            event_manager=manager,
            check_variables=False,
        )
        await queue.join()
    finally:
        pumper.cancel()


def _message_text(build_data: dict[str, Any]) -> str | None:
    message = ((build_data.get("data") or {}).get("results") or {}).get("message")
    if isinstance(message, dict):
        text = (message.get("data") or {}).get("text")
        return text if isinstance(text, str) else None
    return None


async def run_segment(
    seg: CompiledSegment, input_value: str, on_event: OnEvent, execute: Execute = lfx_execute
) -> SegmentResult:
    nodes_of: dict[str, set[str]] = {}
    for node in seg.flow["data"]["nodes"]:
        if not SYNTHETIC_NODE.match(node["id"]):
            nodes_of.setdefault(block_id_of(node["id"]), set()).add(node["id"])
    finished: dict[str, set[str]] = {block: set() for block in nodes_of}
    started_at: dict[str, float] = {}
    result = SegmentResult()

    async def emit(name: str, payload: dict[str, Any]) -> None:
        if name == "build_start" and payload.get("id"):
            node_id = payload["id"]
            block = block_id_of(node_id)
            if block in nodes_of and block not in started_at:
                started_at[block] = time.monotonic()
                await on_event(StepEvent(block, StepStatus.RUNNING))
        elif name == "end_vertex":
            build = payload.get("build_data") or {}
            node_id = build.get("id", "")
            text = _message_text(build)
            if SYNTHETIC_NODE.match(node_id):
                if node_id.endswith("__handoff") and text is not None:
                    result.outputs["handoff"] = text
                return
            block = block_id_of(node_id)
            if block not in nodes_of:
                return
            finished[block].add(node_id)
            if block in seg.output_blocks and text is not None:
                result.outputs[block] = text
            if finished[block] == nodes_of[block]:
                elapsed = int((time.monotonic() - started_at.get(block, time.monotonic())) * 1000)
                await on_event(StepEvent(block, StepStatus.DONE, output=text, elapsed_ms=elapsed))

    try:
        await execute(seg.flow, input_value, emit)
    except Exception as exc:  # noqa: BLE001 - 任何元件錯誤都要轉成可讀訊息
        running = [b for b in started_at if finished[b] != nodes_of[b]]
        failed = running[-1] if running else next(iter(nodes_of), None)
        result.failed_block = failed
        result.error = humanize_error(exc, failed or "")
        if failed:
            await on_event(StepEvent(failed, StepStatus.FAILED, error=result.error))
    return result

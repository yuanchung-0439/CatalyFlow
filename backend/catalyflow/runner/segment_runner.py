import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lfx.run.base import RunError

from catalyflow.compiler.compile import HANDOFF_MARK, SYNTHETIC_NODE, CompiledSegment
from catalyflow.compiler.expand import block_id_of
from catalyflow.config import get_settings
from catalyflow.runner.events import StepEvent, StepStatus

logger = logging.getLogger(__name__)

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
Execute = Callable[[dict[str, Any], str, Emit], Awaitable[None]]
OnEvent = Callable[[StepEvent], Awaitable[None]]

MODEL_MISSING = re.compile(r"model ['\"]?([\w.:/\-]+)['\"]? not found", re.IGNORECASE)
UNREACHABLE = ("connection refused", "connecterror", "failed to connect", "cannot connect")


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
    if isinstance(exc, RunError):
        cause = exc.original_exception or exc.__cause__
        if isinstance(cause, Exception):
            exc = cause
    if isinstance(exc, StepEventError):
        return str(exc)
    text = f"{type(exc).__name__}: {exc}"
    missing = MODEL_MISSING.search(text)
    if missing:
        name = missing.group(1)
        return f"模型 {name} 尚未下載，請執行 ollama pull {name}"
    if any(marker in text.lower() for marker in UNREACHABLE):
        return f"無法連線到 Ollama（{get_settings().ollama_url}），請確認 Ollama 正在執行"
    lines = str(exc).strip().splitlines()
    reason = f"：{lines[0][:300]}" if lines else ""
    if block_id:
        return f"這一步執行失敗{reason}。請檢查積木設定與輸入後重試。"
    return f"流程執行失敗{reason}。請檢查流程設定與輸入後重試。"


def enable_ssrf_protection() -> None:
    """讀取網頁工具不得連到內部位址（localhost、私有網段、雲端 metadata）。lfx 預設關閉這項檢查。"""
    from lfx.services.deps import get_settings_service

    service = get_settings_service()
    if service is None:
        raise RuntimeError("lfx 的設定服務沒有初始化，無法啟用內部位址的連線限制。")
    service.settings.ssrf_protection_enabled = True


async def lfx_execute(flow: dict[str, Any], input_value: str, emit: Emit) -> None:
    """以 lfx 執行流程，並把 event manager 的事件轉交給 emit。"""
    from lfx.events.event_manager import create_default_event_manager
    from lfx.run.base import run_flow

    enable_ssrf_protection()

    queue: asyncio.Queue[tuple[Any, bytes, float]] = asyncio.Queue()
    manager = create_default_event_manager(queue=queue)
    stop = (None, b"", 0.0)

    async def pump() -> None:
        error: Exception | None = None
        while True:
            item = await queue.get()
            try:
                if item is stop:
                    break
                if error is None:
                    message = json.loads(item[1])
                    await emit(message.get("event", ""), message.get("data") or {})
            except Exception as exc:
                error = exc
            finally:
                queue.task_done()
        if error is not None:
            raise error

    pumper = asyncio.create_task(pump())
    try:
        run_error: Exception | None = None
        try:
            await run_flow(
                flow_json=json.dumps(flow),
                input_value=input_value,
                event_manager=manager,
                check_variables=False,
            )
        except Exception as exc:
            run_error = exc
        queue.put_nowait(stop)
        await pumper
        if run_error is not None:
            raise run_error
    finally:
        if not pumper.done():
            pumper.cancel()
        await asyncio.gather(pumper, return_exceptions=True)


def _message_text(build_data: dict[str, Any]) -> str | None:
    """取出節點輸出的文字。

    對話節點的訊息在 results.message；其他元件（Agent、文件解析…）的文字輸出在
    outputs.<輸出名稱>.message，型別為 text。
    """
    data = build_data.get("data") or {}
    message = (data.get("results") or {}).get("message")
    if isinstance(message, dict):
        text = (message.get("data") or {}).get("text")
        if isinstance(text, str):
            return text
    for output in (data.get("outputs") or {}).values():
        if isinstance(output, dict) and output.get("type") == "text":
            text = output.get("message")
            if isinstance(text, str):
                return text
    return None


async def run_segment(
    seg: CompiledSegment, input_value: str, on_event: OnEvent, execute: Execute = lfx_execute
) -> SegmentResult:
    assert seg.flow is not None, "沒有積木的段落不需要執行"
    nodes_of: dict[str, set[str]] = {}
    doc_parse_blocks = set()
    for node in seg.flow["data"]["nodes"]:
        if not SYNTHETIC_NODE.match(node["id"]):
            block = block_id_of(node["id"])
            nodes_of.setdefault(block, set()).add(node["id"])
            if node["data"]["type"] == "DoclingInline":
                doc_parse_blocks.add(block)
    finished: dict[str, set[str]] = {block: set() for block in nodes_of}
    last_text: dict[str, str] = {}
    started_at: dict[str, float] = {}
    result = SegmentResult()

    async def report(event: StepEvent) -> None:
        try:
            await on_event(event)
        except Exception as exc:
            raise StepEventError(event.block_id) from exc

    async def emit(name: str, payload: dict[str, Any]) -> None:
        if name == "build_start" and payload.get("id"):
            node_id = payload["id"]
            block = block_id_of(node_id)
            if block in nodes_of and block not in started_at:
                started_at[block] = time.monotonic()
                await report(StepEvent(block, StepStatus.RUNNING))
        elif name == "end_vertex":
            build = payload.get("build_data") or {}
            node_id = build.get("id", "")
            text = _message_text(build)
            if SYNTHETIC_NODE.match(node_id):
                if HANDOFF_MARK in node_id and text is not None:
                    result.handoffs[node_id.split(HANDOFF_MARK, 1)[1]] = text
                return
            block = block_id_of(node_id)
            if block not in nodes_of:
                return
            finished[block].add(node_id)
            if text is not None:
                last_text[block] = text
            if block in seg.output_blocks and text is not None:
                result.outputs[block] = text
            if finished[block] == nodes_of[block]:
                elapsed = int((time.monotonic() - started_at.get(block, time.monotonic())) * 1000)
                output = last_text.get(block)
                await report(StepEvent(block, StepStatus.DONE, output=output, elapsed_ms=elapsed))

    try:
        await execute(seg.flow, input_value, emit)
    except Exception as exc:
        running = [b for b in started_at if finished[b] != nodes_of[b]]
        failed = running[-1] if running else next(iter(nodes_of), None)
        if isinstance(exc, StepEventError):
            failed = exc.block_id
        message = humanize_error(exc, failed or "")
        if failed in doc_parse_blocks and not isinstance(exc, StepEventError):
            filename = Path(input_value).name
            message = f"無法解析「{filename}」，請檢查檔案是否損毀，或開啟 OCR 後重試。"
        result.failed_block = failed
        result.error = message
        if failed:
            try:
                await on_event(StepEvent(failed, StepStatus.FAILED, error=message))
            except Exception:
                logger.warning("無法儲存積木 %s 的失敗狀態", failed)
    return result

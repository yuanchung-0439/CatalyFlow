import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

import httpx
from redis.asyncio import Redis

from catalyflow.compiler.compile import CompileError, compile_flow
from catalyflow.compiler.expand import EMBEDDING_MODEL, JUDGE_MODEL
from catalyflow.config import get_settings
from catalyflow.db.models import FlowVersion, Run
from catalyflow.db.queries import compile_context
from catalyflow.db.session import session_factory
from catalyflow.flowspec.model import BlockType, FlowSpec
from catalyflow.ollama import list_models, with_default_tag
from catalyflow.runner import persist
from catalyflow.runner.events import StepEvent, StepStatus
from catalyflow.runner.segment_runner import humanize_error, run_segment

logger = logging.getLogger(__name__)

Publish = Callable[[uuid.UUID, dict[str, Any]], Awaitable[None]]


def channel(run_id: uuid.UUID) -> str:
    return f"run:{run_id}"


@lru_cache
def redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url)


async def redis_publish(run_id: uuid.UUID, message: dict[str, Any]) -> None:
    await redis_client().publish(channel(run_id), json.dumps(message, ensure_ascii=False))


def step_message(event: StepEvent) -> dict[str, Any]:
    return {
        "block_id": event.block_id,
        "status": event.status.value,
        "output_preview": persist.preview(event.output),
        "error": event.error,
        "elapsed_ms": event.elapsed_ms,
    }


def models_needed(spec: FlowSpec) -> list[tuple[str, str]]:
    """回傳（積木 id, 模型名稱），依流程順序列出需要 Ollama 的積木。"""
    needed = []
    for block in spec.blocks:
        if block.type == BlockType.AGENT:
            needed.append((block.id, str(block.settings.get("model", ""))))
        elif block.type == BlockType.KNOWLEDGE:
            needed.append((block.id, EMBEDDING_MODEL))
        elif block.type == BlockType.CONDITION and block.settings.get("mode") == "llm_judge":
            needed.append((block.id, JUDGE_MODEL))
    return needed


async def ollama_problem(spec: FlowSpec) -> tuple[str, str] | None:
    """執行前檢查 Ollama 與模型；有問題時回傳（積木 id, 錯誤訊息）。"""
    needed = models_needed(spec)
    if not needed:
        return None
    try:
        installed = {with_default_tag(name) for name in await list_models()}
    except httpx.HTTPError:
        url = get_settings().ollama_url
        return needed[0][0], f"無法連線到 Ollama（{url}），請確認 Ollama 正在執行"
    for block_id, model in needed:
        if with_default_tag(model) not in installed:
            return block_id, f"模型 {model} 尚未下載，請執行 ollama pull {model}"
    return None


async def execute_run(
    run_id: uuid.UUID, *, runner: Any = run_segment, publish: Publish = redis_publish
) -> None:
    """執行一筆紀錄：編譯它綁定的版本，逐段執行，前一段的 handoff 當下一段的輸入。"""
    sessions = session_factory()

    async def publish_event(message: dict[str, Any]) -> None:
        try:
            await publish(run_id, message)
        except Exception as exc:
            logger.warning("執行 %s 的 Redis 事件發布失敗（%s）", run_id, type(exc).__name__)

    async def finish(status: str, error: str | None = None) -> None:
        async with sessions() as session:
            await persist.mark_run(session, run_id, status, error)
            await session.commit()
        await publish_event({"type": "run_end", "status": status, "error": error})

    finished_blocks: set[str] = set()

    async def on_event(event: StepEvent) -> None:
        if event.status in (StepStatus.DONE, StepStatus.FAILED, StepStatus.SKIPPED):
            finished_blocks.add(event.block_id)
        async with sessions() as session:
            await persist.record_step(session, run_id, event)
            await session.commit()
        await publish_event(step_message(event))

    async def run_flow() -> None:
        async with sessions() as session:
            run = await session.get(Run, run_id)
            if run is None:
                logger.warning("找不到執行 %s", run_id)
                return
            version = await session.get(FlowVersion, run.flow_version_id)
            assert version is not None
            spec = FlowSpec.model_validate(version.spec)
            input_value = run.input_ref
            ctx = await compile_context(session)
            await persist.mark_run(session, run_id, "running")
            await session.commit()

        problem = await ollama_problem(spec)
        if problem is not None:
            block_id, message = problem
            await on_event(StepEvent(block_id, StepStatus.FAILED, error=message))
            await finish("failed", message)
            return
        compiled = compile_flow(spec, ctx)
        outputs: dict[str, str] = {}
        current = input_value
        for segment in compiled.segments:
            result = await runner(segment, current, on_event)
            if result.failed_block is not None or result.error:
                await finish("failed", result.error or "積木執行失敗，請檢查積木設定與輸入後重試。")
                return
            outputs.update({k: v for k, v in result.outputs.items() if k != "handoff"})
            current = result.outputs.get("handoff", "")
        for block in spec.blocks:
            if block.id not in finished_blocks:
                await on_event(StepEvent(block.id, StepStatus.SKIPPED))
        async with sessions() as session:
            await persist.record_run_result(session, run_id, outputs)
            await session.commit()
        await finish("done")

    try:
        try:
            await run_flow()
        except CompileError as exc:
            await finish("failed", f"流程無法編譯：{exc}")
        except Exception as exc:
            logger.exception("執行 %s 失敗", run_id)
            await finish("failed", humanize_error(exc, ""))
    except asyncio.CancelledError:
        try:
            await finish("failed", "執行超過時間限制或被中止，請重新執行。")
        except Exception:
            logger.exception("無法儲存執行 %s 中止後的狀態", run_id)
        raise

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
from catalyflow.compiler.segment import GATES
from catalyflow.config import get_settings
from catalyflow.db.models import FlowVersion, Run
from catalyflow.db.queries import compile_context
from catalyflow.db.session import session_factory
from catalyflow.flowspec.blocks import START_TYPES
from catalyflow.flowspec.model import Block, BlockType, FlowSpec
from catalyflow.ollama import list_models, with_default_tag
from catalyflow.runner import boundaries, persist, rawstore
from catalyflow.runner.events import StepEvent, StepStatus
from catalyflow.runner.segment_runner import SegmentResult, humanize_error, run_segment
from catalyflow.safety.guard import GUARD_MODEL

logger = logging.getLogger(__name__)

Publish = Callable[[uuid.UUID, dict[str, Any]], Awaitable[None]]


def channel(run_id: uuid.UUID) -> str:
    return f"run:{run_id}"


@lru_cache
def redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url)


async def redis_publish(run_id: uuid.UUID, message: dict[str, Any]) -> None:
    await redis_client().publish(channel(run_id), json.dumps(message, ensure_ascii=False))


def _checks_injection(block: Block) -> bool:
    """這個積木之後會經過提示注入檢查（需要安全模型）。"""
    if block.type in START_TYPES:
        return block.settings.get("kind") == "text"
    if block.type == BlockType.SAFETY:
        return block.settings.get("injection", True) is not False
    return block.type == BlockType.DOC_PARSE


def models_needed(spec: FlowSpec) -> list[tuple[str, str]]:
    """回傳（積木 id, 模型名稱），依流程順序列出需要 Ollama 的積木。"""
    needed = []
    for block in spec.blocks:
        if _checks_injection(block):
            needed.append((block.id, GUARD_MODEL))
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
    """執行一筆紀錄：編譯它綁定的版本，依段落樹逐段執行。"""
    await _drive(run_id, None, runner, publish)


async def resume_run(
    run_id: uuid.UUID,
    gate_id: str,
    text: str,
    *,
    runner: Any = run_segment,
    publish: Publish = redis_publish,
) -> None:
    """人工審核核准後，從該審核積木之後的段落繼續執行。"""
    await _drive(run_id, (gate_id, text), runner, publish)


class _Stop(Exception):
    """執行已經以某個狀態結束（已寫入資料庫），不再處理後面的工作。"""


async def _drive(
    run_id: uuid.UUID, resume: tuple[str, str] | None, runner: Any, publish: Publish
) -> None:
    sessions = session_factory()

    async def publish_event(message: dict[str, Any]) -> None:
        try:
            await publish(run_id, message)
        except Exception as exc:
            logger.warning("執行 %s 的 Redis 事件發布失敗（%s）", run_id, type(exc).__name__)

    async def on_event(event: StepEvent) -> None:
        async with sessions() as session:
            message = await persist.record_step(session, run_id, event)
            await session.commit()
        await publish_event(message)

    async def finish(status: str, error: str | None = None, skip: list[str] | None = None) -> None:
        messages: list[dict[str, Any]] = []
        async with sessions() as session:
            if skip:
                messages += await persist.mark_skipped(session, run_id, skip)
            end = await persist.mark_run(session, run_id, status, error)
            await session.commit()
        if status in persist.TERMINAL_RUNS:
            try:
                await rawstore.purge(run_id)
            except Exception as exc:
                logger.warning("無法刪除執行 %s 暫存的原文（%s）", run_id, type(exc).__name__)
        if end is not None:
            messages.append(end)
        for message in messages:
            await publish_event(message)

    async def stop(block_id: str, status: StepStatus, reason: str, all_blocks: list[str]) -> None:
        await on_event(StepEvent(block_id, status, error=reason))
        run_status = "blocked" if status == StepStatus.BLOCKED else "failed"
        await finish(run_status, reason, skip=all_blocks)
        raise _Stop

    async def run_flow() -> None:
        async with sessions() as session:
            run = await session.get(Run, run_id)
            if run is None:
                logger.warning("找不到執行 %s", run_id)
                return
            version = await session.get(FlowVersion, run.flow_version_id)
            assert version is not None
            spec = FlowSpec.model_validate(version.spec)
            input_value, input_kind = run.input_ref, run.input_kind
            ctx = await compile_context(session)
            if resume is None:
                await persist.mark_run(session, run_id, "running")
            await session.commit()

        blocks = {b.id: b for b in spec.blocks}
        all_blocks = [b.id for b in spec.blocks]
        start = next(b.id for b in spec.blocks if b.type in START_TYPES)
        problem = await ollama_problem(spec)
        if problem is not None:
            block_id, message = problem
            await stop(block_id, StepStatus.FAILED, message, [])
        compiled = compile_flow(spec, ctx)
        child_of = {seg.entry_block: seg.index for seg in compiled.segments if seg.entry_block}

        work: list[tuple[int, str]]
        if resume is None:
            if input_kind == "text":
                raw = await rawstore.get_input(run_id)
                if raw is None:
                    message = "原始輸入已超過保存期限並依規定刪除，請重新送出。"
                    await stop(start, StepStatus.FAILED, message, [])
                input_value = raw or ""
                outcome = await boundaries.check_run_input(run_id, input_value, block_id=start)
                if outcome.action == "block":
                    await stop(start, StepStatus.BLOCKED, outcome.reason or "", all_blocks)
                if outcome.action == "fail":
                    await stop(start, StepStatus.FAILED, outcome.reason or "", all_blocks)
            work = [(0, input_value)]
        else:
            gate_id, text = resume
            await on_event(StepEvent(gate_id, StepStatus.DONE, output=text))
            work = [(child_of[gate_id], text)]

        while work:
            index, text = work.pop(0)
            segment = compiled.segments[index]
            result = SegmentResult()
            if segment.flow is not None:
                result = await runner(segment, text, on_event)
            if result.failed_block is not None or result.error:
                error = result.error or "積木執行失敗，請檢查積木設定與輸入後重試。"
                await finish("failed", error)
                return
            outputs = {k: v for k, v in result.outputs.items() if k in segment.output_blocks}
            if outputs:
                async with sessions() as session:
                    await persist.record_run_result(session, run_id, outputs)
                    await session.commit()
            for boundary in segment.exits:
                handed = text if boundary in segment.passthrough else result.handoffs.get(boundary)
                if handed is None:  # 條件分支沒有走到這個切段點
                    continue
                block = blocks[boundary]
                is_gate = block.type in GATES
                if is_gate:
                    await on_event(StepEvent(boundary, StepStatus.RUNNING))
                outcome = await boundaries.handle_boundary(run_id, block, handed)
                if outcome.action == "block":
                    await stop(boundary, StepStatus.BLOCKED, outcome.reason or "", all_blocks)
                if outcome.action == "fail":
                    await stop(boundary, StepStatus.FAILED, outcome.reason or "", all_blocks)
                if outcome.action == "pause":
                    await on_event(StepEvent(boundary, StepStatus.AWAITING))
                    continue
                forwarded = handed if outcome.text is None else outcome.text
                if is_gate:
                    await on_event(StepEvent(boundary, StepStatus.DONE, output=forwarded))
                work.append((child_of[boundary], forwarded))

        async with sessions() as session:
            await session.get(Run, run_id, with_for_update=True)  # 同一筆執行的多個續跑依序結算
            waiting = await persist.pending_approvals(session, run_id)
            await session.commit()
        if waiting:
            await finish("awaiting_approval")
        else:
            await finish("done", skip=all_blocks)

    try:
        try:
            await run_flow()
        except _Stop:
            pass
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

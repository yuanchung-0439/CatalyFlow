import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

import httpx
from redis.asyncio import Redis
from sqlalchemy import select

from catalyflow.config import get_settings
from catalyflow.db.models import Approval, FlowVersion, Run
from catalyflow.db.session import session_factory
from catalyflow.engine.constants import EMBEDDING_MODEL, JUDGE_MODEL
from catalyflow.engine.plan import GATES, FlowInvalid, PlannedSegment, plan_flow
from catalyflow.engine.run import SegmentResult, humanize_error, run_segment
from catalyflow.flowspec.blocks import START_TYPES
from catalyflow.flowspec.model import Block, BlockType, FlowSpec
from catalyflow.ollama import list_models, with_default_tag
from catalyflow.runner import boundaries, persist, rawstore
from catalyflow.runner.boundaries import Upstream
from catalyflow.runner.events import CallEvent, StepEvent, StepStatus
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
        models = "、".join(dict.fromkeys(model for _, model in needed))
        return needed[0][0], (
            f"無法連線到 Ollama（{url}），請確認 Ollama 正在執行。這個流程需要的模型：{models}"
        )
    for block_id, model in needed:
        if with_default_tag(model) not in installed:
            return block_id, f"模型 {model} 尚未下載，請執行 ollama pull {model}"
    return None


async def execute_run(
    run_id: uuid.UUID, *, runner: Any = run_segment, publish: Publish = redis_publish
) -> None:
    """執行一筆紀錄：依它綁定的版本切出段落樹，逐段執行。"""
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


def expired_message() -> str:
    hours = get_settings().approval_ttl_hours
    return f"等待審核超過 {hours} 小時，原文已依規定刪除，請重新執行。"


async def resume_approved(
    run_id: uuid.UUID,
    gate_id: str,
    *,
    runner: Any = run_segment,
    publish: Publish = redis_publish,
) -> None:
    """arq 任務 resume_run：取出核准後要往下傳的原文並續跑；原文已不在時讓執行失敗。"""
    async with session_factory()() as session:
        run = await session.get(Run, run_id)
        if run is None or run.status in persist.TERMINAL_RUNS:
            logger.info("執行 %s 已結束，不再續跑 %s", run_id, gate_id)
            return
    taken = await rawstore.take_pending(run_id, gate_id)
    if taken is None:
        await abort_run(
            run_id, gate_id, StepStatus.FAILED, "failed", expired_message(), publish=publish
        )
        return
    async with session_factory()() as session:
        edited = await session.scalar(
            select(Approval.edited).where(
                Approval.run_id == run_id,
                Approval.block_id == gate_id,
                Approval.status == "approved",
            )
        )
    if edited:  # 審核者修改的內容沒有經過入口檢查，交給下一段前要再檢查一次
        outcome = await boundaries.check_edited(run_id, gate_id, taken[0])
        if outcome is not None:
            blocked = outcome.action == "block"
            await abort_run(
                run_id,
                gate_id,
                StepStatus.BLOCKED if blocked else StepStatus.FAILED,
                "blocked" if blocked else "failed",
                outcome.reason or "",
                publish=publish,
            )
            return
    await resume_run(run_id, gate_id, taken[0], runner=runner, publish=publish)


async def abort_run(
    run_id: uuid.UUID,
    block_id: str,
    step_status: StepStatus,
    run_status: str,
    message: str,
    *,
    publish: Publish = redis_publish,
) -> None:
    """在流程之外結束一筆執行（審核退回、原文過期）：標記積木、其餘未經過、刪除原文。"""
    async with session_factory()() as session:
        run = await session.get(Run, run_id)
        assert run is not None
        version = await session.get(FlowVersion, run.flow_version_id)
        assert version is not None
        all_blocks = [b["id"] for b in version.spec.get("blocks", [])]
    await _settle(
        run_id,
        run_status,
        message,
        publish,
        step=StepEvent(block_id, step_status, error=message),
        skip=all_blocks,
    )


async def _publish_safely(publish: Publish, run_id: uuid.UUID, message: dict[str, Any]) -> None:
    try:
        await publish(run_id, message)
    except Exception as exc:
        logger.warning("執行 %s 的 Redis 事件發布失敗（%s）", run_id, type(exc).__name__)


async def _settle(
    run_id: uuid.UUID,
    status: str,
    error: str | None,
    publish: Publish,
    *,
    step: StepEvent | None = None,
    skip: list[str] | None = None,
) -> None:
    """寫入執行狀態；結束時把沒走到的積木標為未經過、取消其他審核、刪除 Redis 原文。"""
    messages: list[dict[str, Any]] = []
    async with session_factory()() as session:
        run = await session.get(Run, run_id, with_for_update=True)
        if run is None or run.status in persist.TERMINAL_RUNS:
            # 同一筆執行的另一個分支已經結束它（例如審核退回），不再覆蓋狀態或重複結算
            logger.info("執行 %s 已是 %s，不再寫入 %s", run_id, run and run.status, status)
            return
        if step is not None:
            messages.append(await persist.record_step(session, run_id, step))
        if skip:
            messages += await persist.mark_skipped(session, run_id, skip)
        if status in persist.TERMINAL_RUNS:
            await persist.cancel_pending_approvals(session, run_id)
        end = await persist.mark_run(session, run_id, status, error)
        await session.commit()
    if status in persist.TERMINAL_RUNS:
        try:
            await rawstore.purge(run_id)
        except Exception as exc:
            logger.warning("無法刪除執行 %s 暫存的原文（%s）", run_id, type(exc).__name__)
        from catalyflow.scheduler import on_run_settled
        from catalyflow.testing.compare import on_run_finished

        await on_run_finished(run_id)  # 測試執行結束時排入評分
        await on_run_settled(run_id, status)
    if end is not None:
        messages.append(end)
    for message in messages:
        await _publish_safely(publish, run_id, message)


class _Stop(Exception):
    """執行已經以某個狀態結束（已寫入資料庫），不再處理後面的工作。"""


async def _drive(
    run_id: uuid.UUID, resume: tuple[str, str] | None, runner: Any, publish: Publish
) -> None:
    sessions = session_factory()
    seen: dict[str, str] = {}  # 這次執行各積木的完整輸出，只留在記憶體，供信心評分取得原文

    async def on_event(event: StepEvent | CallEvent) -> None:
        async with sessions() as session:
            if isinstance(event, CallEvent):
                message: dict[str, Any] = await persist.record_call(session, run_id, event)
            else:
                if event.status == StepStatus.DONE and event.output is not None:
                    seen[event.block_id] = event.output
                message = await persist.record_step(session, run_id, event)
            await session.commit()
        await _publish_safely(publish, run_id, message)

    async def finish(status: str, error: str | None = None, skip: list[str] | None = None) -> None:
        await _settle(run_id, status, error, publish, skip=skip)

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
            await persist.mark_run(session, run_id, "running")
            await session.commit()

        blocks = {b.id: b for b in spec.blocks}
        all_blocks = [b.id for b in spec.blocks]
        start = next(b.id for b in spec.blocks if b.type in START_TYPES)
        feeds = {link.target: link.source for link in spec.links if link.target_port == "in"}
        problem = await ollama_problem(spec)
        if problem is not None:
            block_id, message = problem
            await stop(block_id, StepStatus.FAILED, message, [])
        segments = plan_flow(spec)
        child_of = {seg.entry_block: seg.index for seg in segments if seg.entry_block}

        def upstream_of(gate: str, segment: PlannedSegment, text: str) -> Upstream | None:
            """審核積木前面是 Agent 時，回傳評分要用的任務（Agent 指示）與原文（Agent 的輸入）。"""
            agent = feeds.get(gate)
            if agent is None or blocks[agent].type != BlockType.AGENT:
                return None
            source_block = feeds.get(agent)
            if source_block is None:
                return None
            if source_block == segment.entry_block or blocks[source_block].type in START_TYPES:
                source = text
            else:
                source = seen.get(source_block, "")
            return Upstream(str(blocks[agent].settings.get("instructions", "")), source)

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
            segment = segments[index]
            result = SegmentResult()
            if segment.block_ids:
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
                outcome = await boundaries.handle_boundary(
                    run_id, block, handed, upstream=upstream_of(boundary, segment, text)
                )
                if outcome.action == "block":
                    await stop(boundary, StepStatus.BLOCKED, outcome.reason or "", all_blocks)
                if outcome.action == "fail":
                    await stop(boundary, StepStatus.FAILED, outcome.reason or "", all_blocks)
                if outcome.action == "pause":
                    await on_event(StepEvent(boundary, StepStatus.AWAITING))
                    continue
                forwarded = handed if outcome.text is None else outcome.text
                if is_gate:
                    await on_event(
                        StepEvent(boundary, StepStatus.DONE, output=outcome.note or forwarded)
                    )
                work.append((child_of[boundary], forwarded))

        async with sessions() as session:
            await session.get(Run, run_id, with_for_update=True)  # 同一筆執行的多個續跑依序結算
            if resume is not None:
                await persist.mark_resumed(session, run_id, resume[0])
            waiting = await persist.pending_approvals(session, run_id)
            queued = await persist.queued_resumes(session, run_id)
            await session.commit()
        if waiting:
            await finish("awaiting_approval")
        elif not queued:  # 還有已核准、尚未續跑完的分支時，由最後結束的續跑結算
            await finish("done", skip=all_blocks)

    try:
        try:
            await run_flow()
        except _Stop:
            pass
        except FlowInvalid as exc:
            await finish("failed", f"流程設定有問題：{exc}")
        except Exception as exc:
            logger.exception("執行 %s 失敗", run_id)
            await finish("failed", humanize_error(exc, ""))
    except asyncio.CancelledError:
        try:
            await finish("failed", "執行超過時間限制或被中止，請重新執行。")
        except Exception:
            logger.exception("無法儲存執行 %s 中止後的狀態", run_id)
        raise

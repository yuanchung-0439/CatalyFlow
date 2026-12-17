"""執行內容寫入資料庫的唯一入口：寫入前一律遮罩個資（設計文件 9.4）。"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.config import get_settings
from catalyflow.db.models import (
    Approval,
    Comparison,
    ComparisonItem,
    Run,
    RunCall,
    RunOutput,
    RunStep,
    utcnow,
)
from catalyflow.runner.events import FINISHED_STEPS, CallEvent, StepEvent, StepStatus
from catalyflow.safety.pii import mask_optional, mask_pii

PREVIEW_LIMIT = 2000
TERMINAL_RUNS = {"done", "failed", "rejected", "blocked"}


def create_run(
    session: AsyncSession,
    *,
    flow_version_id: uuid.UUID,
    input_kind: str,
    input_ref: str,
    batch_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    trigger: str = "manual",
    now: datetime | None = None,
    attempt: int = 1,
    retry_of: uuid.UUID | None = None,
) -> Run:
    run = Run(
        id=run_id or uuid.uuid4(),
        flow_version_id=flow_version_id,
        batch_id=batch_id,
        trigger=trigger,
        attempt=attempt,
        retry_of=retry_of,
        created_at=now if now is not None else utcnow(),
        input_kind=input_kind,
        input_ref=mask_pii(input_ref) if input_kind == "text" else input_ref,
    )
    session.add(run)
    return run


def preview(text: str | None) -> str | None:
    if text is None or len(text) <= PREVIEW_LIMIT:
        return text
    return f"{text[:PREVIEW_LIMIT]}…（已截短，全文 {len(text)} 字）"


async def record_step(
    session: AsyncSession, run_id: uuid.UUID, event: StepEvent
) -> dict[str, str | int | None]:
    step = await session.scalar(
        select(RunStep).where(RunStep.run_id == run_id, RunStep.block_id == event.block_id)
    )
    if step is None:
        step = RunStep(run_id=run_id, block_id=event.block_id, status=event.status.value)
        session.add(step)
    step.status = event.status.value
    if event.output is not None:
        step.output_preview = preview(mask_pii(event.output))
    if event.error is not None:
        step.error = mask_pii(event.error)
    if event.elapsed_ms is not None:
        step.elapsed_ms = event.elapsed_ms
    await session.flush()
    return {
        "block_id": step.block_id,
        "status": step.status,
        "output_preview": step.output_preview,
        "error": step.error,
        "elapsed_ms": step.elapsed_ms,
    }


async def record_call(
    session: AsyncSession, run_id: uuid.UUID, event: CallEvent
) -> dict[str, Any]:
    call = await session.scalar(select(RunCall).where(
        RunCall.run_id == run_id, RunCall.caller_block == event.caller, RunCall.seq == event.seq
    ))
    if call is None:
        call = RunCall(run_id=run_id, caller_block=event.caller, seq=event.seq)
        session.add(call)
    call.callee_block, call.status = event.callee, event.status
    if event.task is not None:
        call.task_preview = preview(mask_pii(event.task))
    if event.result is not None:
        call.result_preview = preview(mask_pii(event.result))
    if event.error is not None:
        call.error = mask_pii(event.error)
    if event.elapsed_ms is not None:
        call.elapsed_ms = event.elapsed_ms
    await session.flush()
    return {
        "type": "call",
        "caller": call.caller_block,
        "callee": call.callee_block,
        "seq": call.seq,
        "status": call.status,
        "task_preview": call.task_preview,
        "result_preview": call.result_preview,
        "error": call.error,
        "elapsed_ms": call.elapsed_ms,
    }


async def record_run_result(
    session: AsyncSession, run_id: uuid.UUID, outputs: dict[str, str]
) -> None:
    for block_id, content in outputs.items():
        await session.merge(
            RunOutput(run_id=run_id, block_id=block_id, content=mask_pii(content))
        )
    await session.flush()


async def fail_queued_runs(
    session: AsyncSession, run_ids: list[uuid.UUID], error: str, *, now: datetime | None = None
) -> None:
    await session.execute(
        update(Run)
        .where(Run.id.in_(run_ids), Run.status == "queued")
        .values(status="failed", error=mask_pii(error), finished_at=now if now else utcnow())
    )


async def mark_run(
    session: AsyncSession, run_id: uuid.UUID, status: str, error: str | None = None
) -> dict[str, str | None] | None:
    run = await session.get(Run, run_id)
    if run is None:
        return None
    run.status = status
    if status == "running" and run.started_at is None:  # 核准後續跑不改開始時間
        run.started_at = utcnow()
    terminal = status in TERMINAL_RUNS
    if terminal:
        run.finished_at = utcnow()
        run.error = mask_optional(error)
    await session.flush()
    if terminal or status == "awaiting_approval":  # 等待審核時也結束即時串流，核准後重新訂閱
        return {"type": "run_end", "status": run.status, "error": run.error}
    return None


async def mark_skipped(
    session: AsyncSession, run_id: uuid.UUID, block_ids: list[str]
) -> list[dict[str, str | int | None]]:
    """把還沒有結束狀態的積木標為「未經過」，回傳要推送的事件。"""
    steps = await session.scalars(select(RunStep).where(RunStep.run_id == run_id))
    finished = {s.block_id for s in steps if s.status in FINISHED_STEPS}
    return [
        await record_step(session, run_id, StepEvent(block_id, StepStatus.SKIPPED))
        for block_id in block_ids
        if block_id not in finished
    ]


APPROVAL_STATUS_LABELS = {
    "pending": "待審核",
    "approved": "已核准",
    "rejected": "已退回",
    "cancelled": "已取消",
    "expired": "已過期",
}


def create_approval(
    session: AsyncSession,
    run_id: uuid.UUID,
    block_id: str,
    content: str,
    confidence: int | None,
    instructions: str,
) -> Approval:
    """建立待審核項目；content 一律遮罩後才寫入。"""
    now = utcnow()
    approval = Approval(
        run_id=run_id,
        block_id=block_id,
        status="pending",
        content=mask_pii(content),
        confidence=confidence,
        instructions=mask_pii(instructions),
        edited=False,
        created_at=now,
        expires_at=now + timedelta(hours=get_settings().approval_ttl_hours),
    )
    session.add(approval)
    return approval


async def decide_approval(
    session: AsyncSession,
    approval_id: uuid.UUID,
    status: str,
    *,
    note: str | None = None,
    edited: bool = False,
) -> Approval:
    approval = await session.get(Approval, approval_id)
    assert approval is not None
    approval.status = status
    approval.note = mask_optional(note)
    approval.edited = edited
    approval.decided_at = utcnow()
    await session.flush()
    return approval


async def mark_resumed(session: AsyncSession, run_id: uuid.UUID, block_id: str) -> None:
    """核准後的續跑結束（不論停在下一個審核或跑完）。"""
    await session.execute(
        update(Approval)
        .where(Approval.run_id == run_id, Approval.block_id == block_id)
        .values(resumed_at=utcnow())
    )


async def cancel_pending_approvals(session: AsyncSession, run_id: uuid.UUID) -> None:
    """執行已結束時，其他還在等的審核一律取消。"""
    await session.execute(
        update(Approval)
        .where(Approval.run_id == run_id, Approval.status == "pending")
        .values(status="cancelled", decided_at=utcnow())
    )


async def pending_approvals(session: AsyncSession, run_id: uuid.UUID) -> int:
    """這筆執行還在等人處理的審核數。"""
    count = await session.scalar(
        select(func.count())
        .select_from(Approval)
        .where(Approval.run_id == run_id, Approval.status == "pending")
    )
    return int(count or 0)


async def queued_resumes(session: AsyncSession, run_id: uuid.UUID) -> int:
    """已核准、但續跑還沒結束的審核數；有的話執行還不能結算。"""
    count = await session.scalar(
        select(func.count())
        .select_from(Approval)
        .where(
            Approval.run_id == run_id,
            Approval.status == "approved",
            Approval.resumed_at.is_(None),
        )
    )
    return int(count or 0)


def mask_json(value: Any) -> Any:
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, dict):
        return {key: mask_json(field) for key, field in value.items()}
    if isinstance(value, list):
        return [mask_json(field) for field in value]
    return value


def write_comparison(
    session: AsyncSession, comparison: Comparison, *, summary: dict[str, Any] | None = None,
) -> None:
    comparison.scoring = mask_json(comparison.scoring)
    if summary is not None:
        comparison.summary = mask_json(summary)
        comparison.status = "done"
        comparison.finished_at = utcnow()
    session.add(comparison)


def write_comparison_item(
    session: AsyncSession,
    item: ComparisonItem,
    *,
    passed: bool | None = None,
    scored: bool = False,
) -> None:
    item.passed = passed
    item.scored = scored
    session.add(item)

"""執行內容寫入資料庫的唯一入口：寫入前一律遮罩個資（設計文件 9.4）。"""

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.db.models import Comparison, ComparisonItem, Run, RunOutput, RunStep, utcnow
from catalyflow.runner.events import FINISHED_STEPS, StepEvent, StepStatus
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
) -> Run:
    run = Run(
        id=run_id or uuid.uuid4(),
        flow_version_id=flow_version_id,
        batch_id=batch_id,
        trigger=trigger,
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


async def record_run_result(
    session: AsyncSession, run_id: uuid.UUID, outputs: dict[str, str]
) -> None:
    for block_id, content in outputs.items():
        await session.merge(
            RunOutput(run_id=run_id, block_id=block_id, content=mask_pii(content))
        )
    await session.flush()


async def fail_queued_runs(session: AsyncSession, run_ids: list[uuid.UUID], error: str) -> None:
    await session.execute(
        update(Run)
        .where(Run.id.in_(run_ids), Run.status == "queued")
        .values(status="failed", error=mask_pii(error), finished_at=utcnow())
    )


async def mark_run(
    session: AsyncSession, run_id: uuid.UUID, status: str, error: str | None = None
) -> dict[str, str | None] | None:
    run = await session.get(Run, run_id)
    if run is None:
        return None
    run.status = status
    if status == "running":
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


async def pending_approvals(session: AsyncSession, run_id: uuid.UUID) -> int:
    """這筆執行還在等人處理的審核數（人工審核功能加入前固定為 0）。"""
    return 0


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

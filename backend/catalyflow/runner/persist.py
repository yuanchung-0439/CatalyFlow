"""執行內容寫入資料庫的唯一入口（第二階段在此加上個資遮罩）。"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.db.models import Run, RunOutput, RunStep, utcnow
from catalyflow.runner.events import StepEvent

PREVIEW_LIMIT = 2000


def preview(text: str | None) -> str | None:
    if text is None or len(text) <= PREVIEW_LIMIT:
        return text
    return f"{text[:PREVIEW_LIMIT]}…（已截短，全文 {len(text)} 字）"


async def record_step(session: AsyncSession, run_id: uuid.UUID, event: StepEvent) -> None:
    step = await session.scalar(
        select(RunStep).where(RunStep.run_id == run_id, RunStep.block_id == event.block_id)
    )
    if step is None:
        step = RunStep(run_id=run_id, block_id=event.block_id, status=event.status.value)
        session.add(step)
    step.status = event.status.value
    if event.output is not None:
        step.output_preview = preview(event.output)
    if event.error is not None:
        step.error = event.error
    if event.elapsed_ms is not None:
        step.elapsed_ms = event.elapsed_ms
    await session.flush()


async def record_run_result(
    session: AsyncSession, run_id: uuid.UUID, outputs: dict[str, str]
) -> None:
    for block_id, content in outputs.items():
        await session.merge(RunOutput(run_id=run_id, block_id=block_id, content=content))
    await session.flush()


async def mark_run(
    session: AsyncSession, run_id: uuid.UUID, status: str, error: str | None = None
) -> None:
    run = await session.get(Run, run_id)
    if run is None:
        return
    run.status = status
    if status == "running":
        run.started_at = utcnow()
    if status in {"done", "failed"}:
        run.finished_at = utcnow()
        run.error = error
    await session.flush()

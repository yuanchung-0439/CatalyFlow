"""以流程的上線版觸發排程，並將收件匣檔案交給執行工作。"""

from __future__ import annotations

import logging
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from croniter import CroniterBadDateError, croniter
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.audit import record_audit
from catalyflow.config import get_settings
from catalyflow.db.models import AuditEvent, Batch, Flow, FlowVersion, Run, ScheduleState
from catalyflow.db.queries import get_active_flow
from catalyflow.db.session import session_factory
from catalyflow.flowspec.model import Block, BlockType, FlowSpec
from catalyflow.flowspec.schedule import schedule_block, schedule_text
from catalyflow.notify import notify
from catalyflow.queue import JobQueue, get_queue
from catalyflow.runner import persist, rawstore
from catalyflow.safety.pii import mask_pii
from catalyflow.uploads import supported_filename

logger = logging.getLogger(__name__)


class ScheduleUnavailable(Exception):
    pass


def live_schedules() -> Select[Flow, FlowVersion]:
    return (
        select(Flow, FlowVersion)
        .join(FlowVersion, FlowVersion.id == Flow.live_version_id)
        .where(
            Flow.archived.is_(False),
            FlowVersion.spec.contains({"blocks": [{"type": BlockType.SCHEDULE.value}]}),
        )
    )


async def live_schedule(session: AsyncSession, flow: Flow) -> tuple[FlowVersion, Block] | None:
    if flow.live_version_id is None:
        return None
    version = await session.get(FlowVersion, flow.live_version_id)
    if version is None:
        return None
    block = schedule_block(FlowSpec.model_validate(version.spec))
    return (version, block) if block is not None else None


async def lock_state(session: AsyncSession, flow_id: uuid.UUID, now: datetime) -> ScheduleState:
    """呼叫端先鎖住流程，讓首次建立狀態與上線版切換互斥。"""
    state = await session.get(ScheduleState, flow_id, with_for_update=True)
    if state is None:
        state = ScheduleState(flow_id=flow_id, paused=False, updated_at=now)
        session.add(state)
    return state


def upcoming_fires(expression: str, after: datetime, total: int) -> list[datetime]:
    local = after.astimezone(ZoneInfo(get_settings().timezone))
    schedule = croniter(expression, local)
    result = []
    for _ in range(total):
        try:
            result.append(schedule.get_next(datetime))
        except CroniterBadDateError:
            break
    return result


def inbox_folder(flow_id: uuid.UUID) -> Path:
    return get_settings().data_dir.resolve() / "inbox" / str(flow_id)


def pending_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        path
        for path in folder.iterdir()
        if supported_filename(path.name) and not path.is_symlink() and path.is_file()
    )


def unused_path(path: Path) -> Path:
    candidate = path
    number = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = path.with_name(f"{path.stem}-{number}{path.suffix}")
        number += 1
    return candidate


def _return_file(source: Path, processed: Path, upload: Path) -> None:
    try:
        processed.rename(unused_path(source))
    except OSError as exc:
        logger.error("收件匣檔案無法搬回，請檢查 processed 資料夾（%s）", type(exc).__name__)
    shutil.rmtree(upload.parent, ignore_errors=True)


def _stage_inbox(
    flow_id: uuid.UUID, now: datetime, staged: list[tuple[Path, Path, Path]]
) -> list[tuple[uuid.UUID, Path]]:
    folder = inbox_folder(flow_id)
    inputs = []
    for source in pending_files(folder):
        processed = folder / "processed" / f"{now.astimezone(UTC):%Y%m%dT%H%M%S%fZ}-{source.name}"
        try:
            processed.parent.mkdir(exist_ok=True)
            processed = unused_path(processed)
            source.rename(processed)
        except OSError as exc:
            logger.warning(
                "流程 %s 的收件匣檔案無法搬移，下次再試（%s）", flow_id, type(exc).__name__
            )
            continue
        run_id = uuid.uuid4()
        stem, _, extension = source.name.rpartition(".")
        extension = "jpeg" if extension.lower() == "jpg" else extension
        upload = folder.parents[1] / "uploads" / str(run_id) / f"{mask_pii(stem)}.{extension}"
        try:
            upload.parent.mkdir(parents=True)
            shutil.copyfile(processed, upload)
        except OSError as exc:
            logger.warning(
                "流程 %s 的收件匣檔案無法複製，下次再試（%s）", flow_id, type(exc).__name__
            )
            _return_file(source, processed, upload)
            continue
        staged.append((source, processed, upload))
        inputs.append((run_id, upload))
    return inputs


async def _purge_input(run_id: uuid.UUID) -> None:
    try:
        await rawstore.purge(run_id)
    except Exception as exc:
        logger.warning("無法刪除執行 %s 暫存的原文（%s）", run_id, type(exc).__name__)


async def _store_input(run_id: uuid.UUID, text: str) -> None:
    try:
        await rawstore.put_input(run_id, text)
    except Exception as exc:
        raise ScheduleUnavailable("無法暫存排程輸入，請確認 Redis 正在執行後重試。") from exc


async def _enqueue_runs(
    session: AsyncSession,
    queue: JobQueue,
    runs: list[Run],
    now: datetime,
    *,
    defer_seconds: int | None = None,
) -> str | None:
    for index, run in enumerate(runs):
        try:
            await queue.enqueue("execute_run", str(run.id), defer_seconds=defer_seconds)
        except Exception as exc:
            logger.warning("排程執行 %s 無法排入佇列（%s）", run.id, type(exc).__name__)
            error = "無法排入執行佇列，請確認 Redis 正在執行後重試。"
            remaining = runs[index:]
            await persist.fail_queued_runs(session, [item.id for item in remaining], error, now=now)
            await session.commit()
            for item in remaining:
                if item.input_kind == "text":
                    await _purge_input(item.id)
            return error
    return None


async def fire_schedule(
    session: AsyncSession,
    queue: JobQueue,
    version: FlowVersion,
    block: Block,
    now: datetime,
    *,
    state: ScheduleState | None = None,
) -> tuple[uuid.UUID | None, list[uuid.UUID]]:
    batch = None
    text_run = None
    staged: list[tuple[Path, Path, Path]] = []
    try:
        if block.settings["kind"] == "text":
            try:
                text = schedule_text(version.id, block)
            except OSError as exc:
                raise ScheduleUnavailable("無法讀取排程文字，請確認共用資料目錄後重試。") from exc
            text_run = persist.create_run(
                session,
                flow_version_id=version.id,
                input_kind="text",
                input_ref=text,
                trigger="schedule",
                now=now,
            )
            await _store_input(text_run.id, text)
            runs = [text_run]
        else:
            inputs = _stage_inbox(version.flow_id, now, staged)
            if len(inputs) > 1:
                batch = Batch(flow_version_id=version.id, total=len(inputs), created_at=now)
                session.add(batch)
                await session.flush()
            runs = [
                persist.create_run(
                    session,
                    run_id=run_id,
                    flow_version_id=version.id,
                    batch_id=batch.id if batch else None,
                    input_kind="file",
                    input_ref=str(path),
                    trigger="schedule",
                    now=now,
                )
                for run_id, path in inputs
            ]
        if state is not None:
            state.last_fired_at = state.updated_at = now
        await session.commit()
    except BaseException:
        for source, processed, upload in staged:
            _return_file(source, processed, upload)
        if text_run is not None:
            await _purge_input(text_run.id)
        raise
    error = await _enqueue_runs(session, queue, runs, now)
    if error is not None and state is None:
        raise ScheduleUnavailable(error)
    return batch.id if batch else None, [run.id for run in runs]


async def fire_due_schedules(now: datetime) -> list[uuid.UUID]:
    sessions = session_factory()
    async with sessions() as session:
        flow_ids = (await session.scalars(live_schedules().with_only_columns(Flow.id))).all()
    fired = []
    for flow_id in flow_ids:
        try:
            async with sessions() as session:
                flow = await get_active_flow(session, flow_id, for_update=True)
                live = await live_schedule(session, flow) if flow is not None else None
                if live is None:
                    continue
                version, block = live
                state = await lock_state(session, flow_id, now)
                if state.paused:
                    continue
                last = state.last_fired_at
                if last is None:
                    state.last_fired_at = state.updated_at = now
                    await session.commit()
                    continue
                upcoming = upcoming_fires(block.settings["cron"], last, 1)
                if upcoming and upcoming[0].astimezone(UTC) <= now.astimezone(UTC):
                    _, run_ids = await fire_schedule(
                        session, get_queue(), version, block, now, state=state
                    )
                    fired.extend(run_ids)
        except Exception as exc:
            logger.error(
                "流程 %s 的排程無法觸發，請檢查排程設定與服務連線（%s）",
                flow_id,
                type(exc).__name__,
            )
    return fired


async def on_run_settled(run_id: uuid.UUID, status: str) -> None:
    if status != "failed":
        return
    try:
        async with session_factory()() as session:
            run = await session.scalar(
                select(Run)
                .where(Run.id == run_id, Run.trigger == "schedule", Run.status == status)
                .with_for_update()
            )
            if run is None or run.finished_at is None:
                return
            version = await session.get(FlowVersion, run.flow_version_id)
            if version is None:
                return
            block = schedule_block(FlowSpec.model_validate(version.spec))
            if block is None:
                return
            retries = block.settings.get("retries", 3)
            if run.attempt <= retries:
                await _retry_run(session, run, block, run.finished_at)
            else:
                await _report_exhausted(session, run, version.flow_id, retries, run.finished_at)
    except Exception as exc:
        logger.error(
            "執行 %s 無法安排重試，請檢查排程原文與服務連線（%s）", run_id, type(exc).__name__
        )


async def _retry_run(session: AsyncSession, run: Run, block: Block, now: datetime) -> None:
    first_id = run.retry_of or run.id
    attempt = run.attempt + 1
    existing = await session.scalar(
        select(Run.id).where(Run.retry_of == first_id, Run.attempt == attempt)
    )
    if existing is not None:
        return
    text_input = run.input_kind == "text"
    input_ref = schedule_text(run.flow_version_id, block) if text_input else run.input_ref
    retry = persist.create_run(
        session,
        flow_version_id=run.flow_version_id,
        trigger="schedule",
        input_kind=run.input_kind,
        input_ref=input_ref,
        attempt=attempt,
        retry_of=first_id,
        now=now,
    )
    try:
        if text_input:
            await _store_input(retry.id, input_ref)
        await session.commit()
    except BaseException:
        if text_input:
            await _purge_input(retry.id)
        raise
    delay = block.settings.get("retry_base_seconds", 30) * 2 ** (run.attempt - 1)
    await _enqueue_runs(session, get_queue(), [retry], now, defer_seconds=delay)


async def _report_exhausted(
    session: AsyncSession, run: Run, flow_id: uuid.UUID, retries: int, now: datetime
) -> None:
    exists = await session.scalar(
        select(AuditEvent.id)
        .where(
            AuditEvent.kind == "retry_exhausted",
            AuditEvent.run_id == run.id,
        )
        .limit(1)
    )
    if exists is not None:
        return
    flow = await session.get(Flow, flow_id)
    assert flow is not None
    title = f"排程執行失敗：{flow.name} 重試 {retries} 次仍然失敗"
    guidance = "請查看最後一筆執行，修正流程設定或輸入後再執行。"
    body = f"{run.error}\n\n{guidance}" if run.error else guidance
    await notify(session, "retry_exhausted", title, body, f"/runs/{run.id}", now=now)
    await record_audit(
        session,
        "retry_exhausted",
        summary=title,
        actor="scheduler",
        run_id=run.id,
        flow_id=flow_id,
        detail={"retries": retries},
        now=now,
    )
    await session.commit()

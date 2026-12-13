import uuid
from datetime import datetime
from pathlib import Path
from shutil import copyfileobj

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from catalyflow.api.flows import require_flow
from catalyflow.api.runs import (
    SUPPORTED_TEXT,
    Queue,
    RunSummary,
    Session,
    check_upload,
    run_query,
    summary,
)
from catalyflow.audit import record_audit
from catalyflow.db.models import Flow, Run, ScheduleState, utcnow
from catalyflow.flowspec.model import FlowSpec
from catalyflow.flowspec.schedule import schedule_block
from catalyflow.scheduler import (
    ScheduleUnavailable,
    fire_schedule,
    inbox_folder,
    live_schedule,
    live_schedules,
    lock_state,
    pending_files,
    unused_path,
    upcoming_fires,
)

router = APIRouter(tags=["schedules"])
NO_SCHEDULE = "這個流程的上線版沒有排程積木。請在編輯器儲存含有排程積木的版本並設為上線版。"
INBOX_ERROR = "無法存取收件匣，請確認資料目錄的權限與剩餘空間後重試。"


class ScheduleOut(BaseModel):
    flow_id: uuid.UUID
    flow_name: str
    live_version: int
    cron: str
    kind: str
    paused: bool
    next_fires: list[datetime]
    last_fired_at: datetime | None
    inbox_pending: int
    recent_runs: list[RunSummary]


class ScheduleChange(BaseModel):
    paused: bool


class ScheduleRuns(BaseModel):
    batch_id: uuid.UUID | None
    run_ids: list[uuid.UUID]


class InboxOut(BaseModel):
    folder: str
    pending: list[str]
    processed_count: int


@router.get("/schedules")
async def list_schedules(session: Session) -> list[ScheduleOut]:
    now = utcnow()
    schedules = []
    rows = await session.execute(
        live_schedules()
        .add_columns(ScheduleState)
        .outerjoin(
            ScheduleState,
            ScheduleState.flow_id == Flow.id,
        )
        .order_by(Flow.name, Flow.id)
    )
    for flow, version, state in rows:
        block = schedule_block(FlowSpec.model_validate(version.spec))
        if block is None:
            continue
        runs = await session.execute(
            run_query()
            .where(
                Flow.id == flow.id,
                Run.trigger == "schedule",
            )
            .order_by(Run.created_at.desc(), Run.id.desc())
            .limit(5)
        )
        schedules.append(
            ScheduleOut(
                flow_id=flow.id,
                flow_name=flow.name,
                live_version=version.number,
                cron=block.settings["cron"],
                kind=block.settings["kind"],
                paused=state.paused if state else False,
                next_fires=upcoming_fires(block.settings["cron"], now, 3),
                last_fired_at=state.last_fired_at if state else None,
                inbox_pending=len(pending_files(inbox_folder(flow.id))),
                recent_runs=[
                    summary(run, run_flow, run_version) for run, run_flow, run_version in runs
                ],
            )
        )
    return schedules


async def change_pause(session: Session, flow_id: uuid.UUID, paused: bool) -> ScheduleChange:
    flow = await require_flow(session, flow_id, for_update=True)
    if await live_schedule(session, flow) is None:
        raise HTTPException(404, NO_SCHEDULE)
    now = utcnow()
    state = await lock_state(session, flow_id, now)
    state.paused = paused
    state.updated_at = now
    action = "暫停" if paused else "恢復"
    await record_audit(
        session,
        "schedule_changed",
        flow_id=flow.id,
        actor="console",
        summary=f"已{action}流程「{flow.name}」的排程。",
        detail={"paused": paused},
        now=now,
    )
    await session.commit()
    return ScheduleChange(paused=paused)


@router.post("/schedules/{flow_id}/pause")
async def pause(flow_id: uuid.UUID, session: Session) -> ScheduleChange:
    return await change_pause(session, flow_id, True)


@router.post("/schedules/{flow_id}/resume")
async def resume(flow_id: uuid.UUID, session: Session) -> ScheduleChange:
    return await change_pause(session, flow_id, False)


@router.post("/schedules/{flow_id}/run-now", status_code=201)
async def run_now(flow_id: uuid.UUID, session: Session, queue: Queue) -> ScheduleRuns:
    flow = await require_flow(session, flow_id, for_update=True)
    live = await live_schedule(session, flow)
    if live is None:
        raise HTTPException(404, NO_SCHEDULE)
    version, block = live
    try:
        batch_id, run_ids = await fire_schedule(session, queue, version, block, utcnow())
    except ScheduleUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, INBOX_ERROR) from exc
    return ScheduleRuns(batch_id=batch_id, run_ids=run_ids)


def inbox_status(folder: Path) -> InboxOut:
    processed = folder / "processed"
    return InboxOut(
        folder=str(folder),
        pending=[file.name for file in pending_files(folder)],
        processed_count=sum(file.is_file() for file in processed.iterdir())
        if processed.is_dir()
        else 0,
    )


@router.get("/flows/{flow_id}/inbox")
async def get_inbox(flow_id: uuid.UUID, session: Session) -> InboxOut:
    await require_flow(session, flow_id)
    folder = inbox_folder(flow_id)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        return inbox_status(folder)
    except OSError as exc:
        raise HTTPException(503, INBOX_ERROR) from exc


@router.post("/flows/{flow_id}/inbox", status_code=201)
async def upload_inbox(flow_id: uuid.UUID, request: Request, session: Session) -> InboxOut:
    async with request.form() as form:
        uploads = [upload for upload in form.getlist("files") if isinstance(upload, UploadFile)]
        if not uploads:
            raise HTTPException(400, f"請至少上傳一個檔案。支援的格式：{SUPPORTED_TEXT}。")
        files = [(check_upload(upload, upload.size or 0), upload.file) for upload in uploads]
        await require_flow(session, flow_id, for_update=True)
        folder = inbox_folder(flow_id)
        written: list[Path] = []
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for filename, source in files:
                path = unused_path(folder / filename)
                with path.open("xb") as target:
                    written.append(path)
                    copyfileobj(source, target)
            return inbox_status(folder)
        except OSError as exc:
            for path in written:
                path.unlink(missing_ok=True)
            raise HTTPException(503, INBOX_ERROR) from exc

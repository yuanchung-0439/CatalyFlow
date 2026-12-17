from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from catalyflow.api.flows import require_flow, require_version
from catalyflow.config import get_settings
from catalyflow.db.models import Batch, Flow, FlowVersion, Run, RunCall, RunOutput, RunStep
from catalyflow.db.session import get_session, session_factory
from catalyflow.flowspec.blocks import START_TYPES
from catalyflow.flowspec.model import FlowSpec
from catalyflow.queue import JobQueue, get_queue
from catalyflow.runner import persist, rawstore
from catalyflow.runner.pipeline import channel, redis_client
from catalyflow.uploads import SUPPORTED_EXTENSIONS, stored_filename, supported_filename

router = APIRouter(tags=["runs"])
Session = Annotated[AsyncSession, Depends(get_session)]
Queue = Annotated[JobQueue, Depends(get_queue)]
logger = logging.getLogger(__name__)

SUPPORTED_TEXT = "、".join(SUPPORTED_EXTENSIONS)
# 這些狀態下不會再有事件：結束的執行，以及等待審核（核准後重新訂閱）
TERMINAL_STATUSES = persist.TERMINAL_RUNS | {"awaiting_approval"}


class StepOut(BaseModel):
    block_id: str
    status: str
    output_preview: str | None
    error: str | None
    elapsed_ms: int | None


class OutputOut(BaseModel):
    block_id: str
    content: str


class RunSummary(BaseModel):
    id: uuid.UUID
    flow_id: uuid.UUID
    flow_name: str
    version: int
    batch_id: uuid.UUID | None
    trigger: str
    attempt: int
    # 重試的執行指向第一次的執行；第一次（或非排程）為 None
    retry_of: uuid.UUID | None
    status: str
    input_kind: str
    input_name: str
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunCallOut(BaseModel):
    caller: str
    callee: str
    seq: int
    status: str
    task_preview: str | None
    result_preview: str | None
    error: str | None
    elapsed_ms: int | None


class RunDetail(RunSummary):
    spec: dict[str, Any]
    steps: list[StepOut]
    outputs: list[OutputOut]
    calls: list[RunCallOut]


def input_name(run: Run) -> str:
    if run.input_kind == "file":
        return Path(run.input_ref).name
    text = run.input_ref.strip().replace("\n", " ")
    return text if len(text) <= 60 else f"{text[:60]}…"


def summary(run: Run, flow: Flow, version: FlowVersion) -> RunSummary:
    return RunSummary(
        id=run.id,
        flow_id=flow.id,
        flow_name=flow.name,
        version=version.number,
        batch_id=run.batch_id,
        trigger=run.trigger,
        attempt=run.attempt,
        retry_of=run.retry_of,
        status=run.status,
        input_kind=run.input_kind,
        input_name=input_name(run),
        error=run.error,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def start_kind(spec: FlowSpec) -> str:
    start = next(b for b in spec.blocks if b.type in START_TYPES)
    return str(start.settings.get("kind", "text"))


def check_upload(upload: UploadFile, size: int) -> str:
    name = upload.filename or "未命名檔案"
    limit = get_settings().max_upload_mb
    if not supported_filename(name):
        raise HTTPException(400, f"不支援「{name}」這種檔案。支援的格式：{SUPPORTED_TEXT}。")
    if size == 0:
        raise HTTPException(400, f"「{name}」是空檔案（0 位元組）。支援的格式：{SUPPORTED_TEXT}。")
    if size > limit * 1024 * 1024:
        raise HTTPException(
            400, f"「{name}」超過單檔上限 {limit} MB。支援的格式：{SUPPORTED_TEXT}。"
        )
    filename = Path(name).name
    return f"{filename[:-4]}.jpeg" if filename.lower().endswith(".jpg") else filename


@router.post("/flows/{flow_id}/runs", status_code=201)
async def create_runs(
    flow_id: uuid.UUID,
    request: Request,
    session: Session,
    queue: Queue,
    version: int | None = None,
) -> dict[str, Any]:
    """version：要執行的版本（編輯器畫面上的版本）；不指定時用最新版。"""
    await require_flow(session, flow_id)
    found = await require_version(session, flow_id, version)
    return await start_runs(session, queue, found, request)


async def start_runs(
    session: AsyncSession,
    queue: JobQueue,
    found: FlowVersion,
    request: Request,
    *,
    trigger: str = "manual",
) -> dict[str, Any]:
    """以 JSON {text} 或 multipart files 建立執行並排入佇列（手動執行與 Webhook 共用）。"""
    kind = start_kind(FlowSpec.model_validate(found.spec))
    content_type = request.headers.get("content-type", "")

    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
        if kind != "file":
            raise HTTPException(400, "這個流程的輸入是文字，請改為輸入文字內容，而不是上傳檔案。")
        if not uploads:
            raise HTTPException(400, f"請至少上傳一個檔案。支援的格式：{SUPPORTED_TEXT}。")
        contents = []
        for upload in uploads:
            data = await upload.read()
            contents.append((check_upload(upload, len(data)), data))
        batch = None
        if len(contents) > 1:
            batch = Batch(flow_version_id=found.id, total=len(contents))
            session.add(batch)
            await session.flush()
        runs = []
        for filename, data in contents:
            run_id = uuid.uuid4()
            target = (
                get_settings().data_dir.resolve() / "uploads" / str(run_id)
                / stored_filename(filename)
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            run = persist.create_run(
                session,
                run_id=run_id,
                flow_version_id=found.id,
                batch_id=batch.id if batch else None,
                input_kind="file",
                input_ref=str(target),
                trigger=trigger,
            )
            runs.append(run)
        batch_id = str(batch.id) if batch else None
    else:
        try:
            body = await request.json()
        except ValueError:
            body = None
        text = body.get("text") if isinstance(body, dict) else None
        if kind == "file":
            raise HTTPException(
                400, f"這個流程的輸入是檔案，請上傳檔案。支援的格式：{SUPPORTED_TEXT}。"
            )
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(400, "請輸入要處理的文字內容。")
        run = persist.create_run(
            session, flow_version_id=found.id, input_kind="text", input_ref=text, trigger=trigger
        )
        try:
            await rawstore.put_input(run.id, text)
        except Exception as exc:
            logger.exception("無法暫存執行 %s 的輸入", run.id)
            raise HTTPException(503, "無法暫存輸入內容，請確認 Redis 正在執行後重新執行。") from exc
        runs = [run]
        batch_id = None

    await session.commit()
    for index, run in enumerate(runs):
        try:
            await queue.enqueue("execute_run", str(run.id))
        except Exception as exc:
            logger.exception("無法將執行 %s 排入佇列", run.id)
            error = "無法排入執行佇列，請確認 Redis 正在執行後重新執行。"
            remaining = runs[index:]
            await persist.fail_queued_runs(session, [r.id for r in remaining], error)
            await session.commit()
            for item in remaining:  # 不會執行了，暫存的原文立刻刪除，不等到期
                try:
                    await rawstore.purge(item.id)
                except Exception:
                    logger.warning("無法刪除執行 %s 暫存的原文", item.id)
            raise HTTPException(503, error) from exc
    return {"batch_id": batch_id, "run_ids": [str(r.id) for r in runs]}


def run_query() -> Select[Run, Flow, FlowVersion]:
    return (
        select(Run, Flow, FlowVersion)
        .join(FlowVersion, FlowVersion.id == Run.flow_version_id)
        .join(Flow, Flow.id == FlowVersion.flow_id)
    )


@router.get("/runs")
async def list_runs(
    session: Session,
    flow_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = 50,
    trigger: str | None = None,
) -> list[RunSummary]:
    query = run_query().order_by(Run.created_at.desc()).limit(min(max(limit, 1), 500))
    if flow_id is not None:
        query = query.where(Flow.id == flow_id)
    if status:
        query = query.where(Run.status == status)
    if trigger:
        query = query.where(Run.trigger == trigger)
    rows = await session.execute(query)
    return [summary(run, flow, version) for run, flow, version in rows.all()]


async def load_detail(session: AsyncSession, run_id: uuid.UUID) -> RunDetail:
    row = (await session.execute(run_query().where(Run.id == run_id))).first()
    if row is None:
        raise HTTPException(404, "找不到這筆執行紀錄。請回到執行紀錄列表重新選擇。")
    run, flow, version = row
    steps = await session.scalars(select(RunStep).where(RunStep.run_id == run_id))
    outputs = await session.scalars(select(RunOutput).where(RunOutput.run_id == run_id))
    calls = await session.scalars(
        select(RunCall).where(RunCall.run_id == run_id).order_by(RunCall.created_at, RunCall.seq)
    )
    return RunDetail(
        **summary(run, flow, version).model_dump(),
        spec=version.spec,
        steps=[StepOut.model_validate(s, from_attributes=True) for s in steps],
        outputs=[OutputOut.model_validate(o, from_attributes=True) for o in outputs],
        calls=[
            RunCallOut(caller=c.caller_block, callee=c.callee_block, seq=c.seq, status=c.status,
                       task_preview=c.task_preview, result_preview=c.result_preview,
                       error=c.error, elapsed_ms=c.elapsed_ms)
            for c in calls
        ],
    )


@router.get("/runs/{run_id}")
async def get_run(run_id: uuid.UUID, session: Session) -> RunDetail:
    return await load_detail(session, run_id)


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: uuid.UUID, session: Session) -> dict[str, Any]:
    batch = await session.get(Batch, batch_id)
    if batch is None:
        raise HTTPException(404, "找不到這個批次。")
    rows = await session.execute(
        run_query().where(Run.batch_id == batch_id).order_by(Run.created_at)
    )
    runs = [summary(run, flow, version) for run, flow, version in rows.all()]
    counts = await session.execute(
        select(Run.status, func.count()).where(Run.batch_id == batch_id).group_by(Run.status)
    )
    stats = {"total": batch.total, "queued": 0, "running": 0, "done": 0, "failed": 0}
    stats.update({status: count for status, count in counts.all()})
    return {
        "id": str(batch.id),
        "created_at": batch.created_at,
        "stats": stats,
        "runs": [r.model_dump(mode="json") for r in runs],
    }


def sse(message: dict[str, Any]) -> str:
    return f"data: {json.dumps(message, ensure_ascii=False, default=str)}\n\n"


def snapshot(detail: RunDetail) -> str:
    return sse(
        {
            "type": "snapshot",
            "status": detail.status,
            "error": detail.error,
            "steps": [step.model_dump() for step in detail.steps],
            "calls": [call.model_dump() for call in detail.calls],
        }
    )


@router.get("/runs/{run_id}/events")
async def run_events(run_id: uuid.UUID) -> StreamingResponse:
    async with session_factory()() as session:
        await load_detail(session, run_id)

    async def stream() -> AsyncIterator[str]:
        pubsub = redis_client().pubsub()
        await pubsub.subscribe(channel(run_id))
        try:
            async with session_factory()() as session:
                detail = await load_detail(session, run_id)
            yield snapshot(detail)
            while detail.status not in TERMINAL_STATUSES:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15)
                if message is None:
                    async with session_factory()() as session:
                        status = await session.scalar(select(Run.status).where(Run.id == run_id))
                        if status in TERMINAL_STATUSES:
                            detail = await load_detail(session, run_id)
                    if detail.status in TERMINAL_STATUSES:
                        yield snapshot(detail)
                    else:
                        yield ": keep-alive\n\n"
                    continue
                payload = json.loads(message["data"])
                yield sse(payload)
                if payload.get("type") == "run_end":
                    return
            yield sse({"type": "run_end", "status": detail.status, "error": detail.error})
        except asyncio.CancelledError:
            raise
        finally:
            await pubsub.unsubscribe(channel(run_id))
            await pubsub.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

import asyncio
import logging
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from catalyflow.api.runs import SUPPORTED_TEXT, check_upload
from catalyflow.config import get_settings
from catalyflow.db.models import KbDocument, KnowledgeBase
from catalyflow.db.session import get_session
from catalyflow.kb import ingest
from catalyflow.queue import JobQueue, get_queue

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge"])
Session = Annotated[AsyncSession, Depends(get_session)]
Queue = Annotated[JobQueue, Depends(get_queue)]
logger = logging.getLogger(__name__)


class KbCreate(BaseModel):
    name: str


class DocumentOut(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    error: str | None
    chunks: int
    created_at: datetime


class KbOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    documents: list[DocumentOut]


def kb_dir(kb_id: uuid.UUID) -> Path:
    return get_settings().data_dir.resolve() / "knowledge" / str(kb_id)


async def require_kb(session: AsyncSession, kb_id: uuid.UUID) -> KnowledgeBase:
    kb = await session.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(404, "找不到這個知識庫。請回到知識庫頁重新選擇。")
    return kb


@router.post("", status_code=201)
async def create_kb(body: KbCreate, session: Session) -> dict[str, str]:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "請輸入知識庫名稱。")
    kb_id = uuid.uuid4()
    kb = KnowledgeBase(id=kb_id, name=name, collection=f"kb_{kb_id.hex}")
    try:
        await asyncio.to_thread(ingest.vector_store, kb.collection)
    except Exception as exc:
        logger.exception("無法建立知識庫 %s 的向量集合", kb_id)
        raise HTTPException(503, "無法建立知識庫的向量集合，請確認資料庫連線後重試。") from exc
    session.add(kb)
    await session.commit()
    return {"id": str(kb.id), "name": kb.name}


@router.get("")
async def list_kbs(session: Session) -> list[KbOut]:
    kbs = (await session.scalars(select(KnowledgeBase).order_by(KnowledgeBase.created_at))).all()
    docs = (await session.scalars(select(KbDocument).order_by(KbDocument.created_at))).all()
    by_kb: dict[uuid.UUID, list[DocumentOut]] = {kb.id: [] for kb in kbs}
    for doc in docs:
        by_kb.setdefault(doc.kb_id, []).append(
            DocumentOut.model_validate(doc, from_attributes=True)
        )
    return [
        KbOut(id=kb.id, name=kb.name, created_at=kb.created_at, documents=by_kb[kb.id])
        for kb in kbs
    ]


@router.post("/{kb_id}/documents", status_code=201)
async def upload_documents(
    kb_id: uuid.UUID, request: Request, session: Session, queue: Queue
) -> dict[str, Any]:
    await require_kb(session, kb_id)
    form = await request.form()
    uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
    if not uploads:
        raise HTTPException(400, f"請至少上傳一個檔案。支援的格式：{SUPPORTED_TEXT}。")
    contents = []
    for upload in uploads:
        data = await upload.read()
        contents.append((check_upload(upload, len(data)), data))
    jobs = []
    for filename, data in contents:
        doc = KbDocument(id=uuid.uuid4(), kb_id=kb_id, filename=filename, status="queued")
        target = kb_dir(kb_id) / str(doc.id) / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        session.add(doc)
        jobs.append((doc.id, str(target)))
    await session.commit()
    for index, (doc_id, path) in enumerate(jobs):
        try:
            await queue.enqueue("ingest_document", str(kb_id), str(doc_id), path)
        except Exception as exc:
            logger.exception("無法將文件 %s 排入處理佇列", doc_id)
            error = "無法排入處理佇列，請確認 Redis 正在執行後移除並重新上傳。"
            pending_ids = [pending_id for pending_id, _ in jobs[index:]]
            await session.execute(
                update(KbDocument)
                .where(KbDocument.id.in_(pending_ids), KbDocument.status == "queued")
                .values(status="failed", error=error)
            )
            await session.commit()
            raise HTTPException(503, error) from exc
    return {"document_ids": [str(doc_id) for doc_id, _ in jobs]}


@router.delete("/{kb_id}/documents/{doc_id}", status_code=204)
async def delete_document(kb_id: uuid.UUID, doc_id: uuid.UUID, session: Session) -> Response:
    kb = await require_kb(session, kb_id)
    doc = await session.get(KbDocument, doc_id, with_for_update=True)
    if doc is None or doc.kb_id != kb_id:
        raise HTTPException(404, "找不到這份文件。")
    if doc.status in {"queued", "processing"}:
        raise HTTPException(409, "這份文件還在處理中，完成後再移除。")
    await asyncio.to_thread(ingest.delete_vectors, kb.collection, doc.id, doc.chunks)
    await session.delete(doc)
    await session.commit()
    shutil.rmtree(kb_dir(kb_id) / str(doc_id), ignore_errors=True)
    return Response(status_code=204)

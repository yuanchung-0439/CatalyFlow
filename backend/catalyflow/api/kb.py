import asyncio
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from catalyflow.api.runs import SUPPORTED_TEXT, check_upload
from catalyflow.config import get_settings
from catalyflow.db.models import KbDocument, KnowledgeBase
from catalyflow.db.session import get_session
from catalyflow.kb.ingest import delete_vectors
from catalyflow.queue import JobQueue, get_queue

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge"])
Session = Annotated[AsyncSession, Depends(get_session)]
Queue = Annotated[JobQueue, Depends(get_queue)]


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
        check_upload(upload, len(data))
        contents.append((Path(upload.filename or "upload").name, data))
    jobs = []
    for filename, data in contents:
        doc = KbDocument(id=uuid.uuid4(), kb_id=kb_id, filename=filename, status="queued")
        target = kb_dir(kb_id) / str(doc.id) / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        session.add(doc)
        jobs.append((str(doc.id), str(target)))
    await session.commit()
    for doc_id, path in jobs:
        await queue.enqueue("ingest_document", str(kb_id), doc_id, path)
    return {"document_ids": [doc_id for doc_id, _ in jobs]}


@router.delete("/{kb_id}/documents/{doc_id}", status_code=204)
async def delete_document(kb_id: uuid.UUID, doc_id: uuid.UUID, session: Session) -> Response:
    kb = await require_kb(session, kb_id)
    doc = await session.get(KbDocument, doc_id)
    if doc is None or doc.kb_id != kb_id:
        raise HTTPException(404, "找不到這份文件。")
    await asyncio.to_thread(delete_vectors, kb.collection, doc.id, doc.chunks)
    await session.delete(doc)
    await session.commit()
    shutil.rmtree(kb_dir(kb_id) / str(doc_id), ignore_errors=True)
    return Response(status_code=204)

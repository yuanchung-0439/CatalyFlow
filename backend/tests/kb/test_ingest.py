import asyncio
import threading
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

from catalyflow.db.models import KbChunk, KbDocument
from catalyflow.kb import ingest
from catalyflow.kb.ingest import chunk_text, ingest_document
from catalyflow.kb.search import search
from tests.specs import block, link, text_spec

DOCUMENT = (
    "CatalyFlow 機房租賃合約。租金每月新臺幣五萬元，於每月五日前匯款至指定帳戶。"
    "伺服器共有三台，租期一年，期滿可續約。任一方違約時，應賠償對方實際損失。"
)


def test_chunks_overlap_150_characters():
    text = "".join(chr(0x4E00 + i % 500) for i in range(2500))
    chunks = chunk_text(text)
    assert len(chunks) == 3
    assert all(len(c) <= 1000 for c in chunks)
    for left, right in zip(chunks, chunks[1:], strict=False):
        assert left[-150:] == right[:150]
    assert chunks[0][:1] == text[:1] and chunks[-1].endswith(text[-50:])


def test_short_text_is_one_chunk_and_blank_is_none():
    assert chunk_text("短文") == ["短文"]
    assert chunk_text("   ") == []


async def test_create_and_list_knowledge_base(client):
    created = await client.post("/api/knowledge-bases", json={"name": "合約"})
    assert created.status_code == 201
    listed = (await client.get("/api/knowledge-bases")).json()
    assert listed[0]["name"] == "合約" and listed[0]["documents"] == []


async def test_create_knowledge_base_needs_no_vector_setup(client, db):
    created = await client.post("/api/knowledge-bases", json={"name": "合約"})
    assert created.status_code == 201
    async with db() as session:
        assert await session.scalar(select(func.count()).select_from(KbChunk)) == 0


async def upload_document(client, queue, filename="a.txt", data=b"contract"):
    kb = await client.post("/api/knowledge-bases", json={"name": "合約"})
    assert kb.status_code == 201
    kb_id = kb.json()["id"]
    uploaded = await client.post(
        f"/api/knowledge-bases/{kb_id}/documents", files={"files": (filename, data)}
    )
    assert uploaded.status_code == 201
    doc_id = uploaded.json()["document_ids"][0]
    assert queue.jobs[-1][:3] == ("ingest_document", kb_id, doc_id)
    return uuid.UUID(kb_id), uuid.UUID(doc_id), Path(queue.jobs[-1][3])


async def test_jpg_knowledge_upload_is_saved_as_jpeg(client, queue, db):
    data = b"\xff\xd8\xff\xd9"
    _, doc_id, path = await upload_document(client, queue, "掃描.jpg", data)
    async with db() as session:
        doc = await session.get(KbDocument, doc_id)
        assert doc.filename == "掃描.jpeg"
    assert path.name == "掃描.jpeg"
    assert path.read_bytes() == data


@pytest.mark.parametrize("queued_count", [0, 1])
async def test_uploaded_documents_fail_when_enqueue_stops(client, queue, monkeypatch, queued_count):
    kb = await client.post("/api/knowledge-bases", json={"name": "合約"})
    assert kb.status_code == 201
    kb_id = kb.json()["id"]
    enqueue = queue.enqueue
    attempted = []

    async def enqueue_until_failure(name, kb_id, doc_id, path):
        attempted.append(doc_id)
        if len(queue.jobs) == queued_count:
            raise ConnectionError("Redis unavailable")
        await enqueue(name, kb_id, doc_id, path)

    monkeypatch.setattr(queue, "enqueue", enqueue_until_failure)
    names = ["one.txt", "two.txt", "three.txt"] if queued_count else ["one.txt"]
    files = [("files", (name, b"document")) for name in names]
    error = "無法排入處理佇列，請確認 Redis 正在執行後移除並重新上傳。"

    response = await client.post(f"/api/knowledge-bases/{kb_id}/documents", files=files)
    assert response.status_code == 503
    assert response.json() == {"detail": error}
    assert len(attempted) == queued_count + 1
    listed = (await client.get("/api/knowledge-bases")).json()
    by_name = {doc["filename"]: doc for doc in listed[0]["documents"]}
    assert set(by_name) == set(names)
    for name in names[:queued_count]:
        assert by_name[name]["status"] == "queued" and by_name[name]["error"] is None
    for name in names[queued_count:]:
        doc = by_name[name]
        assert doc["status"] == "failed" and doc["error"] == error
        response = await client.delete(f"/api/knowledge-bases/{kb_id}/documents/{doc['id']}")
        assert response.status_code == 204


@pytest.mark.parametrize("status", ["queued", "processing"])
async def test_delete_rejects_document_being_indexed(client, queue, db, status):
    kb_id, doc_id, path = await upload_document(client, queue)
    async with db() as session:
        doc = await session.get(KbDocument, doc_id)
        doc.status = status
        await session.commit()
    response = await client.delete(f"/api/knowledge-bases/{kb_id}/documents/{doc_id}")
    assert response.status_code == 409
    assert response.json()["detail"] == "這份文件還在處理中，完成後再移除。"
    assert path.is_file()
    async with db() as session:
        assert (await session.get(KbDocument, doc_id)).status == status


UNIT = [1.0] + [0.0] * 1023


@pytest.fixture
def fake_embeddings(monkeypatch):
    async def embed(chunks):
        return [UNIT for _ in chunks]

    monkeypatch.setattr(ingest, "embed_chunks", embed)


async def vector_ids(db, doc_id):
    async with db() as session:
        return (await session.scalars(
            select(KbChunk.idx).where(KbChunk.doc_id == doc_id).order_by(KbChunk.idx)
        )).all()


async def test_reingest_replaces_old_vectors_when_document_shrinks(
    client, queue, db, fake_embeddings
):
    kb_id, doc_id, path = await upload_document(client, queue, data=b"a" * 2000)
    assert await ingest_document(kb_id, doc_id, path) == 3
    path.write_text("新版合約")
    assert await ingest_document(kb_id, doc_id, path) == 1
    assert await ingest_document(kb_id, doc_id, path) == 1
    assert await vector_ids(db, doc_id) == [0]


async def test_ingest_writes_nothing_if_document_disappears(client, queue, db, monkeypatch):
    kb_id, doc_id, path = await upload_document(client, queue)

    async def embed_then_remove(chunks):
        async with db() as session:
            await session.delete(await session.get(KbDocument, doc_id))
            await session.commit()
        return [UNIT for _ in chunks]

    monkeypatch.setattr(ingest, "embed_chunks", embed_then_remove)
    assert await ingest_document(kb_id, doc_id, path) == 0
    assert await vector_ids(db, doc_id) == []


async def test_ingest_writes_chunks_with_embeddings(client, queue, db, fake_embeddings):
    kb_id, doc_id, path = await upload_document(client, queue, data=b"a" * 2000)
    assert await ingest_document(kb_id, doc_id, path) == 3
    async with db() as session:
        rows = (await session.scalars(select(KbChunk).order_by(KbChunk.idx))).all()
        doc = await session.get(KbDocument, doc_id)
    assert [r.idx for r in rows] == [0, 1, 2] and doc.chunks == 3 and doc.status == "ready"
    assert all(r.kb_id == kb_id for r in rows) and list(rows[0].embedding) == UNIT


async def test_deleting_a_document_deletes_its_chunks(client, queue, db, fake_embeddings):
    kb_id, doc_id, path = await upload_document(client, queue)
    assert await ingest_document(kb_id, doc_id, path) == 1
    response = await client.delete(f"/api/knowledge-bases/{kb_id}/documents/{doc_id}")
    assert response.status_code == 204
    assert await vector_ids(db, doc_id) == []


async def test_cancelled_ingest_is_marked_failed_and_reraises(client, queue, db, monkeypatch):
    kb_id, doc_id, path = await upload_document(client, queue)
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()

    def blocked_parse(path):
        loop.call_soon_threadsafe(entered.set)
        release.wait(timeout=5)
        return "合約"

    monkeypatch.setattr(ingest, "parse_document", blocked_parse)
    task = asyncio.create_task(ingest_document(kb_id, doc_id, path))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    async with db() as session:
        doc = await session.get(KbDocument, doc_id)
        assert doc.status == "failed"
        assert doc.error == "索引超過時間限制或被中止，請移除這份文件後重新上傳。"


async def test_cancellation_during_embedding_leaves_no_vectors(client, queue, db, monkeypatch):
    kb_id, doc_id, path = await upload_document(client, queue)
    entered = asyncio.Event()

    async def blocked_embed(chunks):
        entered.set()
        await asyncio.sleep(30)
        return [UNIT for _ in chunks]

    monkeypatch.setattr(ingest, "embed_chunks", blocked_embed)
    task = asyncio.create_task(ingest_document(kb_id, doc_id, path))
    await asyncio.wait_for(entered.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with db() as session:
        doc = await session.get(KbDocument, doc_id)
        assert doc.status == "failed"
    assert await vector_ids(db, doc_id) == []


async def test_concurrent_ingest_of_same_document_writes_once(
    client, queue, db, fake_embeddings, monkeypatch
):
    kb_id, doc_id, path = await upload_document(client, queue)
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()
    calls = []

    def parse(path):
        calls.append(path)
        if len(calls) == 1:
            loop.call_soon_threadsafe(entered.set)
            release.wait(timeout=5)
        return "合約"

    monkeypatch.setattr(ingest, "parse_document", parse)
    first = asyncio.create_task(ingest_document(kb_id, doc_id, path))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        second = await asyncio.wait_for(ingest_document(kb_id, doc_id, path), timeout=3)
    finally:
        release.set()
        first_count = await first
    assert (first_count, second) == (1, 0)
    assert calls == [path]
    assert await vector_ids(db, doc_id) == [0]


async def test_upload_rejects_unsupported_file(client, queue):
    kb = (await client.post("/api/knowledge-bases", json={"name": "k"})).json()
    files = {"files": ("a.exe", b"MZ", "application/octet-stream")}
    response = await client.post(f"/api/knowledge-bases/{kb['id']}/documents", files=files)
    assert response.status_code == 400 and "支援的格式" in response.json()["detail"]
    assert queue.jobs == []


async def test_unknown_knowledge_base_is_rejected(client):
    spec = text_spec()
    spec["blocks"].insert(1, block("kb", "knowledge", knowledge_base_id=str(uuid.uuid4())))
    spec["links"] = [link("in", "kb"), link("kb", "ag"), link("ag", "out")]
    response = await client.post("/api/flows", json={"name": "f", "spec": spec})
    assert response.status_code == 422
    assert "unknown_knowledge_base" in [i["code"] for i in response.json()["issues"]]


@pytest.mark.ollama
async def test_ingest_txt_then_search(client, queue, db):
    kb = (await client.post("/api/knowledge-bases", json={"name": "合約"})).json()
    files = {"files": ("contract.txt", DOCUMENT.encode(), "text/plain")}
    uploaded = await client.post(f"/api/knowledge-bases/{kb['id']}/documents", files=files)
    assert uploaded.status_code == 201, uploaded.text
    doc_id = uploaded.json()["document_ids"][0]
    name, kb_arg, doc_arg, path = queue.jobs[0]
    assert name == "ingest_document" and doc_arg == doc_id

    chunks = await ingest_document(uuid.UUID(kb_arg), uuid.UUID(doc_arg), path)
    assert chunks > 0
    async with db() as session:
        doc = (await session.scalars(select(KbDocument))).one()
        assert doc.status == "ready" and doc.chunks == chunks
    assert "五萬元" in (await search(kb["id"], "租金多少錢？", 1))[0]

    deleted = await client.delete(f"/api/knowledge-bases/{kb['id']}/documents/{doc_id}")
    assert deleted.status_code == 204
    assert await search(kb["id"], "租金多少錢？", 1) == []

import uuid

import pytest
from sqlalchemy import select

from catalyflow.compiler.compile import compile_flow
from catalyflow.db.models import KbDocument
from catalyflow.db.queries import compile_context
from catalyflow.flowspec.model import FlowSpec
from catalyflow.kb.ingest import chunk_text, ingest_document
from catalyflow.runner.segment_runner import run_segment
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
async def test_ingest_txt_then_retrieve_in_flow(client, queue, db):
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
        ctx = await compile_context(session)

    spec = FlowSpec.model_validate({
        "blocks": [block("in", "input", kind="text"),
                   block("kb", "knowledge", knowledge_base_id=kb["id"], top_k=1),
                   block("out", "output")],
        "links": [link("in", "kb"), link("kb", "out")],
    })
    segment = compile_flow(spec, ctx).segments[0]

    async def ignore(event):
        return None

    result = await run_segment(segment, "租金多少錢？", ignore)
    assert result.failed_block is None, result.error
    assert "五萬元" in result.outputs["out"]

    deleted = await client.delete(f"/api/knowledge-bases/{kb['id']}/documents/{doc_id}")
    assert deleted.status_code == 204
    result = await run_segment(segment, "租金多少錢？", ignore)
    assert "五萬元" not in (result.outputs.get("out") or "")

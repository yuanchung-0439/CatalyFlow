import json
import uuid
from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import func, select

from catalyflow.config import get_settings
from catalyflow.db.models import Flow, FlowVersion, KbDocument, KnowledgeBase, Run
from catalyflow.db.models import TestCase as SavedTestCase
from catalyflow.db.models import TestSet as SavedTestSet
from catalyflow.flowspec.model import FlowSpec
from catalyflow.flowspec.validate import validate_flow
from catalyflow.runner.pipeline import execute_run
from catalyflow.templates import import_templates, load_templates, with_knowledge_base
from catalyflow.testing.testsets import test_set_directory as dataset_directory
from tests.pdf import text_pdf

TEMPLATES = get_settings().templates_dir


def test_all_templates_exist_and_validate():
    templates = {t.key: t for t in load_templates(TEMPLATES)}
    assert set(templates) == {"document-processing", "research-assistant", "inbox-digest"}
    doc = FlowSpec.model_validate(templates["document-processing"].spec)
    assert validate_flow(doc, set()) == []
    inbox = FlowSpec.model_validate(templates["inbox-digest"].spec)
    assert validate_flow(inbox, set()) == []
    kb_id = str(uuid.uuid4())
    research = FlowSpec.model_validate(
        with_knowledge_base(templates["research-assistant"].spec, kb_id)
    )
    assert validate_flow(research, {kb_id}) == []


def test_document_template_reviews_both_summaries():
    spec = next(t for t in load_templates(TEMPLATES) if t.key == "document-processing").spec
    blocks = {b["id"]: b for b in spec["blocks"]}
    feeds = {link["target"]: link["source"] for link in spec["links"]}
    for output, agent in (("contract_summary", "contract_points"), ("summary", "general_summary")):
        gate = blocks[feeds[output]]
        assert gate["type"] == "approval" and feeds[gate["id"]] == agent
        assert gate["settings"]["mode"] == "low_confidence"
        assert gate["settings"]["threshold"] == 70
        assert gate["settings"]["instructions"] == "請確認摘要沒有遺漏金額與期限"


def test_inbox_template_runs_every_morning_from_files():
    spec = next(t for t in load_templates(TEMPLATES) if t.key == "inbox-digest").spec
    start = next(b for b in spec["blocks"] if b["type"] == "schedule")
    assert start["settings"]["cron"] == "0 9 * * *" and start["settings"]["kind"] == "file"
    assert [b["type"] for b in spec["blocks"]] == ["schedule", "doc_parse", "agent", "output"]


def test_demo_test_set_has_forty_documents():
    template = next(t for t in load_templates(TEMPLATES) if t.key == "document-processing")
    assert template.test_set is not None and template.test_set.name == "文件分類 40 份"
    folder = TEMPLATES / template.test_set.directory
    cases = json.loads((folder / "cases.json").read_text(encoding="utf-8"))
    assert len(cases) == 40
    assert Counter(c["expected"] for c in cases) == {"公文": 10, "合約": 10, "報告": 10, "其他": 10}
    assert all((folder / c["input"]).is_file() for c in cases)


def test_template_documents_exist():
    for template in load_templates(TEMPLATES):
        for relative in template.documents:
            assert (TEMPLATES / relative).is_file(), relative


async def test_import_twice_creates_each_flow_once(db, queue):
    first = await import_templates(TEMPLATES, queue)
    second = await import_templates(TEMPLATES, queue)
    assert len(first) == 3 and second == []
    async with db() as session:
        assert await session.scalar(select(func.count()).select_from(Flow)) == 3
        assert await session.scalar(select(func.count()).select_from(KnowledgeBase)) == 1
        assert await session.scalar(select(func.count()).select_from(KbDocument)) == 1
        test_set = (await session.scalars(select(SavedTestSet))).one()
        cases = (await session.scalars(select(SavedTestCase))).all()
        doc_flow = await session.scalar(
            select(Flow).where(Flow.template_key == "document-processing"))
        kb = (await session.scalars(select(KnowledgeBase))).one()
        specs = (await session.scalars(select(FlowVersion.spec))).all()
    assert test_set.name == "文件分類 40 份" and test_set.flow_id == doc_flow.id
    assert test_set.input_kind == "file" and len(cases) == 40
    assert all((dataset_directory(test_set.id) / c.attachment_name).is_file() for c in cases)
    knowledge = [b for s in specs for b in s["blocks"] if b["type"] == "knowledge"]
    assert [b["settings"]["knowledge_base_id"] for b in knowledge] == [str(kb.id)]
    assert [job[0] for job in queue.jobs] == ["ingest_document"]


@pytest.mark.parametrize("legacy", [False, True], ids=["imported", "legacy"])
async def test_renamed_template_is_not_imported_again(client, db, queue, legacy):
    template = next(t for t in load_templates(TEMPLATES) if t.key == "document-processing")
    if legacy:
        created = await client.post(
            "/api/flows", json={"name": template.name, "spec": template.spec}
        )
        assert created.status_code == 201, created.text
        flow_id = uuid.UUID(created.json()["id"])
        assert len(await import_templates(TEMPLATES, queue)) == 2
    else:
        assert len(await import_templates(TEMPLATES, queue)) == 3
        async with db() as session:
            ids = await session.scalars(select(Flow.id).where(Flow.name == template.name))
            flow_id = ids.one()

    renamed = await client.patch(f"/api/flows/{flow_id}", json={"name": "我的文件流程"})
    assert renamed.status_code == 200, renamed.text
    assert await import_templates(TEMPLATES, queue) == []
    async with db() as session:
        flow = await session.get(Flow, flow_id)
        assert (flow.name, flow.template_key) == ("我的文件流程", template.key)
        assert await session.scalar(select(func.count()).select_from(Flow)) == 3


async def test_templates_listed_by_api(client):
    response = await client.get("/api/templates")
    assert response.status_code == 200
    keys = {t["key"] for t in response.json()}
    assert keys == {"document-processing", "research-assistant", "inbox-digest"}
    assert all(t["name"] and t["description"] and t["spec"]["blocks"] for t in response.json())


async def test_listed_template_uses_existing_knowledge_base(client, db, queue):
    await import_templates(TEMPLATES, queue)
    async with db() as session:
        kb = (await session.scalars(select(KnowledgeBase))).one()
    listed = {t["key"]: t for t in (await client.get("/api/templates")).json()}
    blocks = listed["research-assistant"]["spec"]["blocks"]
    lookup = next(b for b in blocks if b["type"] == "knowledge")
    assert lookup["settings"]["knowledge_base_id"] == str(kb.id)
    created = await client.post(
        "/api/flows", json={"name": "研究助理 2", "spec": listed["research-assistant"]["spec"]}
    )
    assert created.status_code == 201, created.text


CONTRACT = [
    "SERVICE AGREEMENT",
    "This agreement is made between Party A, Bright Harbor Ltd., and Party B, Lin Consulting.",
    "Party B shall provide IT maintenance services to Party A for 12 months.",
    "Party A shall pay a monthly fee of TWD 50,000 within 10 days of each invoice.",
    "Either party may terminate this agreement with 30 days written notice.",
    "Signed by both parties on 1 March 2026.",
]
REPORT = [
    "QUARTERLY SALES REPORT, Q3 2026",
    "Revenue grew 12 percent compared with the previous quarter.",
    "The northern region contributed most of the growth.",
    "Online orders now account for 40 percent of all sales.",
    "The team recommends more stock for the holiday season.",
]


@pytest.mark.ollama
async def test_document_template_takes_both_branches(client, db, queue):
    template = next(t for t in load_templates(TEMPLATES) if t.key == "document-processing")
    created = await client.post("/api/flows", json={"name": template.name, "spec": template.spec})
    flow_id = created.json()["id"]
    files = [
        ("files", ("contract.pdf", text_pdf(CONTRACT), "application/pdf")),
        ("files", ("report.pdf", text_pdf(REPORT), "application/pdf")),
    ]
    started = await client.post(f"/api/flows/{flow_id}/runs", files=files)
    assert started.status_code == 201, started.text
    for job in queue.jobs:
        if job[0] == "execute_run":
            await execute_run(uuid.UUID(job[1]), publish=_ignore)
    async with db() as session:
        runs = {Path(r.input_ref).name: r for r in (await session.scalars(select(Run))).all()}
    details = {}
    for name, run in runs.items():
        detail = (await client.get(f"/api/runs/{run.id}")).json()
        assert detail["status"] == "done", (name, detail["error"])
        details[name] = {o["block_id"] for o in detail["outputs"]}
    assert "contract_summary" in details["contract.pdf"]
    assert "summary" in details["report.pdf"]
    assert "category" in details["contract.pdf"] and "category" in details["report.pdf"]


async def _ignore(run_id, message):
    return None


def test_guide_describes_every_block_that_exists():
    from catalyflow.flowspec.blocks import BLOCKS

    guide = (TEMPLATES / "knowledge" / "catalyflow-guide.md").read_text(encoding="utf-8")
    missing = [block.label for block in BLOCKS.values() if f"- {block.label}：" not in guide]
    assert missing == []
    assert "第二階段開放" not in guide


def test_research_template_has_a_supervisor_with_two_subagents():
    from catalyflow.engine.constants import RESEARCH_SUPERVISOR_MODEL

    template = next(t for t in load_templates(TEMPLATES) if t.key == "research-assistant")
    spec = with_knowledge_base(template.spec, "kb")
    blocks = {b["id"]: b for b in spec["blocks"]}
    assert {bid: b["type"] for bid, b in blocks.items()} == {
        "question": "input", "lead": "agent", "researcher": "agent", "writer": "agent",
        "docs": "knowledge", "web": "tool", "review": "approval", "reply": "output"}
    links = {(k["source"], k["source_port"], k["target"], k["target_port"]) for k in spec["links"]}
    assert links == {
        ("question", "out", "lead", "in"), ("researcher", "as_tool", "lead", "tools"),
        ("writer", "as_tool", "lead", "tools"), ("docs", "as_tool", "researcher", "tools"),
        ("web", "out", "researcher", "tools"), ("lead", "out", "review", "in"),
        ("review", "out", "reply", "in")}
    assert validate_flow(FlowSpec.model_validate(spec), {"kb"}) == []
    assert blocks["lead"]["settings"]["model"] == RESEARCH_SUPERVISOR_MODEL
    assert blocks["web"]["settings"]["tool_kind"] == "url_reader"
    assert blocks["review"]["settings"]["threshold"] == 70
    description = "研究主管把問題交給查資料 Agent 與寫稿 Agent，整理後送審核再回答。"
    assert template.description == description


def test_guide_explains_collaboration_without_old_engine():
    guide = (TEMPLATES / "knowledge" / "catalyflow-guide.md").read_text(encoding="utf-8")
    assert "下屬" in guide and "當作工具" in guide and ("lang" + "flow") not in guide.lower()
    assert "切段" not in guide and ("l" + "fx") not in guide

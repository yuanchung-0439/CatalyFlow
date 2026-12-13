"""內建範本：從 templates/ 讀取 CatalyFlow 流程，API 啟動時匯入尚未存在的範本。"""

import asyncio
import json
import logging
import uuid
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.config import get_settings
from catalyflow.db.models import Flow, KbDocument, KnowledgeBase
from catalyflow.db.queries import new_flow_version
from catalyflow.db.session import session_factory
from catalyflow.flowspec.model import BlockType, FlowSpec
from catalyflow.kb import ingest
from catalyflow.promotion import set_live
from catalyflow.queue import JobQueue, get_queue
from catalyflow.testing import testsets

logger = logging.getLogger(__name__)


@dataclass
class TemplateTestSet:
    name: str
    directory: str  # 相對於 templates/，內含 cases.json 與案例檔案


@dataclass
class Template:
    key: str
    name: str
    description: str
    spec: dict[str, Any]
    directory: Path
    knowledge_base: str | None = None
    documents: list[str] = field(default_factory=list)
    test_set: TemplateTestSet | None = None


def load_templates(directory: Path) -> list[Template]:
    templates = []
    for path in sorted(directory.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        kb = raw.get("knowledge_base") or {}
        test_set = raw.get("test_set")
        templates.append(
            Template(
                key=raw["key"],
                name=raw["name"],
                description=raw["description"],
                spec=raw["spec"],
                directory=directory,
                knowledge_base=kb.get("name"),
                documents=list(kb.get("documents", [])),
                test_set=TemplateTestSet(**test_set) if test_set else None,
            )
        )
    return templates


def with_knowledge_base(spec: dict[str, Any], kb_id: str) -> dict[str, Any]:
    """把範本中知識庫積木的 knowledge_base_id 換成實際的知識庫。"""
    copy = json.loads(json.dumps(spec))
    for block in copy["blocks"]:
        if block["type"] == BlockType.KNOWLEDGE.value:
            block["settings"]["knowledge_base_id"] = kb_id
    return copy


async def find_knowledge_base(session: AsyncSession, name: str) -> KnowledgeBase | None:
    return await session.scalar(select(KnowledgeBase).where(KnowledgeBase.name == name).limit(1))


async def resolved_spec(session: AsyncSession, template: Template) -> dict[str, Any]:
    if not template.knowledge_base:
        return template.spec
    kb = await find_knowledge_base(session, template.knowledge_base)
    return with_knowledge_base(template.spec, str(kb.id)) if kb else template.spec


async def ensure_knowledge_base(
    session: AsyncSession, template: Template, queue: JobQueue
) -> KnowledgeBase:
    """建立範本需要的知識庫，並把範本附的文件排入索引（已存在的文件不重複加入）。"""
    from catalyflow.api.kb import kb_dir

    assert template.knowledge_base is not None
    kb = await find_knowledge_base(session, template.knowledge_base)
    if kb is None:
        kb_id = uuid.uuid4()
        kb = KnowledgeBase(id=kb_id, name=template.knowledge_base, collection=f"kb_{kb_id.hex}")
        await asyncio.to_thread(ingest.vector_store, kb.collection)
        session.add(kb)
        await session.commit()
    existing = set(
        await session.scalars(select(KbDocument.filename).where(KbDocument.kb_id == kb.id))
    )
    jobs = []
    for relative in template.documents:
        source = template.directory / relative
        if source.name in existing or not source.exists():
            continue
        doc = KbDocument(id=uuid.uuid4(), kb_id=kb.id, filename=source.name, status="queued")
        target = kb_dir(kb.id) / str(doc.id) / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        session.add(doc)
        jobs.append((str(doc.id), str(target)))
    await session.commit()
    for doc_id, path in jobs:
        await queue.enqueue("ingest_document", str(kb.id), doc_id, path)
    return kb


async def add_test_set(session: AsyncSession, template: Template, flow_id: uuid.UUID) -> None:
    """範本附帶的示範測試集：案例檔案複製到資料夾，跟流程在同一個交易中建立。"""
    assert template.test_set is not None
    folder = template.directory / template.test_set.directory
    raw = (folder / "cases.json").read_bytes()
    cases = testsets.parse_cases("cases.json", raw)
    test_set = testsets.create_test_set(session, flow_id, template.test_set.name, "file")
    await session.flush()  # 先寫入測試集，案例才能引用它
    names = testsets.store_cases(session, test_set, cases)
    with ExitStack() as stack:
        files = {
            name: stack.enter_context((folder / source).open("rb"))
            for source, name in names.items()
        }
        await asyncio.to_thread(testsets.save_originals, test_set.id, cases, files)


async def import_templates(
    directory: Path | None = None, queue: JobQueue | None = None
) -> list[uuid.UUID]:
    """依範本識別鍵匯入流程，為同名舊流程補上識別鍵，回傳新建立的流程 id。"""
    directory = directory or get_settings().templates_dir
    queue = queue or get_queue()
    created: list[uuid.UUID] = []
    async with session_factory()() as session:
        for template in load_templates(directory):
            exists = await session.scalar(
                select(Flow.id).where(Flow.template_key == template.key)
            )
            if exists is not None:
                continue
            legacy = await session.scalar(
                select(Flow)
                .where(Flow.name == template.name, Flow.template_key.is_(None))
                .order_by(Flow.created_at, Flow.id)
                .limit(1)
                .with_for_update()
            )
            if legacy is not None:
                legacy.template_key = template.key
                await session.commit()
                continue
            spec = template.spec
            if template.knowledge_base:
                kb = await ensure_knowledge_base(session, template, queue)
                spec = with_knowledge_base(spec, str(kb.id))
            checked = FlowSpec.model_validate(spec)
            flow_id = await session.scalar(
                insert(Flow)
                .values(name=template.name, template_key=template.key)
                .on_conflict_do_nothing(index_elements=[Flow.template_key])
                .returning(Flow.id)
            )
            if flow_id is None:
                continue
            first = new_flow_version(flow_id, 1, checked)
            session.add(first)
            await session.flush()
            flow = await session.get(Flow, flow_id)
            assert flow is not None
            await set_live(session, flow, first)
            if template.test_set is not None:
                await add_test_set(session, template, flow_id)
            await session.commit()
            created.append(flow_id)
            logger.info("已匯入範本：%s", template.name)
    return created

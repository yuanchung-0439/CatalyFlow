import math
import uuid

from catalyflow.db.models import KbChunk, KbDocument, KnowledgeBase
from catalyflow.kb.search import search

DIM = 1024


def vector(*values):
    return list(values) + [0.0] * (DIM - len(values))


async def add_kb(db, chunks):
    kb_id, doc_id = uuid.uuid4(), uuid.uuid4()
    async with db() as session:
        session.add(KnowledgeBase(id=kb_id, name="k", collection=f"kb_{kb_id.hex}"))
        await session.flush()
        session.add(KbDocument(id=doc_id, kb_id=kb_id, filename="a.txt", status="ready"))
        await session.flush()
        session.add_all(
            KbChunk(kb_id=kb_id, doc_id=doc_id, idx=i, content=content, embedding=embedding)
            for i, (content, embedding) in enumerate(chunks)
        )
        await session.commit()
    return kb_id


async def fake(texts):
    return [vector(1.0) for _ in texts]


async def test_search_orders_by_cosine_distance(db):
    half = 1 / math.sqrt(2)
    kb_id = await add_kb(db, [
        ("段落一", vector(1.0)), ("段落二", vector(0.0, 1.0)), ("段落三", vector(half, half)),
    ])
    assert await search(str(kb_id), "q", 2, embed=fake) == ["段落一", "段落三"]


async def test_search_only_returns_chunks_of_that_knowledge_base(db):
    mine = await add_kb(db, [("我的段落", vector(0.0, 1.0))])
    await add_kb(db, [("別人的段落", vector(1.0))])
    assert await search(str(mine), "q", 3, embed=fake) == ["我的段落"]

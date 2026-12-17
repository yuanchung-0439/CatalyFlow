"""知識庫向量檢索：以 cosine distance 找最接近問題的段落。"""

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import select

from catalyflow.db.models import KbChunk
from catalyflow.db.session import session_factory
from catalyflow.engine import ollama_api

EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]


async def search(
    kb_id: str, query: str, top_k: int, *, embed: EmbedFn = ollama_api.embed
) -> list[str]:
    [vector] = await embed([query])
    statement = (
        select(KbChunk.content)
        .where(KbChunk.kb_id == uuid.UUID(kb_id))
        .order_by(KbChunk.embedding.cosine_distance(vector))
        .limit(top_k)
    )
    async with session_factory()() as session:
        return list((await session.scalars(statement)).all())

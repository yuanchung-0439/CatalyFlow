import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.compiler.expand import CompileContext
from catalyflow.config import get_settings
from catalyflow.db.models import Flow, FlowVersion, KnowledgeBase


async def knowledge_base_collections(session: AsyncSession) -> dict[str, str]:
    rows = await session.execute(select(KnowledgeBase.id, KnowledgeBase.collection))
    return {str(kb_id): collection for kb_id, collection in rows.all()}


async def compile_context(session: AsyncSession, *, for_export: bool = False) -> CompileContext:
    settings = get_settings()
    return CompileContext(
        ollama_url=settings.ollama_url,
        knowledge_bases=await knowledge_base_collections(session),
        database_url_for_vectors="" if for_export else settings.sync_database_url,
    )


async def latest_version_number(session: AsyncSession, flow_id: uuid.UUID) -> int:
    number = await session.scalar(
        select(func.max(FlowVersion.number)).where(FlowVersion.flow_id == flow_id)
    )
    return number or 0


async def get_active_flow(
    session: AsyncSession, flow_id: uuid.UUID, *, for_update: bool = False
) -> Flow | None:
    flow = await session.get(Flow, flow_id, with_for_update=for_update or None)
    return None if flow is None or flow.archived else flow


async def get_version(
    session: AsyncSession, flow_id: uuid.UUID, number: int | None = None
) -> FlowVersion | None:
    query = select(FlowVersion).where(FlowVersion.flow_id == flow_id)
    if number is None:
        query = query.order_by(FlowVersion.number.desc()).limit(1)
    else:
        query = query.where(FlowVersion.number == number)
    return await session.scalar(query)

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.audit import AUDIT_KINDS, AuditEvent
from catalyflow.db.session import get_session

router = APIRouter()


class AuditOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    kind: str
    run_id: uuid.UUID | None
    flow_id: uuid.UUID | None
    actor: str
    summary: str
    detail: dict[str, Any]


@router.get("/audit", response_model=list[AuditOut])
async def list_audit(
    session: Annotated[AsyncSession, Depends(get_session)],
    kind: str | None = None,
    run_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditEvent]:
    query = select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(limit)
    if kind is not None:
        if kind not in AUDIT_KINDS:
            raise HTTPException(400, f"類型必須是 {'、'.join(AUDIT_KINDS)} 其中之一。")
        query = query.where(AuditEvent.kind == kind)
    if run_id is not None:
        query = query.where(AuditEvent.run_id == run_id)
    return list((await session.scalars(query)).all())

"""Webhook：外部系統以 token 觸發流程，一律執行上線版。"""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from catalyflow.api.flows import token_hash
from catalyflow.api.runs import Queue, Session, start_runs
from catalyflow.db.models import Flow, FlowVersion

router = APIRouter()
NOT_FOUND = "找不到這個 Webhook，它可能已被更換或停用。請到流程設定重新產生網址。"


@router.post("/hooks/{token}", status_code=201)
async def trigger(token: str, request: Request, session: Session, queue: Queue) -> dict[str, Any]:
    flow = await session.scalar(
        select(Flow).where(Flow.webhook_token == token_hash(token), Flow.archived.is_(False))
    )
    if flow is None or flow.live_version_id is None:
        raise HTTPException(404, NOT_FOUND)
    live = await session.get(FlowVersion, flow.live_version_id)
    assert live is not None
    return await start_runs(session, queue, live, request, trigger="webhook")

import logging
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.audit import record_audit
from catalyflow.db.models import Approval, Flow, FlowVersion, Run
from catalyflow.db.session import get_session
from catalyflow.flowspec.model import FlowSpec
from catalyflow.flowspec.validate import block_label
from catalyflow.queue import JobQueue, get_queue
from catalyflow.runner import persist, rawstore
from catalyflow.runner.events import StepStatus
from catalyflow.runner.persist import APPROVAL_STATUS_LABELS
from catalyflow.runner.pipeline import abort_run, expired_message
from catalyflow.safety.pii import restore_pii

logger = logging.getLogger(__name__)
router = APIRouter()
Session = Annotated[AsyncSession, Depends(get_session)]
Queue = Annotated[JobQueue, Depends(get_queue)]


class ApprovalOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    flow_id: uuid.UUID
    flow_name: str
    version: int
    block_id: str
    block_label: str
    status: str
    content: str
    confidence: int | None
    instructions: str
    edited: bool
    note: str | None
    created_at: datetime
    decided_at: datetime | None
    expires_at: datetime


class ApproveIn(BaseModel):
    content: str | None = Field(default=None, max_length=200_000)
    note: str | None = Field(default=None, max_length=2000)


class RejectIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


def approval_query() -> Any:
    return (
        select(Approval, Flow, FlowVersion)
        .join(Run, Run.id == Approval.run_id)
        .join(FlowVersion, FlowVersion.id == Run.flow_version_id)
        .join(Flow, Flow.id == FlowVersion.flow_id)
    )


def to_out(approval: Approval, flow: Flow, version: FlowVersion) -> ApprovalOut:
    spec = FlowSpec.model_validate(version.spec)
    block = next((b for b in spec.blocks if b.id == approval.block_id), None)
    return ApprovalOut(
        id=approval.id,
        run_id=approval.run_id,
        flow_id=flow.id,
        flow_name=flow.name,
        version=version.number,
        block_id=approval.block_id,
        block_label=block_label(block) if block is not None else approval.block_id,
        status=approval.status,
        content=approval.content,
        confidence=approval.confidence,
        instructions=approval.instructions,
        edited=approval.edited,
        note=approval.note,
        created_at=approval.created_at,
        decided_at=approval.decided_at,
        expires_at=approval.expires_at,
    )


@router.get("/approvals", response_model=list[ApprovalOut])
async def list_approvals(session: Session, status: str | None = None) -> list[ApprovalOut]:
    query = approval_query().order_by(Approval.created_at.desc()).limit(500)
    if status is not None:
        if status not in APPROVAL_STATUS_LABELS:
            raise HTTPException(400, f"狀態必須是 {'、'.join(APPROVAL_STATUS_LABELS)} 其中之一。")
        query = query.where(Approval.status == status)
    return [to_out(*row) for row in (await session.execute(query)).all()]


@router.get("/approvals/{approval_id}", response_model=ApprovalOut)
async def get_approval(approval_id: uuid.UUID, session: Session) -> ApprovalOut:
    row = (await session.execute(approval_query().where(Approval.id == approval_id))).first()
    if row is None:
        raise HTTPException(404, "找不到這筆審核。")
    return to_out(*row)


async def lock_pending(session: AsyncSession, approval_id: uuid.UUID) -> Approval:
    """鎖住審核，確保同時按下的兩次決定只有一次生效。"""
    approval = await session.get(Approval, approval_id, with_for_update=True)
    if approval is None:
        raise HTTPException(404, "找不到這筆審核。")
    if approval.status != "pending":
        label = APPROVAL_STATUS_LABELS.get(approval.status, approval.status)
        raise HTTPException(409, f"這筆審核已經處理過了（{label}）。")
    return approval


async def audit_decision(
    session: AsyncSession, approval: Approval, decision: str, note: str | None
) -> None:
    flow_id = await session.scalar(
        select(FlowVersion.flow_id)
        .join(Run, Run.flow_version_id == FlowVersion.id)
        .where(Run.id == approval.run_id)
    )
    words = {"approved": "核准", "rejected": "退回", "expired": "審核逾期"}
    edited = "（修改後核准）" if approval.edited else ""
    await record_audit(
        session,
        "approval_decision",
        summary=f"{words[decision]}積木 {approval.block_id} 的審核{edited}。",
        run_id=approval.run_id,
        flow_id=flow_id,
        actor="console",
        detail={
            "approval_id": str(approval.id),
            "block_id": approval.block_id,
            "decision": decision,
            "edited": approval.edited,
            "note": note,
        },
    )


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut)
async def approve(
    approval_id: uuid.UUID, body: ApproveIn, session: Session, queue: Queue
) -> ApprovalOut:
    approval = await lock_pending(session, approval_id)
    run_id, block_id = approval.run_id, approval.block_id
    pending = await rawstore.peek_pending(run_id, block_id)
    if pending is None:
        # 修改後的內容也要靠暫存的對照表才能換回原文，所以原文過期就不能繼續
        await persist.decide_approval(session, approval_id, "expired", note=body.note)
        await audit_decision(session, approval, "expired", body.note)
        await session.commit()
        await abort_run(run_id, block_id, StepStatus.FAILED, "failed", expired_message())
        raise HTTPException(410, expired_message())
    edited = body.content is not None and body.content != approval.content
    if edited:
        assert body.content is not None
        original, originals = pending
        restored = restore_pii(body.content, originals)
        await rawstore.put_pending(run_id, block_id, restored, originals)
    await persist.decide_approval(session, approval_id, "approved", note=body.note, edited=edited)
    await session.commit()
    try:
        await queue.enqueue("resume_run", str(run_id), block_id)
    except Exception as exc:
        logger.exception("無法將執行 %s 的續跑排入佇列", run_id)
        if edited:
            await rawstore.put_pending(run_id, block_id, original, originals)
        await persist.decide_approval(session, approval_id, "pending")
        await session.commit()
        raise HTTPException(503, "無法排入執行佇列，請確認 Redis 正在執行後再核准一次。") from exc
    # 續跑排入後才記錄核准；排入失敗時審核回到待審，不留下沒有生效的核准紀錄
    await audit_decision(session, approval, "approved", body.note)
    await session.commit()
    return await get_approval(approval_id, session)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut)
async def reject(approval_id: uuid.UUID, body: RejectIn, session: Session) -> ApprovalOut:
    approval = await lock_pending(session, approval_id)
    run_id, block_id = approval.run_id, approval.block_id
    await persist.decide_approval(session, approval_id, "rejected", note=body.note)
    await audit_decision(session, approval, "rejected", body.note)
    await session.commit()
    message = f"審核者退回：{body.note}" if body.note else "審核者退回了這筆結果。"
    await abort_run(run_id, block_id, StepStatus.REJECTED, "rejected", message)
    return await get_approval(approval_id, session)

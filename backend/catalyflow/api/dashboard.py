"""首頁儀表板：今日自動執行、待審核、最新比較、今日安全攔截、最近執行與最近一次 Agent 協作。"""

import uuid
from datetime import datetime, time
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.api.runs import RunSummary, Session, run_query, summary
from catalyflow.config import get_settings
from catalyflow.db.models import Approval, AuditEvent, Comparison, Flow, Run, RunCall, utcnow
from catalyflow.flowspec.blocks import BLOCKS
from catalyflow.flowspec.model import BlockType

router = APIRouter()
AUTO_TRIGGERS = ("schedule", "webhook")


class LatestComparison(BaseModel):
    id: uuid.UUID
    flow_name: str
    version_a: int
    version_b: int
    accuracy_a: float
    accuracy_b: float
    regressions: int


class CollaborationCall(BaseModel):
    caller: str
    callee: str
    caller_label: str
    callee_label: str
    callee_type: str  # 被呼叫積木的類型（agent、knowledge、tool），首頁依類型上色
    count: int
    elapsed_ms: int


class LatestCollaboration(BaseModel):
    run_id: uuid.UUID
    flow_name: str
    started_at: datetime
    calls: list[CollaborationCall]


class Dashboard(BaseModel):
    auto_runs_today: int
    pending_approvals: int
    latest_comparison: LatestComparison | None
    blocked_today: int
    recent_runs: list[RunSummary]
    latest_collaboration: LatestCollaboration | None = None


async def latest_collaboration(session: AsyncSession) -> LatestCollaboration | None:
    """最近一筆有 Agent 呼叫紀錄的執行，依（呼叫者, 被呼叫者）照第一次呼叫的順序彙總。"""
    counted = RunCall.status != "limit"
    run_id = await session.scalar(
        select(RunCall.run_id).where(counted).order_by(RunCall.created_at.desc()).limit(1)
    )
    if run_id is None:
        return None
    run, flow, version = (await session.execute(run_query().where(Run.id == run_id))).one()
    blocks = version.spec.get("blocks", [])
    labels = {
        b["id"]: b.get("settings", {}).get("label") or BLOCKS[BlockType(b["type"])].label
        for b in blocks
    }
    types = {b["id"]: b["type"] for b in blocks}
    calls = await session.scalars(
        select(RunCall).where(RunCall.run_id == run_id, counted)
        .order_by(RunCall.created_at, RunCall.seq)
    )
    grouped: dict[tuple[str, str], CollaborationCall] = {}
    for call in calls:
        key = (call.caller_block, call.callee_block)
        if key not in grouped:
            grouped[key] = CollaborationCall(
                caller=key[0], callee=key[1], caller_label=labels.get(key[0], key[0]),
                callee_label=labels.get(key[1], key[1]), callee_type=types.get(key[1], "tool"),
                count=0, elapsed_ms=0,
            )
        grouped[key].count += 1
        grouped[key].elapsed_ms += call.elapsed_ms or 0
    return LatestCollaboration(
        run_id=run.id, flow_name=flow.name, started_at=run.started_at or run.created_at,
        calls=list(grouped.values()),
    )


def start_of_today(now: datetime) -> datetime:
    """依 CATALYFLOW_TIMEZONE 計算「今日」的開始時間。"""
    zone = ZoneInfo(get_settings().timezone)
    return datetime.combine(now.astimezone(zone).date(), time(), tzinfo=zone)


async def dashboard_stats(session: AsyncSession, now: datetime) -> Dashboard:
    today = start_of_today(now)
    auto_runs = await session.scalar(
        select(func.count())
        .select_from(Run)
        .where(Run.trigger.in_(AUTO_TRIGGERS), Run.created_at >= today)
    )
    pending = await session.scalar(
        select(func.count()).select_from(Approval).where(Approval.status == "pending")
    )
    blocked = await session.scalar(
        select(func.count())
        .select_from(AuditEvent)
        .where(AuditEvent.kind == "security_block", AuditEvent.created_at >= today)
    )
    row = (
        await session.execute(
            select(Comparison, Flow.name)
            .join(Flow, Flow.id == Comparison.flow_id)
            .where(Comparison.status == "done", Comparison.summary.is_not(None))
            .order_by(Comparison.finished_at.desc().nulls_last())
            .limit(1)
        )
    ).first()
    latest = None
    if row is not None:
        comparison, flow_name = row
        result = comparison.summary or {}
        latest = LatestComparison(
            id=comparison.id,
            flow_name=flow_name,
            version_a=comparison.version_a,
            version_b=comparison.version_b,
            accuracy_a=result["a"]["accuracy"],
            accuracy_b=result["b"]["accuracy"],
            regressions=result["regressions"],
        )
    recent = await session.execute(run_query().order_by(Run.created_at.desc()).limit(10))
    return Dashboard(
        auto_runs_today=int(auto_runs or 0),
        pending_approvals=int(pending or 0),
        latest_comparison=latest,
        blocked_today=int(blocked or 0),
        recent_runs=[summary(run, flow, version) for run, flow, version in recent.all()],
        latest_collaboration=await latest_collaboration(session),
    )


@router.get("/dashboard")
async def get_dashboard(session: Session) -> Dashboard:
    return await dashboard_stats(session, utcnow())

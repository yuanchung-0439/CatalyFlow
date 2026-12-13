"""首頁儀表板：今日自動執行、待審核、最新比較、今日安全攔截與最近執行。"""

import uuid
from datetime import datetime, time
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.api.runs import RunSummary, Session, run_query, summary
from catalyflow.config import get_settings
from catalyflow.db.models import Approval, AuditEvent, Comparison, Flow, Run, utcnow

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


class Dashboard(BaseModel):
    auto_runs_today: int
    pending_approvals: int
    latest_comparison: LatestComparison | None
    blocked_today: int
    recent_runs: list[RunSummary]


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
    )


@router.get("/dashboard")
async def get_dashboard(session: Session) -> Dashboard:
    return await dashboard_stats(session, utcnow())

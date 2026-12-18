import uuid
from datetime import UTC, datetime

from catalyflow.api.dashboard import dashboard_stats
from catalyflow.audit import record_audit
from catalyflow.db.models import Approval, Comparison, Flow, FlowVersion, Run
from catalyflow.db.models import TestSet as SavedTestSet

# 台北 2026-12-13 10:00 = UTC 02:00
NOW = datetime(2026, 12, 13, 2, 0, tzinfo=UTC)


def utc(day, hour, minute):
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


async def seed(db):
    async with db() as session:
        flow = Flow(name="收件匣摘要")
        session.add(flow)
        await session.flush()
        version = FlowVersion(flow_id=flow.id, number=1, spec={"blocks": [], "links": []})
        session.add(version)
        await session.commit()
        return flow.id, version.id


def run(version_id, trigger, created_at, status="done"):
    return Run(flow_version_id=version_id, trigger=trigger, status=status, input_kind="text",
               input_ref="x", created_at=created_at)


async def test_today_counts_use_taipei_midnight(db):
    flow_id, version_id = await seed(db)
    async with db() as session:
        session.add_all([
            run(version_id, "schedule", utc(12, 16, 30)),   # 台北 12/13 00:30 → 今日
            run(version_id, "webhook", utc(13, 1, 0)),      # 台北 12/13 09:00 → 今日
            run(version_id, "schedule", utc(12, 15, 50)),   # 台北 12/12 23:50 → 昨日
            run(version_id, "test", utc(13, 1, 0)),         # 測試執行不算
            run(version_id, "manual", utc(13, 1, 0)),       # 手動不算
        ])
        await record_audit(session, "security_block", summary="今日攔截")
        await session.commit()
    async with db() as session:
        stats = await dashboard_stats(session, NOW)
    assert stats.auto_runs_today == 2
    assert stats.blocked_today == 1
    assert stats.latest_comparison is None
    assert len(stats.recent_runs) == 5
    assert stats.recent_runs[0].created_at >= stats.recent_runs[-1].created_at


async def test_yesterdays_block_is_not_today(db):
    async with db() as session:
        await record_audit(session, "security_block", summary="昨天")
        await session.commit()
    async with db() as session:
        stats = await dashboard_stats(session, datetime(2030, 1, 1, tzinfo=UTC))
    assert stats.blocked_today == 0


async def test_pending_approvals_and_latest_comparison(db):
    flow_id, version_id = await seed(db)
    async with db() as session:
        paused = run(version_id, "manual", utc(13, 1, 0), status="awaiting_approval")
        session.add(paused)
        test_set = SavedTestSet(flow_id=flow_id, name="文件分類 40 份", input_kind="text")
        session.add(test_set)
        await session.flush()
        session.add(Approval(run_id=paused.id, block_id="ap", status="pending", content="x",
                             instructions="", edited=False, expires_at=utc(16, 1, 0)))
        summary = {"a": {"accuracy": 0.85}, "b": {"accuracy": 0.9}, "regressions": 1,
                   "improvements": 3}
        session.add_all([
            Comparison(flow_id=flow_id, test_set_id=test_set.id, version_a=1, version_b=2,
                       output_block_id="out", scoring={"mode": "exact"}, status="done",
                       summary=summary, finished_at=utc(13, 1, 0)),
            Comparison(flow_id=flow_id, test_set_id=test_set.id, version_a=1, version_b=3,
                       output_block_id="out", scoring={"mode": "exact"}, status="running"),
        ])
        await session.commit()
    async with db() as session:
        stats = await dashboard_stats(session, NOW)
    assert stats.pending_approvals == 1
    latest = stats.latest_comparison
    assert latest is not None and latest.flow_name == "收件匣摘要"
    assert (latest.version_a, latest.version_b) == (1, 2)
    assert (latest.accuracy_a, latest.accuracy_b, latest.regressions) == (0.85, 0.9, 1)
    assert isinstance(latest.id, uuid.UUID)


async def test_dashboard_endpoint(client):
    body = (await client.get("/api/dashboard")).json()
    assert set(body) == {"auto_runs_today", "pending_approvals", "latest_comparison",
                         "blocked_today", "recent_runs", "latest_collaboration"}


async def test_dashboard_summarizes_latest_collaboration(db):
    from catalyflow.db.models import RunCall

    async with db() as session:
        flow = Flow(name="研究助理")
        session.add(flow)
        await session.flush()
        spec = {"blocks": [
            {"id": "lead", "type": "agent", "settings": {"label": "研究主管"}},
            {"id": "res", "type": "agent", "settings": {"label": "查資料"}},
            {"id": "wri", "type": "agent", "settings": {}},
        ], "links": []}
        version = FlowVersion(flow_id=flow.id, number=1, spec=spec)
        session.add(version)
        await session.flush()
        old = run(version.id, "manual", utc(12, 1, 0))
        new = run(version.id, "manual", utc(13, 1, 0))
        session.add_all([old, new])
        await session.flush()
        session.add_all([
            RunCall(run_id=old.id, caller_block="lead", callee_block="res", seq=1, status="done",
                    elapsed_ms=5, created_at=utc(12, 1, 1)),
            RunCall(run_id=new.id, caller_block="lead", callee_block="res", seq=1, status="done",
                    elapsed_ms=100, created_at=utc(13, 1, 1)),
            RunCall(run_id=new.id, caller_block="lead", callee_block="res", seq=2, status="done",
                    elapsed_ms=50, created_at=utc(13, 1, 2)),
            RunCall(run_id=new.id, caller_block="lead", callee_block="wri", seq=3, status="done",
                    elapsed_ms=None, created_at=utc(13, 1, 3)),
            RunCall(run_id=new.id, caller_block="lead", callee_block="lead", seq=4, status="limit",
                    created_at=utc(13, 1, 4)),
        ])
        await session.commit()
        stats = await dashboard_stats(session, NOW)
    latest = stats.latest_collaboration
    assert latest is not None and latest.run_id == new.id and latest.flow_name == "研究助理"
    assert [c.model_dump() for c in latest.calls] == [
        {"caller": "lead", "callee": "res", "caller_label": "研究主管", "callee_label": "查資料",
         "callee_type": "agent", "count": 2, "elapsed_ms": 150},
        {"caller": "lead", "callee": "wri", "caller_label": "研究主管", "callee_label": "Agent",
         "callee_type": "agent", "count": 1, "elapsed_ms": 0},
    ]


async def test_dashboard_collaboration_is_null_without_calls(db):
    await seed(db)
    async with db() as session:
        stats = await dashboard_stats(session, NOW)
    assert stats.latest_collaboration is None

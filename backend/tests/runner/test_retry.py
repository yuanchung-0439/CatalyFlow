import uuid

import pytest
from sqlalchemy import select

from catalyflow.db.models import AuditEvent, Flow, Run
from catalyflow.runner import boundaries, rawstore
from catalyflow.runner.boundaries import BoundaryOutcome
from catalyflow.runner.events import StepStatus
from catalyflow.runner.pipeline import abort_run, execute_run
from catalyflow.runner.segment_runner import SegmentResult
from tests.pii_scan import find_raw_pii
from tests.runner.test_pipeline import FakeRunner, Published
from tests.specs import schedule_spec
from tests.test_scheduler import at, make_flow

RAW = "聯絡人身分證 A123456789，電話 0912345678"


async def due_run(client, spec=None):
    from catalyflow.scheduler import fire_due_schedules

    flow_id = await make_flow(client, spec)
    assert await fire_due_schedules(at(10)) == []
    (run_id,) = await fire_due_schedules(at(10, 5))
    return flow_id, run_id


async def attempts(db):
    async with db() as session:
        return (await session.scalars(select(Run).order_by(Run.attempt))).all()


async def test_two_failures_then_success_use_original_version_text_and_delay(
    client, db, scheduler_queue
):
    flow_id, first = await due_run(client)
    replacement = schedule_spec(text="另一版輸入", retries=0)
    await client.put(f"/api/flows/{flow_id}", json={"spec": replacement})
    response = await client.post(f"/api/flows/{flow_id}/versions/2/promote", json={})
    assert response.status_code == 200, response.text

    broken = FakeRunner({0: SegmentResult(error="暫時無法處理，請稍後重試。")})
    await execute_run(first, runner=broken, publish=Published())
    second = uuid.UUID(scheduler_queue.jobs[1][1])
    await execute_run(second, runner=broken, publish=Published())
    third = uuid.UUID(scheduler_queue.jobs[2][1])
    success = FakeRunner()
    await execute_run(third, runner=success, publish=Published())

    rows = await attempts(db)
    assert [run.status for run in rows] == ["failed", "failed", "done"]
    assert [run.attempt for run in rows] == [1, 2, 3]
    assert [run.retry_of for run in rows] == [None, first, first]
    assert len({run.flow_version_id for run in rows}) == 1
    assert all(call[1] == "上線版固定輸入" for call in broken.calls + success.calls)
    assert len(broken.calls + success.calls) == 3
    assert scheduler_queue.jobs == [
        ("execute_run", str(first)),
        ("execute_run", str(second), 30),
        ("execute_run", str(third), 60),
    ]
    for run in rows:
        assert await rawstore.get_input(run.id) is None


async def test_file_retry_reuses_input_path_and_uses_configured_delay(client, db, scheduler_queue):
    spec = schedule_spec("file", retries=1, retry_base_seconds=10)
    flow_id = await make_flow(client, spec)
    upload = await client.post(
        f"/api/flows/{flow_id}/inbox", files={"files": ("檔案.txt", b"file")}
    )
    assert upload.status_code == 201
    (first,) = (await client.post(f"/api/schedules/{flow_id}/run-now")).json()["run_ids"]
    runner = FakeRunner({0: SegmentResult(error="檔案無法解析，請檢查格式。")})
    await execute_run(uuid.UUID(first), runner=runner, publish=Published())
    original, retry = await attempts(db)
    assert original.input_ref == retry.input_ref == runner.calls[0][1]
    assert retry.retry_of == original.id
    assert scheduler_queue.jobs[-1] == ("execute_run", str(retry.id), 10)


@pytest.mark.parametrize("status", ["blocked", "rejected"])
async def test_blocked_and_rejected_runs_do_not_retry(
    client, db, scheduler_queue, monkeypatch, status
):
    _, first = await due_run(client)
    if status == "blocked":

        async def block_input(run_id, text, block_id):
            return BoundaryOutcome("block", reason="安全檢查攔下，請修正輸入。")

        monkeypatch.setattr(boundaries, "check_run_input", block_input)
        await execute_run(first, runner=FakeRunner(), publish=Published())
    else:
        await abort_run(first, "in", StepStatus.FAILED, status, "審核退回。", publish=Published())
    assert [run.status for run in await attempts(db)] == [status]
    assert scheduler_queue.jobs == [("execute_run", str(first))]


async def test_exhaustion_creates_one_notification_and_audit_without_raw_pii(
    client, db, scheduler_queue
):
    from catalyflow.scheduler import on_run_settled

    flow_id, first = await due_run(client, schedule_spec(text=RAW, retries=2))
    saved = (await client.get(f"/api/flows/{flow_id}")).json()
    assert saved["spec"]["blocks"][0]["settings"]["text"] == RAW
    runner = FakeRunner({0: SegmentResult(error=f"處理失敗：{RAW}。請檢查輸入。")})
    # 讓通知也包含需要遮罩的文字，再改回流程名稱以隔離既有的名稱欄位。
    async with db() as session:
        flow = await session.get(Flow, flow_id)
        flow.name = RAW
        await session.commit()
    for index in range(3):
        run_id = uuid.UUID(scheduler_queue.jobs[index][1])
        assert await rawstore.get_input(run_id) == RAW
        await execute_run(run_id, runner=runner, publish=Published())
        assert await rawstore.get_input(run_id) is None
        await on_run_settled(run_id, "failed")
    assert [call[1] for call in runner.calls] == [RAW] * 3
    assert len(scheduler_queue.jobs) == 3 and scheduler_queue.jobs[0][1] == str(first)
    notifications = (await client.get("/api/notifications?unread=1")).json()
    (notice,) = notifications
    assert notice["kind"] == "retry_exhausted" and notice["link"] == f"/runs/{run_id}"
    assert "排程執行失敗：" in notice["title"] and "重試 2 次仍然失敗" in notice["title"]
    assert "[身分證字號_1]" in notice["title"]
    async with db() as session:
        flow = await session.get(Flow, flow_id)
        flow.name = "定時整理"
        await session.flush()
        (audit,) = (
            await session.scalars(select(AuditEvent).where(AuditEvent.kind == "retry_exhausted"))
        ).all()
        assert (audit.run_id, audit.flow_id, audit.actor) == (run_id, flow_id, "scheduler")
        assert await find_raw_pii(session, ["A123456789", "0912345678"]) == []


async def test_run_list_links_retry_to_first_attempt(client, scheduler_queue):
    flow_id, first = await due_run(client, schedule_spec(retries=1))
    broken = FakeRunner({0: SegmentResult(error="暫時無法處理，請稍後重試。")})
    await execute_run(first, runner=broken, publish=Published())
    second = scheduler_queue.jobs[1][1]

    runs = (await client.get("/api/runs", params={"trigger": "schedule"})).json()
    assert {run["id"]: (run["attempt"], run["retry_of"]) for run in runs} == {
        str(first): (1, None),
        second: (2, str(first)),
    }
    detail = (await client.get(f"/api/runs/{second}")).json()
    assert detail["retry_of"] == str(first)

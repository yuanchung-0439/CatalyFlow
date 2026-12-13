from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from catalyflow.db.models import AuditEvent
from tests.specs import echo_spec, schedule_spec
from tests.test_scheduler import at, make_flow


async def test_schedule_controls_and_runs_filter(client, db, queue, monkeypatch):
    from catalyflow.api import schedules

    now = at(10)
    monkeypatch.setattr(schedules, "utcnow", lambda: now)
    flow_id = await make_flow(client)
    await make_flow(client, echo_spec(), name="手動整理")
    url = f"/api/schedules/{flow_id}"
    listed = (await client.get("/api/schedules")).json()
    assert len(listed) == 1
    row = listed[0]
    assert row == {
        "flow_id": str(flow_id),
        "flow_name": "定時整理",
        "live_version": 1,
        "cron": "*/5 * * * *",
        "kind": "text",
        "paused": False,
        "last_fired_at": None,
        "inbox_pending": 0,
        "recent_runs": [],
        "next_fires": [f"2026-12-01T18:{minute}:00+08:00" for minute in ("05", "10", "15")],
    }
    assert (await client.post(f"{url}/pause")).json()["paused"] is True
    response = await client.post(f"{url}/run-now")
    assert response.status_code == 201, response.text
    (run_id,) = response.json()["run_ids"]
    assert queue.jobs == [("execute_run", run_id)]
    now += timedelta(minutes=1)
    assert (await client.post(f"{url}/resume")).json()["paused"] is False
    manual = await client.post(f"/api/flows/{flow_id}/runs", json={"text": "手動輸入"})
    assert manual.status_code == 201, manual.text
    (row,) = (await client.get("/api/schedules")).json()
    assert row["last_fired_at"] is None
    assert [(run["id"], run["attempt"]) for run in row["recent_runs"]] == [(run_id, 1)]
    runs = (await client.get("/api/runs", params={"trigger": "schedule"})).json()
    assert [run["id"] for run in runs] == [run_id]
    async with db() as session:
        events = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.kind == "schedule_changed")
            .order_by(AuditEvent.created_at)
        )
        assert [(event.flow_id, event.actor) for event in events] == [(flow_id, "console")] * 2


async def test_inbox_upload_validation_and_processed_count(client, queue):
    flow_id = await make_flow(client, schedule_spec("file"))
    inbox = f"/api/flows/{flow_id}/inbox"
    run_now = f"/api/schedules/{flow_id}/run-now"
    empty = (await client.get(inbox)).json()
    assert Path(empty["folder"]).parts[-2:] == ("inbox", str(flow_id))
    assert empty["pending"] == [] and empty["processed_count"] == 0
    invalid = await client.post(
        inbox,
        files=[
            ("files", ("有效.txt", b"data")),
            ("files", ("錯誤.zip", b"data")),
        ],
    )
    assert invalid.status_code == 400 and "不支援" in invalid.json()["detail"]
    assert (await client.get(inbox)).json()["pending"] == []
    assert (await client.post(inbox, files={"files": ("空白.txt", b"")})).status_code == 400
    good = await client.post(inbox, files={"files": ("../照片.jpg", b"picture")})
    assert good.status_code == 201, good.text
    assert (await client.get(inbox)).json()["pending"] == ["照片.jpeg"]
    assert (await client.get("/api/schedules")).json()[0]["inbox_pending"] == 1
    assert len((await client.post(run_now)).json()["run_ids"]) == 1
    assert (await client.post(run_now)).json()["run_ids"] == []
    assert (await client.get(inbox)).json() == empty | {"processed_count": 1}
    assert len(queue.jobs) == 1


async def test_no_schedule_on_live_version_cannot_be_run_now(client):
    flow_id = await make_flow(client, echo_spec())
    await client.put(f"/api/flows/{flow_id}", json={"spec": schedule_spec()})
    response = await client.post(f"/api/schedules/{flow_id}/run-now")
    assert response.status_code == 404 and "上線版" in response.json()["detail"]


async def test_notifications_read_and_read_all(client, db):
    from catalyflow.notify import notify

    async with db() as session:
        await notify(session, "retry_exhausted", "第一筆", "聯絡 test@example.org", "/runs/1")
        await notify(session, "retry_exhausted", "第二筆", "處理失敗", "/runs/2")
        await session.commit()
    url = "/api/notifications"
    notifications = (await client.get(f"{url}?unread=1")).json()
    assert len(notifications) == 2
    first = next(item for item in notifications if item["title"] == "第一筆")
    assert first["body"] == "聯絡 [Email_1]" and first["read_at"] is None
    read = await client.post(f"{url}/{first['id']}/read")
    assert read.status_code == 200 and read.json()["read_at"] is not None
    unread = (await client.get(f"{url}?unread=1")).json()
    assert [item["title"] for item in unread] == ["第二筆"]
    assert (await client.post(f"{url}/read-all")).status_code == 200
    assert (await client.get(f"{url}?unread=1")).json() == []
    assert len((await client.get(url)).json()) == 2

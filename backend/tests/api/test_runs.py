import asyncio
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from catalyflow.api import runs
from catalyflow.db.models import Run
from catalyflow.runner import persist
from catalyflow.runner.events import StepEvent, StepStatus
from catalyflow.runner.pipeline import execute_run, redis_publish
from tests.pdf import tiny_pdf
from tests.specs import doc_spec, echo_spec, text_spec


async def create_flow(client, spec):
    response = await client.post("/api/flows", json={"name": "f", "spec": spec})
    return response.json()["id"]


async def test_run_uses_the_version_the_editor_shows(client, queue):
    flow_id = await create_flow(client, text_spec())
    saved = await client.put(f"/api/flows/{flow_id}", json={"spec": text_spec("改過的指示")})
    assert saved.json()["version"] == 2
    response = await client.post(f"/api/flows/{flow_id}/runs?version=1", json={"text": "你好"})
    assert response.status_code == 201
    run = (await client.get(f"/api/runs/{response.json()['run_ids'][0]}")).json()
    assert run["version"] == 1
    missing = await client.post(f"/api/flows/{flow_id}/runs?version=9", json={"text": "你好"})
    assert missing.status_code == 404


async def test_text_run_is_queued(client, queue):
    flow_id = await create_flow(client, text_spec())
    response = await client.post(f"/api/flows/{flow_id}/runs", json={"text": "你好"})
    assert response.status_code == 201
    body = response.json()
    assert body["batch_id"] is None and len(body["run_ids"]) == 1
    assert queue.jobs == [("execute_run", body["run_ids"][0])]
    run = (await client.get(f"/api/runs/{body['run_ids'][0]}")).json()
    assert run["status"] == "queued" and run["input_kind"] == "text"
    assert run["flow_id"] == flow_id and run["version"] == 1


async def test_text_flow_rejects_files(client, queue):
    flow_id = await create_flow(client, text_spec())
    files = {"files": ("a.pdf", tiny_pdf("x"), "application/pdf")}
    response = await client.post(f"/api/flows/{flow_id}/runs", files=files)
    assert response.status_code == 400
    assert "文字" in response.json()["detail"]


async def test_unsupported_and_empty_files_are_rejected(client, queue):
    flow_id = await create_flow(client, doc_spec())
    for name, content in (("virus.exe", b"MZ..."), ("empty.pdf", b"")):
        files = {"files": (name, content, "application/octet-stream")}
        response = await client.post(f"/api/flows/{flow_id}/runs", files=files)
        assert response.status_code == 400
        assert "支援的格式" in response.json()["detail"]
        assert name in response.json()["detail"]
    assert queue.jobs == []


async def test_jpg_run_upload_is_saved_as_jpeg(client, db):
    flow_id = await create_flow(client, doc_spec())
    data = b"\xff\xd8\xff\xd9"
    response = await client.post(
        f"/api/flows/{flow_id}/runs", files={"files": ("掃描.JPG", data, "image/jpeg")}
    )
    assert response.status_code == 201
    async with db() as session:
        run = await session.get(Run, uuid.UUID(response.json()["run_ids"][0]))
        path = Path(run.input_ref)
    assert path.name == "掃描.jpeg"
    assert path.read_bytes() == data


@pytest.mark.parametrize("queued_count", [0, 1])
async def test_file_runs_fail_when_enqueue_stops(client, queue, monkeypatch, queued_count):
    flow_id = await create_flow(client, doc_spec())
    enqueue = queue.enqueue
    attempted = []

    async def enqueue_until_failure(name, run_id):
        attempted.append(run_id)
        if len(queue.jobs) == queued_count:
            raise ConnectionError("Redis unavailable")
        await enqueue(name, run_id)

    monkeypatch.setattr(queue, "enqueue", enqueue_until_failure)
    names = ["one.txt", "two.txt", "three.txt"] if queued_count else ["one.txt"]
    files = [("files", (name, b"document")) for name in names]
    error = "無法排入執行佇列，請確認 Redis 正在執行後重新執行。"

    response = await client.post(f"/api/flows/{flow_id}/runs", files=files)
    assert response.status_code == 503
    assert response.json() == {"detail": error}
    assert len(attempted) == queued_count + 1
    listed = (await client.get("/api/runs", params={"flow_id": flow_id})).json()
    by_name = {run["input_name"]: run for run in listed}
    assert set(by_name) == set(names)
    for name in names[:queued_count]:
        assert by_name[name]["status"] == "queued" and by_name[name]["error"] is None
    for name in names[queued_count:]:
        assert by_name[name]["status"] == "failed" and by_name[name]["error"] == error
        assert by_name[name]["finished_at"] is not None


async def test_text_run_fails_when_enqueue_stops(client, queue, monkeypatch):
    flow_id = await create_flow(client, text_spec())

    async def broken_enqueue(name, run_id):
        raise ConnectionError("Redis unavailable")

    monkeypatch.setattr(queue, "enqueue", broken_enqueue)
    response = await client.post(f"/api/flows/{flow_id}/runs", json={"text": "你好"})
    assert response.status_code == 503
    [run] = (await client.get("/api/runs", params={"flow_id": flow_id})).json()
    assert run["status"] == "failed"
    assert run["error"] == "無法排入執行佇列，請確認 Redis 正在執行後重新執行。"


async def test_batch_with_broken_pdf_fails_only_that_run(client, queue):
    flow_id = await create_flow(client, {
        **doc_spec(),
        "blocks": [b for b in doc_spec()["blocks"] if b["id"] != "ag"],
        "links": [
            {"source": "in", "source_port": "out", "target": "dp", "target_port": "in"},
            {"source": "dp", "source_port": "out", "target": "out", "target_port": "in"},
        ],
    })
    files = [
        ("files", ("one.pdf", tiny_pdf("First document about contracts"), "application/pdf")),
        ("files", ("broken.pdf", b"%PDF-1.4\nthis file is broken", "application/pdf")),
        ("files", ("two.pdf", tiny_pdf("Second document about invoices"), "application/pdf")),
    ]
    response = await client.post(f"/api/flows/{flow_id}/runs", files=files)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["batch_id"] and len(body["run_ids"]) == 3
    for run_id in body["run_ids"]:
        await execute_run(uuid.UUID(run_id))
    batch = (await client.get(f"/api/batches/{body['batch_id']}")).json()
    statuses = {r["input_name"]: r["status"] for r in batch["runs"]}
    assert statuses == {"one.pdf": "done", "broken.pdf": "failed", "two.pdf": "done"}
    assert batch["stats"]["done"] == 2 and batch["stats"]["failed"] == 1
    broken = next(r for r in batch["runs"] if r["input_name"] == "broken.pdf")
    detail = (await client.get(f"/api/runs/{broken['id']}")).json()
    assert detail["error"] and "Traceback" not in detail["error"]
    assert all(word in detail["error"] for word in ("broken.pdf", "損毀", "OCR"))
    step = next(s for s in detail["steps"] if s["block_id"] == "dp")
    assert step["status"] == "failed" and step["error"] == detail["error"]
    good = next(r for r in batch["runs"] if r["input_name"] == "one.pdf")
    detail = (await client.get(f"/api/runs/{good['id']}")).json()
    assert "contracts" in detail["outputs"][0]["content"]


async def test_list_runs_filters_by_flow_and_status(client, queue):
    a = await create_flow(client, echo_spec())
    b = await create_flow(client, echo_spec())
    run_a = (await client.post(f"/api/flows/{a}/runs", json={"text": "1"})).json()["run_ids"][0]
    await client.post(f"/api/flows/{b}/runs", json={"text": "2"})
    await execute_run(uuid.UUID(run_a))
    listed = (await client.get("/api/runs", params={"flow_id": a})).json()
    assert [r["id"] for r in listed] == [run_a]
    assert (await client.get("/api/runs", params={"status": "done"})).json()[0]["id"] == run_a
    assert len((await client.get("/api/runs", params={"status": "queued"})).json()) == 1


async def test_events_stream_sends_snapshot_then_run_end(client, queue):
    flow_id = await create_flow(client, echo_spec())
    run_id = (await client.post(f"/api/flows/{flow_id}/runs", json={"text": "hi"})).json()[
        "run_ids"
    ][0]

    async def publish_later():
        await asyncio.sleep(0.5)
        await redis_publish(uuid.UUID(run_id), {"block_id": "in", "status": "running",
                                                "output_preview": None, "error": None,
                                                "elapsed_ms": None})
        await redis_publish(uuid.UUID(run_id), {"type": "run_end", "status": "done",
                                                "error": None})

    task = asyncio.create_task(publish_later())
    response = await client.get(f"/api/runs/{run_id}/events")
    await task
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in response.text.splitlines()
              if line.startswith("data: ")]
    assert events[0]["type"] == "snapshot" and events[0]["status"] == "queued"
    assert events[1]["block_id"] == "in"
    assert events[-1] == {"type": "run_end", "status": "done", "error": None}


async def test_events_stream_of_finished_run_ends_immediately(client, queue):
    flow_id = await create_flow(client, echo_spec())
    run_id = (await client.post(f"/api/flows/{flow_id}/runs", json={"text": "hi"})).json()[
        "run_ids"
    ][0]
    await execute_run(uuid.UUID(run_id))
    response = await client.get(f"/api/runs/{run_id}/events")
    events = [json.loads(line[6:]) for line in response.text.splitlines()
              if line.startswith("data: ")]
    assert events[0]["type"] == "snapshot" and len(events[0]["steps"]) == 2
    assert events[-1]["type"] == "run_end" and events[-1]["status"] == "done"


@pytest.mark.parametrize("status", ["done", "failed"])
async def test_events_stream_recovers_when_redis_run_end_is_missing(
    client, db, monkeypatch, status
):
    flow_id = await create_flow(client, echo_spec())
    created = await client.post(f"/api/flows/{flow_id}/runs", json={"text": "hi"})
    run_id = uuid.UUID(created.json()["run_ids"][0])
    error = "輸出失敗，請重新執行。" if status == "failed" else None
    redis = runs.redis_client()
    pubsub = redis.pubsub()
    polls = 0

    async def wait_without_event(**kwargs):
        nonlocal polls
        polls += 1
        if polls == 1:
            return None
        if polls > 2:
            pytest.fail("執行已是終態，串流仍在等候 Redis 事件")
        async with db() as session:
            event = StepEvent("out", StepStatus(status), error=error)
            await persist.record_step(session, run_id, event)
            await persist.mark_run(session, run_id, status, error)
            await session.commit()
        return None

    monkeypatch.setattr(pubsub, "get_message", wait_without_event)
    monkeypatch.setattr(redis, "pubsub", lambda: pubsub)

    response = await client.get(f"/api/runs/{run_id}/events")
    assert response.status_code == 200
    assert ": keep-alive\n\n" in response.text
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    initial, final, end = events
    assert initial == {
        "type": "snapshot", "status": "queued", "error": None, "steps": [], "calls": []}
    assert final == {
        "type": "snapshot",
        "status": status,
        "error": error,
        "steps": [
            {
                "block_id": "out", "status": status, "error": error,
                "output_preview": None, "elapsed_ms": None,
            }
        ],
        "calls": [],
    }
    assert end == {"type": "run_end", "status": status, "error": error}


async def test_file_schedule_flow_rejects_text_runs(client, queue):
    from tests.specs import block, link
    spec = {"format_version": 1,
            "blocks": [block("in", "schedule", cron="0 9 * * *", kind="file"),
                       block("dp", "doc_parse"), block("out", "output")],
            "links": [link("in", "dp"), link("dp", "out")]}
    flow_id = await create_flow(client, spec)
    response = await client.post(f"/api/flows/{flow_id}/runs", json={"text": "你好"})
    assert response.status_code == 400 and "上傳檔案" in response.json()["detail"]


async def test_text_input_is_purged_when_enqueue_fails(client, queue, monkeypatch, db):
    from catalyflow.runner import rawstore

    flow_id = await create_flow(client, echo_spec())

    async def broken(*args, **kwargs):
        raise ConnectionError("Redis unavailable")

    monkeypatch.setattr(queue, "enqueue", broken)
    response = await client.post(f"/api/flows/{flow_id}/runs", json={"text": "A123456789"})
    assert response.status_code == 503
    async with db() as session:
        run = (await session.scalars(select(Run))).one()
    assert run.status == "failed"
    assert await rawstore.get_input(run.id) is None


@pytest.mark.parametrize("status", ["blocked", "rejected", "awaiting_approval"])
async def test_events_stream_ends_for_every_stopping_status(client, db, status):
    flow_id = await create_flow(client, echo_spec())
    run_id = (await client.post(f"/api/flows/{flow_id}/runs", json={"text": "hi"})).json()[
        "run_ids"
    ][0]
    async with db() as session:
        await persist.mark_run(session, uuid.UUID(run_id), status, "停在這裡")
        await session.commit()
    response = await asyncio.wait_for(client.get(f"/api/runs/{run_id}/events"), timeout=5)
    events = [json.loads(line[6:]) for line in response.text.splitlines()
              if line.startswith("data: ")]
    assert events[-1]["type"] == "run_end" and events[-1]["status"] == status


async def test_run_detail_lists_calls(client, queue, db):
    from catalyflow.runner.events import CallEvent

    flow_id = await create_flow(client, text_spec())
    response = await client.post(f"/api/flows/{flow_id}/runs", json={"text": "你好"})
    run_id = uuid.UUID(response.json()["run_ids"][0])
    events = [CallEvent("ag", "calc", 1, "running", task="1+1"),
              CallEvent("ag", "calc", 2, "running", task="2+1"),
              CallEvent("ag", "calc", 1, "done", result="2", elapsed_ms=3)]
    async with db() as session:
        for event in events:
            await persist.record_call(session, run_id, event)
        await session.commit()
    detail = (await client.get(f"/api/runs/{run_id}")).json()
    assert [(c["caller"], c["callee"], c["seq"], c["task_preview"]) for c in detail["calls"]] == [
        ("ag", "calc", 1, "1+1"), ("ag", "calc", 2, "2+1")]
    assert detail["calls"][0]["result_preview"] == "2" and detail["calls"][0]["status"] == "done"
    assert detail["calls"][1]["status"] == "running"

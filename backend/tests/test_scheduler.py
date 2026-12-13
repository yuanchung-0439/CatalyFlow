import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from catalyflow.config import get_settings
from catalyflow.db.models import Batch, Flow, Run
from catalyflow.runner import rawstore
from tests.specs import echo_spec, schedule_spec


def at(hour, minute=0):
    return datetime(2026, 12, 1, hour, minute, tzinfo=UTC)


async def make_flow(client, spec=None, *, name="定時整理"):
    response = await client.post("/api/flows", json={"name": name, "spec": spec or schedule_spec()})
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


@pytest.mark.parametrize("first_fire", [at(10, 5), at(10, 31)])
async def test_due_schedule_initializes_then_fires_live_version_once(
    client, db, scheduler_queue, first_fire
):
    from catalyflow.scheduler import fire_due_schedules

    flow_id = await make_flow(client)
    draft = schedule_spec(cron="* * * * *", text="草稿輸入")
    assert (await client.put(f"/api/flows/{flow_id}", json={"spec": draft})).status_code == 200

    assert await fire_due_schedules(at(10)) == []
    assert await fire_due_schedules(at(10, 4)) == []
    (first,) = await fire_due_schedules(first_fire)
    assert await fire_due_schedules(first_fire) == []
    assert scheduler_queue.jobs == [("execute_run", str(first))]
    async with db() as session:
        runs = (await session.scalars(select(Run))).all()
        flow = await session.get(Flow, flow_id)
        (run,) = runs
        assert run.id == first and run.flow_version_id == flow.live_version_id
        assert (run.trigger, run.attempt, run.created_at) == ("schedule", 1, first_fire)
    assert await rawstore.get_input(first) == "上線版固定輸入"


async def test_ineligible_flows_do_not_fire(client, db, scheduler_queue):
    from catalyflow.scheduler import fire_due_schedules

    paused = await make_flow(client)
    archived = await make_flow(client)
    unpublished = await make_flow(client)
    no_schedule = await make_flow(client, echo_spec())
    assert (
        await client.put(f"/api/flows/{no_schedule}", json={"spec": schedule_spec()})
    ).status_code == 200
    assert await fire_due_schedules(at(10)) == []
    assert (await client.post(f"/api/schedules/{paused}/pause")).status_code == 200
    assert (await client.delete(f"/api/flows/{archived}")).status_code == 204
    async with db() as session:
        flow = await session.get(Flow, unpublished)
        flow.live_version_id = None
        await session.commit()
    assert await fire_due_schedules(at(10, 5)) == []
    assert scheduler_queue.jobs == []


async def test_concurrent_ticks_create_one_run(client, scheduler_queue):
    from catalyflow.scheduler import fire_due_schedules

    await make_flow(client)
    assert await asyncio.gather(*[fire_due_schedules(at(10)) for _ in range(2)]) == [[], []]
    results = await asyncio.gather(*[fire_due_schedules(at(10, 5)) for _ in range(2)])
    assert sorted(map(len, results)) == [0, 1]
    assert len(scheduler_queue.jobs) == 1


async def test_cron_uses_taipei_time(client, scheduler_queue):
    from catalyflow.scheduler import fire_due_schedules

    await make_flow(client, schedule_spec(cron="0 9 * * *"))
    assert await fire_due_schedules(at(0, 58)) == []
    assert await fire_due_schedules(at(0, 59)) == []
    assert len(await fire_due_schedules(at(1))) == 1


async def test_inbox_files_are_batched_and_only_moved_once(client, db, scheduler_queue):
    from catalyflow.scheduler import fire_due_schedules

    flow_id = await make_flow(client, schedule_spec("file"))
    folder = get_settings().data_dir / "inbox" / str(flow_id)
    folder.mkdir(parents=True)
    files = {"甲.txt": b"first", "乙.md": b"second"}
    for filename, content in files.items():
        (folder / filename).write_bytes(content)
    (folder / "略過.zip").write_bytes(b"unsupported")

    assert await fire_due_schedules(at(10)) == []
    run_ids = await fire_due_schedules(at(10, 5))
    assert len(run_ids) == 2
    assert await fire_due_schedules(at(10, 10)) == []
    assert sorted(p.name for p in folder.iterdir()) == ["processed", "略過.zip"]
    processed = list((folder / "processed").iterdir())
    assert sorted(p.read_bytes() for p in processed) == sorted(files.values())
    assert all(any(p.name.endswith(f"-{name}") for p in processed) for name in files)
    async with db() as session:
        (batch,) = (await session.scalars(select(Batch))).all()
        assert batch.total == 2
        for run_id in run_ids:
            run = await session.get(Run, run_id)
            assert run.batch_id == batch.id
            path = Path(run.input_ref)
            assert path.parent == get_settings().data_dir.resolve() / "uploads" / str(run_id)
            assert path.read_bytes() == files[path.name]


async def test_inbox_move_failure_leaves_file_pending(client, scheduler_queue, monkeypatch):
    from catalyflow.scheduler import fire_due_schedules

    flow_id = await make_flow(client, schedule_spec("file"))
    folder = get_settings().data_dir / "inbox" / str(flow_id)
    folder.mkdir(parents=True)
    (folder / "保留.txt").write_text("下次處理")
    (folder / "移動.txt").write_text("這次處理")
    rename = Path.rename

    def fail_one(source, target):
        if source.name == "保留.txt":
            raise PermissionError
        return rename(source, target)

    monkeypatch.setattr(Path, "rename", fail_one)
    assert await fire_due_schedules(at(10)) == []
    assert len(await fire_due_schedules(at(10, 5))) == 1
    assert (folder / "保留.txt").is_file()
    assert not (folder / "移動.txt").exists()

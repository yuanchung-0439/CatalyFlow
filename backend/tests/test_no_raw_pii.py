"""個資原文不得寫進資料庫（設計文件 9.4）。"""

import os
import uuid

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy import text as sql

from catalyflow.config import get_settings
from catalyflow.db.models import Run
from catalyflow.runner import rawstore
from catalyflow.runner.pipeline import execute_run
from catalyflow.runner.segment_runner import SegmentResult
from tests.pii_scan import find_raw_pii
from tests.runner.test_pipeline import FakeRunner, Published
from tests.specs import echo_spec

RAW = "我的身分證 A123456789，電話 0912345678"
NEEDLES = ["A123456789", "0912345678"]


class EchoRunner(FakeRunner):
    """把收到的輸入原樣當作每個積木的輸出與流程的輸出。"""

    async def __call__(self, seg, input_value, on_event, execute=None):
        from catalyflow.runner.events import StepEvent, StepStatus

        for block in seg.block_ids:
            await on_event(StepEvent(block, StepStatus.DONE, output=input_value))
        return SegmentResult(outputs={b: input_value for b in seg.output_blocks})


async def test_text_run_with_pii_leaves_no_raw_text_in_database(client, queue, db):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": echo_spec()})).json()
    response = await client.post(f"/api/flows/{flow['id']}/runs", json={"text": RAW})
    run_id = uuid.UUID(response.json()["run_ids"][0])
    published = Published()
    await execute_run(run_id, runner=EchoRunner(), publish=published)
    async with db() as session:
        run = await session.get(Run, run_id)
        assert run.status == "done", run.error
        assert await find_raw_pii(session, NEEDLES) == []
    assert await rawstore.get_input(run_id) is None
    previews = [m.get("output_preview") or "" for m in published]
    assert any("[身分證字號_1]" in p for p in previews)
    assert not any("A123456789" in p for p in previews)


async def test_run_fails_clearly_when_raw_input_expired(client, queue, db):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": echo_spec()})).json()
    response = await client.post(f"/api/flows/{flow['id']}/runs", json={"text": RAW})
    run_id = uuid.UUID(response.json()["run_ids"][0])
    await rawstore.purge(run_id)
    await execute_run(run_id, runner=EchoRunner(), publish=Published())
    async with db() as session:
        run = await session.get(Run, run_id)
    assert run.status == "failed" and "保存期限" in run.error


async def test_migration_masks_existing_rows(db):
    config = Config(os.path.join(os.path.dirname(os.path.dirname(__file__)), "alembic.ini"))
    url = get_settings().sync_database_url
    config.attributes["database_url"] = url
    command.downgrade(config, "0002")
    engine = create_engine(url)
    flow_id, version_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(sql("INSERT INTO flows (id, name, created_at, updated_at, archived) "
                             "VALUES (:id, 'f', now(), now(), false)"), {"id": flow_id})
            conn.execute(sql("INSERT INTO flow_versions (id, flow_id, number, spec, created_at) "
                             "VALUES (:id, :flow, 1, '{}', now())"),
                         {"id": version_id, "flow": flow_id})
            conn.execute(sql("INSERT INTO runs (id, flow_version_id, trigger, status, input_kind, "
                             "input_ref, error, created_at) VALUES (:id, :v, 'manual', 'done', "
                             "'text', :raw, :raw, now())"),
                         {"id": run_id, "v": version_id, "raw": RAW})
            conn.execute(sql("INSERT INTO run_steps (id, run_id, block_id, status, output_preview, "
                             "error) VALUES (:id, :run, 'in', 'done', :raw, :raw)"),
                         {"id": uuid.uuid4(), "run": run_id, "raw": RAW})
            conn.execute(sql("INSERT INTO run_outputs (run_id, block_id, content) "
                             "VALUES (:run, 'out', :raw)"), {"run": run_id, "raw": RAW})
    finally:
        command.upgrade(config, "head")
        engine.dispose()
    async with db() as session:
        assert await find_raw_pii(session, NEEDLES) == []
        run = (await session.scalars(select(Run).where(Run.id == run_id))).one()
    assert "[身分證字號_1]" in run.input_ref

"""個資原文不得寫進資料庫（設計文件 9.4）。"""

import hashlib
import json
import os
import uuid

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy import text as sql

from catalyflow.config import get_settings
from catalyflow.db.models import Run
from catalyflow.db.models import TestCase as SavedTestCase
from catalyflow.db.models import TestSet as SavedTestSet
from catalyflow.engine.run import SegmentResult
from catalyflow.runner import rawstore
from catalyflow.runner.pipeline import execute_run
from catalyflow.testing.testsets import test_set_directory as dataset_directory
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


async def test_uploaded_filename_with_pii_is_not_stored(client, queue, db):
    from tests.specs import parse_then_safety_spec

    flow = (await client.post(
        "/api/flows", json={"name": "f", "spec": parse_then_safety_spec()})).json()
    files = {"files": ("王小明 0912345678 A123456789.pdf", b"%PDF-1.4 x", "application/pdf")}
    response = await client.post(f"/api/flows/{flow['id']}/runs", files=files)
    assert response.status_code == 201, response.text
    run_id = uuid.UUID(response.json()["run_ids"][0])
    async with db() as session:
        run = await session.get(Run, run_id)
        assert await find_raw_pii(session, NEEDLES) == []
    assert run.input_ref.endswith("王小明 [手機號碼_1] [身分證字號_1].pdf")
    assert os.path.isfile(run.input_ref)
    listed = (await client.get("/api/runs")).text
    assert all(needle not in listed for needle in NEEDLES)


async def test_approval_instructions_and_force_reason_are_masked(client, queue, db, monkeypatch):
    from catalyflow.db.models import Approval, VersionPromotion
    from catalyflow.runner import confidence
    from tests.api.test_approvals import approval_spec, paused_run
    from tests.test_promotion import add_comparison, add_test_set, promote

    async def low(*args, **kwargs):
        return 10

    monkeypatch.setattr(confidence, "score_confidence", low)
    spec = approval_spec(instructions="有問題請打 0912345678 找 A123456789")
    run_id, _ = await paused_run(client, spec)
    flow_id = (await client.get("/api/flows")).json()[0]["id"]
    await client.put(f"/api/flows/{flow_id}", json={"spec": spec})
    test_set = await add_test_set(db, uuid.UUID(flow_id))
    await add_comparison(db, uuid.UUID(flow_id), test_set, 1, 2, acc_b=0.5)
    response = await promote(client, flow_id, 2, reason="客戶 A123456789 急件，電話 0912345678")
    assert response.status_code == 200, response.text
    async with db() as session:
        # 流程定義是作者寫的設定（模型要照原文執行），只有複製到審核與上線紀錄的部分要遮罩
        assert await find_raw_pii(session, NEEDLES) == ["flow_versions.spec"]
        approval = (await session.scalars(select(Approval))).one()
        promotion = (await session.scalars(
            select(VersionPromotion).where(VersionPromotion.reason.is_not(None)))).one()
    assert approval.instructions == "有問題請打 [手機號碼_1] 找 [身分證字號_1]"
    assert promotion.reason == "客戶 [身分證字號_1] 急件，電話 [手機號碼_1]"


async def test_migration_masks_existing_test_cases(client, db):
    flow = await client.post("/api/flows", json={"name": "測試流程", "spec": echo_spec()})
    flow_id = uuid.UUID(flow.json()["id"])
    async with db() as session:
        text_set = SavedTestSet(flow_id=flow_id, name="文字案例", input_kind="text")
        file_set = SavedTestSet(flow_id=flow_id, name="附件案例", input_kind="file")
        session.add_all([text_set, file_set])
        await session.flush()
        session.add_all([
            SavedTestCase(test_set_id=text_set.id, position=1, input_text=RAW, expected=RAW),
            SavedTestCase(test_set_id=file_set.id, position=1, input_file="02-2345-6789.txt"),
        ])
        await session.commit()
    filename = "02-2345-6789.txt"
    directory = dataset_directory(file_set.id)
    directory.mkdir(parents=True)
    legacy_attachment = directory / (hashlib.sha256(filename.encode()).hexdigest() + ".txt")
    legacy_attachment.write_bytes(b"document")
    legacy_attachment.chmod(0o644)
    config = Config(os.path.join(os.path.dirname(os.path.dirname(__file__)), "alembic.ini"))
    config.attributes["database_url"] = get_settings().sync_database_url
    command.downgrade(config, "0008")
    command.upgrade(config, "head")
    async with db() as session:
        assert await find_raw_pii(session, [*NEEDLES, "02-2345-6789"]) == []
        cases = {case.test_set_id: case for case in await session.scalars(select(SavedTestCase))}
        assert cases[text_set.id].expected == "我的身分證 [身分證字號_1]，電話 [手機號碼_1]"
        assert cases[text_set.id].input_text == cases[text_set.id].expected
        assert cases[file_set.id].input_file == "[電話_1].txt"
        assert cases[file_set.id].attachment_name == legacy_attachment.name
        assert legacy_attachment.stat().st_mode & 0o777 == 0o600


async def test_migration_masks_legacy_upload_filenames(client, db):
    flow = await client.post("/api/flows", json={"name": "舊流程", "spec": echo_spec()})
    flow_id = uuid.UUID(flow.json()["id"])
    run_id = uuid.uuid4()
    legacy = get_settings().data_dir.resolve() / "uploads" / str(run_id) / "王小明 0912345678.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"%PDF-1.4 x")
    async with db() as session:
        from catalyflow.db.models import FlowVersion

        version_id = (await session.scalars(
            select(FlowVersion.id).where(FlowVersion.flow_id == flow_id))).one()
        session.add(Run(id=run_id, flow_version_id=version_id, trigger="manual", status="done",
                        input_kind="file", input_ref=str(legacy)))
        await session.commit()
    config = Config(os.path.join(os.path.dirname(os.path.dirname(__file__)), "alembic.ini"))
    config.attributes["database_url"] = get_settings().sync_database_url
    command.downgrade(config, "0009")
    command.upgrade(config, "head")
    async with db() as session:
        assert await find_raw_pii(session, ["0912345678"]) == []
        run = await session.get(Run, run_id)
    assert run.input_ref == str(legacy.with_name("王小明 [手機號碼_1].pdf"))
    assert os.path.isfile(run.input_ref) and not legacy.exists()


class CallingRunner(FakeRunner):
    """模擬 Agent 把含個資的任務交給工具。"""

    async def __call__(self, seg, input_value, on_event, execute=None):
        from catalyflow.runner.events import CallEvent

        await on_event(CallEvent("ag", "calc", 1, "running", task="身分證 A123456789"))
        await on_event(CallEvent("ag", "calc", 1, "done", task="身分證 A123456789",
                                 result="電話 0912345678", elapsed_ms=7))
        return await super().__call__(seg, input_value, on_event)


async def test_pipeline_persists_calls_masked(client, queue, db):
    from catalyflow.db.models import RunCall
    from tests.specs import text_spec

    flow = (await client.post("/api/flows", json={"name": "f", "spec": text_spec()})).json()
    response = await client.post(f"/api/flows/{flow['id']}/runs", json={"text": "你好"})
    run_id = uuid.UUID(response.json()["run_ids"][0])
    published = Published()
    await execute_run(run_id, runner=CallingRunner(), publish=published)
    async with db() as session:
        assert await find_raw_pii(session, NEEDLES) == []
        [call] = (await session.scalars(select(RunCall))).all()
    summary = (call.caller_block, call.callee_block, call.seq, call.status)
    assert summary == ("ag", "calc", 1, "done")
    assert "[身分證字號_1]" in call.task_preview and call.elapsed_ms == 7
    sent = [m for m in published if m.get("type") == "call"]
    assert [m["status"] for m in sent] == ["running", "done"]
    assert not any("A123456789" in json.dumps(m, ensure_ascii=False) for m in sent)

import asyncio
import json
import subprocess
import uuid
from itertools import count
from pathlib import Path

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select

from catalyflow.db.models import Run, RunOutput, RunStep
from catalyflow.runner import persist, pipeline
from catalyflow.runner.events import StepEvent, StepStatus
from catalyflow.runner.persist import PREVIEW_LIMIT, preview
from catalyflow.runner.pipeline import execute_run
from catalyflow.runner.segment_runner import SegmentResult
from tests.specs import doc_spec, echo_spec, text_spec

REPO = Path(__file__).resolve().parents[3]


class FakeRunner:
    """依段落回傳預先設定的結果，並記錄每段收到的輸入。"""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    async def __call__(self, seg, input_value, on_event, execute=None):
        self.calls.append((seg, input_value))
        blocks = []
        for node in seg.flow["data"]["nodes"]:
            block = node["id"].split("__", 1)[0]
            if not block.startswith("seg") and block not in blocks:
                blocks.append(block)
        for block in blocks:
            await on_event(StepEvent(block, StepStatus.RUNNING))
            await on_event(StepEvent(block, StepStatus.DONE, output=f"{block} 完成", elapsed_ms=5))
        return self.results.get(seg.index) or SegmentResult(
            outputs={b: f"{b} 輸出" for b in seg.output_blocks}
        )


class Published(list):
    async def __call__(self, run_id, message):
        self.append(message)


async def create_text_run(client, queue, spec=None, text="你好"):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": spec or text_spec()})).json()
    response = await client.post(f"/api/flows/{flow['id']}/runs", json={"text": text})
    assert response.status_code == 201, response.text
    return flow, uuid.UUID(response.json()["run_ids"][0])


async def test_text_run_records_steps_and_outputs(client, queue, db):
    _, run_id = await create_text_run(client, queue)
    published = Published()
    await execute_run(run_id, runner=FakeRunner(), publish=published)
    async with db() as session:
        run = await session.get(Run, run_id)
        steps = (await session.scalars(select(RunStep).where(RunStep.run_id == run_id))).all()
        outputs = (await session.scalars(select(RunOutput).where(RunOutput.run_id == run_id))).all()
    assert run.status == "done" and run.started_at and run.finished_at
    assert sorted(s.block_id for s in steps) == ["ag", "in", "out"]
    assert all(s.status == "done" for s in steps)
    assert [(o.block_id, o.content) for o in outputs] == [("out", "out 輸出")]
    assert published[-1] == {"type": "run_end", "status": "done", "error": None}
    assert {"block_id", "status", "output_preview", "error", "elapsed_ms"} <= published[0].keys()


async def redis_events(run_id, runner):
    async with pipeline.redis_client().pubsub() as pubsub:
        await pubsub.subscribe(pipeline.channel(run_id))
        subscribed = await pubsub.get_message(timeout=5)
        assert subscribed["type"] == "subscribe"
        await execute_run(run_id, runner=runner)
        events = []
        async with asyncio.timeout(5):
            async for item in pubsub.listen():
                message = json.loads(item["data"])
                events.append(message)
                if message.get("type") == "run_end":
                    return events


async def test_redis_step_previews_match_persisted_values(client, queue, db, monkeypatch):
    _, run_id = await create_text_run(client, queue, spec=echo_spec())
    previews = count(1)

    def numbered_preview(text):
        return f"{text}（預覽 {next(previews)}）" if text is not None else None

    monkeypatch.setattr(persist, "preview", numbered_preview)
    events = await redis_events(run_id, FakeRunner())
    async with db() as session:
        steps = await session.scalars(select(RunStep).where(RunStep.run_id == run_id))
        stored = {step.block_id: step.output_preview for step in steps}
    published = {
        event["block_id"]: event["output_preview"]
        for event in events
        if "block_id" in event and event["status"] == "done"
    }
    assert published == stored


async def test_redis_run_end_error_matches_persisted_value(client, queue, db, monkeypatch):
    _, run_id = await create_text_run(client, queue, spec=echo_spec())
    mark_run = persist.mark_run

    async def rewrite_error(session, run_id, status, error=None):
        return await mark_run(session, run_id, status, "已處理的錯誤" if error else None)

    monkeypatch.setattr(persist, "mark_run", rewrite_error)
    failure = SegmentResult(failed_block="out", error="原始錯誤")
    events = await redis_events(run_id, FakeRunner({0: failure}))
    async with db() as session:
        run = await session.get(Run, run_id)
        assert run.error == "已處理的錯誤"
    assert events[-1] == {"type": "run_end", "status": "failed", "error": run.error}


class BranchRunner(FakeRunner):
    """模擬條件分支沒走的路線：Agent 的模型節點先建置（開始）卻沒有結束，輸出積木完全沒有事件。"""

    async def __call__(self, seg, input_value, on_event, execute=None):
        await on_event(StepEvent("in", StepStatus.RUNNING))
        await on_event(StepEvent("in", StepStatus.DONE, output="你好", elapsed_ms=1))
        await on_event(StepEvent("ag", StepStatus.RUNNING))
        return SegmentResult()


async def test_blocks_not_reached_in_finished_run_are_skipped(client, queue, db):
    _, run_id = await create_text_run(client, queue)
    published = Published()
    await execute_run(run_id, runner=BranchRunner(), publish=published)
    async with db() as session:
        run = await session.get(Run, run_id)
        steps = (await session.scalars(select(RunStep).where(RunStep.run_id == run_id))).all()
    assert run.status == "done"
    statuses = {s.block_id: s.status for s in steps}
    assert statuses == {"in": "done", "ag": "skipped", "out": "skipped"}
    skipped = [m["block_id"] for m in published if m.get("status") == "skipped"]
    assert sorted(skipped) == ["ag", "out"]
    assert published[-1]["type"] == "run_end"


async def test_second_segment_receives_full_handoff(client, queue, db, tmp_path):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": doc_spec()})).json()
    files = {"files": ("a.pdf", b"%PDF-1.4 x", "application/pdf")}
    run_id = uuid.UUID(
        (await client.post(f"/api/flows/{flow['id']}/runs", files=files)).json()["run_ids"][0]
    )
    handoff = "解析出的長篇文字。" * 7000
    runner = FakeRunner({0: SegmentResult(outputs={"handoff": handoff})})
    await execute_run(run_id, runner=runner, publish=Published())
    assert len(runner.calls) == 2
    assert runner.calls[0][1].endswith("a.pdf")
    assert runner.calls[1][1] == handoff
    async with db() as session:
        steps = (await session.scalars(select(RunStep).where(RunStep.run_id == run_id))).all()
    assert {s.block_id for s in steps} == {"in", "dp", "ag", "out"}


async def test_run_uses_version_it_was_created_with(client, queue, db):
    flow, run_id = await create_text_run(client, queue)
    await client.put(f"/api/flows/{flow['id']}", json={"spec": echo_spec()})
    runner = FakeRunner()
    await execute_run(run_id, runner=runner, publish=Published())
    node_ids = {n["id"] for n in runner.calls[0][0].flow["data"]["nodes"]}
    assert "ag__agent" in node_ids


async def test_failed_segment_marks_run_failed(client, queue, db):
    _, run_id = await create_text_run(client, queue)
    failure = SegmentResult(failed_block="ag", error="模型 breeze2:8b 尚未下載")
    published = Published()
    await execute_run(run_id, runner=FakeRunner({0: failure}), publish=published)
    async with db() as session:
        run = await session.get(Run, run_id)
    assert run.status == "failed" and "breeze2:8b" in run.error
    assert published[-1]["type"] == "run_end" and published[-1]["status"] == "failed"


async def test_unexpected_exception_does_not_escape(client, queue, db):
    _, run_id = await create_text_run(client, queue)

    async def broken(seg, input_value, on_event, execute=None):
        raise RuntimeError("boom")

    await execute_run(run_id, runner=broken, publish=Published())
    async with db() as session:
        run = await session.get(Run, run_id)
    assert run.status == "failed"
    assert run.error == "流程執行失敗：boom。請檢查流程設定與輸入後重試。"


@pytest.mark.parametrize("status", ["done", "failed"])
async def test_terminal_publish_failure_preserves_committed_status(
    client, queue, db, caplog, status
):
    _, run_id = await create_text_run(client, queue, spec=echo_spec())
    attempts = []
    error = "無法執行這個積木，請檢查積木設定。" if status == "failed" else None
    runner = FakeRunner({0: SegmentResult(error=error)})

    async def publish(run_id, message):
        if message.get("type") == "run_end":
            attempts.append(message["status"])
            raise RedisConnectionError("連線中斷")

    await execute_run(run_id, runner=runner, publish=publish)
    async with db() as session:
        run = await session.get(Run, run_id)
        assert (run.status, run.error) == (status, error)
    assert attempts == [status]
    assert "Redis" in caplog.text


async def test_step_publish_failure_still_records_steps_and_outputs(client, queue, db, caplog):
    _, run_id = await create_text_run(client, queue, spec=echo_spec())
    terminal = []

    async def publish(run_id, message):
        if message.get("type") == "run_end":
            terminal.append(message["status"])
        else:
            raise RedisConnectionError("連線中斷")

    await execute_run(run_id, runner=FakeRunner(), publish=publish)
    async with db() as session:
        steps = (await session.scalars(select(RunStep).where(RunStep.run_id == run_id))).all()
        output = await session.get(RunOutput, (run_id, "out"))
        assert {(step.block_id, step.status) for step in steps} == {("in", "done"), ("out", "done")}
        assert output.content == "out 輸出"
    assert terminal == ["done"] and "Redis" in caplog.text


async def test_step_database_failure_marks_run_failed(client, queue, db, monkeypatch):
    _, run_id = await create_text_run(client, queue, spec=echo_spec())

    async def broken(session, run_id, event):
        raise RuntimeError("寫入步驟失敗")

    monkeypatch.setattr(persist, "record_step", broken)
    published = Published()
    await asyncio.wait_for(execute_run(run_id, publish=published), timeout=5)
    async with db() as session:
        run = await session.get(Run, run_id)
        assert run.status == "failed" and "儲存" in run.error
    assert published[-1]["status"] == "failed"


@pytest.mark.parametrize("stage", ["compile_context", "runner"])
async def test_cancelled_run_is_marked_failed_and_reraises(client, queue, db, monkeypatch, stage):
    _, run_id = await create_text_run(client, queue, spec=echo_spec())
    entered = asyncio.Event()

    async def blocked(*args):
        entered.set()
        await asyncio.Event().wait()

    if stage == "compile_context":
        monkeypatch.setattr(pipeline, "compile_context", blocked)
    published = Published()
    task = asyncio.create_task(execute_run(run_id, runner=blocked, publish=published))
    await asyncio.wait_for(entered.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with db() as session:
        run = await session.get(Run, run_id)
        assert run.status == "failed" and run.finished_at
        assert "時間限制" in run.error and "中止" in run.error
    assert published[-1]["status"] == "failed"


def test_preview_marks_truncation():
    text = "字" * (PREVIEW_LIMIT + 500)
    shown = preview(text)
    assert shown.startswith("字" * PREVIEW_LIMIT)
    assert shown.endswith(f"…（已截短，全文 {len(text)} 字）")
    assert preview("短") == "短"


def test_only_persist_writes_run_content():
    for name in ("Run", "RunStep", "RunOutput"):
        found = subprocess.run(
            ["git", "grep", "-lE", rf"(^|[^[:alnum:]_]){name}\(", "--", "backend/catalyflow"],
            cwd=REPO, capture_output=True, text=True, check=False,
        ).stdout.split()
        assert set(found) <= {"backend/catalyflow/db/models.py",
                              "backend/catalyflow/runner/persist.py"}, found

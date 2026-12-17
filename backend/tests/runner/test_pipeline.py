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
from catalyflow.engine.run import SegmentResult
from catalyflow.runner import boundaries, confidence, persist, pipeline
from catalyflow.runner.boundaries import BoundaryOutcome
from catalyflow.runner.events import StepEvent, StepStatus
from catalyflow.runner.persist import PREVIEW_LIMIT, preview
from catalyflow.runner.pipeline import execute_run, resume_run
from tests.specs import (
    branch_approval_spec,
    condition_gate_spec,
    doc_spec,
    echo_spec,
    parse_then_safety_spec,
    text_spec,
)

REPO = Path(__file__).resolve().parents[3]


class FakeRunner:
    """依段落回傳預先設定的結果，並記錄每段收到的輸入。"""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []

    async def __call__(self, seg, input_value, on_event, execute=None):
        self.calls.append((seg, input_value))
        for block in seg.block_ids:
            await on_event(StepEvent(block, StepStatus.RUNNING))
            await on_event(StepEvent(block, StepStatus.DONE, output=f"{block} 完成", elapsed_ms=5))
        return self.results.get(seg.index) or SegmentResult(
            outputs={b: f"{b} 輸出" for b in seg.output_blocks},
            handoffs={e: f"交給 {e} 的內容" for e in seg.exits if e not in seg.passthrough},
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
    runner = FakeRunner({0: SegmentResult(handoffs={"dp": handoff})})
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
    assert "ag" in runner.calls[0][0].block_ids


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


@pytest.mark.parametrize("stage", ["ollama_problem", "runner"])
async def test_cancelled_run_is_marked_failed_and_reraises(client, queue, db, monkeypatch, stage):
    _, run_id = await create_text_run(client, queue, spec=echo_spec())
    entered = asyncio.Event()

    async def blocked(*args):
        entered.set()
        await asyncio.Event().wait()

    if stage == "ollama_problem":
        monkeypatch.setattr(pipeline, "ollama_problem", blocked)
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


async def create_file_run(client, spec):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": spec})).json()
    files = {"files": ("a.pdf", b"%PDF-1.4 x", "application/pdf")}
    response = await client.post(f"/api/flows/{flow['id']}/runs", files=files)
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["run_ids"][0])


async def run_state(db, run_id):
    async with db() as session:
        run = await session.get(Run, run_id)
        steps = (await session.scalars(select(RunStep).where(RunStep.run_id == run_id))).all()
        outputs = (await session.scalars(select(RunOutput).where(RunOutput.run_id == run_id))).all()
    return run, {s.block_id: s.status for s in steps}, {o.block_id: o.content for o in outputs}


async def test_gate_on_a_branch_passes_upstream_text_to_its_segment(
    client, queue, db, monkeypatch
):
    async def confident(task, source, answer, *, generate=None):
        return 100

    monkeypatch.setattr(confidence, "score_confidence", confident)
    run_id = await create_file_run(client, branch_approval_spec())
    answer = "a1 的完整回答。" * 3000
    runner = FakeRunner({1: SegmentResult(outputs={"o2": "o2 輸出"}, handoffs={"ap": answer})})
    await execute_run(run_id, runner=runner, publish=Published())
    assert [call[0].index for call in runner.calls] == [0, 1, 2]
    assert runner.calls[1][1] == "交給 dp 的內容"
    assert runner.calls[2][1] == answer
    run, steps, outputs = await run_state(db, run_id)
    assert run.status == "done"
    assert steps["ap"] == "done" and steps["o1"] == "done" and steps["o2"] == "done"
    assert set(outputs) == {"o1", "o2"}


async def test_gate_on_untaken_branch_is_skipped(client, queue, db):
    _, run_id = await create_text_run(client, queue, spec=condition_gate_spec(), text="這是合約")
    runner = FakeRunner({0: SegmentResult(outputs={"o2": "o2 輸出"})})
    await execute_run(run_id, runner=runner, publish=Published())
    assert len(runner.calls) == 1
    run, steps, _ = await run_state(db, run_id)
    assert run.status == "done"
    assert steps["ap"] == "skipped" and steps["o1"] == "skipped"


async def test_passthrough_gate_forwards_the_entry_text(client, queue, db):
    run_id = await create_file_run(client, parse_then_safety_spec())
    runner = FakeRunner({0: SegmentResult(handoffs={"dp": "解析出的文字"})})
    await execute_run(run_id, runner=runner, publish=Published())
    assert [call[0].index for call in runner.calls] == [0, 2]
    assert runner.calls[1][1] == "解析出的文字"
    run, steps, _ = await run_state(db, run_id)
    assert run.status == "done" and steps["sf"] == "done"


async def test_blocked_boundary_ends_run_without_running_other_branches(
    client, queue, db, monkeypatch
):
    async def block_everything(run_id, block, text, **context):
        return BoundaryOutcome("block", reason="內容疑似提示注入，已攔下。")

    monkeypatch.setattr(boundaries, "handle_boundary", block_everything)
    run_id = await create_file_run(client, branch_approval_spec())
    published = Published()
    runner = FakeRunner()
    await execute_run(run_id, runner=runner, publish=published)
    assert len(runner.calls) == 1
    run, steps, _ = await run_state(db, run_id)
    assert run.status == "blocked" and run.error == "內容疑似提示注入，已攔下。"
    assert steps["dp"] == "blocked" and steps["a1"] == "skipped"
    assert published[-1] == {"type": "run_end", "status": "blocked",
                             "error": "內容疑似提示注入，已攔下。"}


async def test_blocked_text_input_never_reaches_the_runner(client, queue, db, monkeypatch):
    async def block_input(run_id, text, block_id):
        return BoundaryOutcome("block", reason="攔下")

    monkeypatch.setattr(boundaries, "check_run_input", block_input)
    _, run_id = await create_text_run(client, queue)
    runner = FakeRunner()
    await execute_run(run_id, runner=runner, publish=Published())
    assert runner.calls == []
    run, steps, _ = await run_state(db, run_id)
    assert run.status == "blocked" and steps["in"] == "blocked"


async def test_paused_gate_waits_and_resume_finishes_the_run(client, queue, db, monkeypatch):
    pending = {"count": 0}

    async def pause_approvals(run_id, block, text, **context):
        if block.type == "approval":
            pending["count"] = 1
            return BoundaryOutcome("pause")
        return BoundaryOutcome("continue", text=text)

    async def pending_approvals(session, run_id):
        return pending["count"]

    monkeypatch.setattr(boundaries, "handle_boundary", pause_approvals)
    monkeypatch.setattr(persist, "pending_approvals", pending_approvals)
    run_id = await create_file_run(client, branch_approval_spec())
    published = Published()
    runner = FakeRunner()
    await execute_run(run_id, runner=runner, publish=published)
    assert [call[0].index for call in runner.calls] == [0, 1]
    run, steps, _ = await run_state(db, run_id)
    assert run.status == "awaiting_approval" and run.finished_at is None
    assert steps["ap"] == "awaiting_approval" and "o1" not in steps
    assert published[-1] == {"type": "run_end", "status": "awaiting_approval", "error": None}

    pending["count"] = 0
    await resume_run(run_id, "ap", "核准後的文字", runner=runner, publish=Published())
    assert runner.calls[-1][0].index == 2 and runner.calls[-1][1] == "核准後的文字"
    run, steps, outputs = await run_state(db, run_id)
    assert run.status == "done" and steps["ap"] == "done" and steps["o1"] == "done"
    assert set(outputs) == {"o1", "o2"}


async def test_resume_after_approval_runs_supervisor_with_subagents(client, queue, db, monkeypatch):
    from catalyflow.engine.run import run_segment
    from tests.engine.fakes import FakeChat, context, tool_reply
    from tests.specs import team_spec

    async def pause_approvals(run_id, block, text, **context):
        return BoundaryOutcome("pause") if block.type == "approval" else BoundaryOutcome(
            "continue", text=text)

    pending = {"count": 1}

    async def pending_approvals(session, run_id):
        return pending["count"]

    monkeypatch.setattr(boundaries, "handle_boundary", pause_approvals)
    monkeypatch.setattr(persist, "pending_approvals", pending_approvals)
    chat = FakeChat(tool_reply(("agent_1", {"task": "查"})), "十種", "共有十種")
    fake = context(chat)

    async def runner(seg, text, on_event):
        seg.ctx = fake
        return await run_segment(seg, text, on_event)

    _, run_id = await create_text_run(client, queue, spec=team_spec())
    await execute_run(run_id, runner=runner, publish=Published())
    pending["count"] = 0
    await resume_run(run_id, "ap", "核准的問題", runner=runner, publish=Published())
    run, steps, outputs = await run_state(db, run_id)
    assert run.status == "done", run.error
    assert steps["sup"] == "done" and steps["res"] == "done" and steps["wri"] == "skipped"
    assert outputs == {"out": "共有十種"}
    async with db() as session:
        rows = (await session.scalars(select(RunStep).where(RunStep.run_id == run_id))).all()
    assert sorted(s.block_id for s in rows) == ["ap", "in", "out", "res", "sup", "wri"]

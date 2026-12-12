import subprocess
import uuid
from pathlib import Path

from sqlalchemy import select

from catalyflow.db.models import Run, RunOutput, RunStep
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
    assert run.status == "failed" and "boom" in run.error


def test_preview_marks_truncation():
    text = "字" * (PREVIEW_LIMIT + 500)
    shown = preview(text)
    assert shown.startswith("字" * PREVIEW_LIMIT)
    assert shown.endswith(f"…（已截短，全文 {len(text)} 字）")
    assert preview("短") == "短"


def test_only_persist_writes_run_content():
    for name in ("Run(", "RunStep(", "RunOutput("):
        found = subprocess.run(
            ["git", "grep", "-l", name, "--", "backend/catalyflow"],
            cwd=REPO, capture_output=True, text=True, check=False,
        ).stdout.split()
        assert set(found) <= {"backend/catalyflow/db/models.py",
                              "backend/catalyflow/runner/persist.py"}, found

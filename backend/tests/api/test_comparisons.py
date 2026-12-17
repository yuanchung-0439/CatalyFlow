import asyncio
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from catalyflow import worker
from catalyflow.db.models import FlowVersion, Run
from catalyflow.runner import rawstore
from catalyflow.runner.events import StepEvent, StepStatus
from catalyflow.runner.segment_runner import SegmentResult
from catalyflow.testing.testsets import test_set_directory as dataset_directory
from tests.pii_scan import find_raw_pii
from tests.specs import doc_spec, echo_spec


async def two_versions(client, spec=None):
    spec = spec or echo_spec()
    flow = await client.post("/api/flows", json={"name": "比較流程", "spec": spec})
    assert flow.status_code == 201, flow.text
    flow_id = flow.json()["id"]
    updated = await client.put(f"/api/flows/{flow_id}", json={"spec": spec})
    assert updated.json()["version"] == 2
    return flow_id


async def upload(client, flow_id, cases, files=()):
    response = await client.post(
        f"/api/flows/{flow_id}/test-sets",
        data={"name": "測試集"},
        files=[("cases", ("cases.json", json.dumps(cases))), *files],
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def start_comparison(client, flow_id, test_set_id, **fields):
    return await client.post(
        f"/api/flows/{flow_id}/comparisons",
        json={"test_set_id": test_set_id, "version_a": 1, "version_b": 2,
              "scoring": {"mode": "exact"}, **fields},
    )


async def execute_comparison_runs(db, queue, monkeypatch, run_case):
    from catalyflow.testing import compare

    monkeypatch.setattr(compare, "get_queue", lambda: queue)
    execute_jobs = queue.jobs.copy()
    queue.jobs.clear()
    for job, raw_id in execute_jobs:
        assert job == "execute_run"
        run_id = uuid.UUID(raw_id)
        async with db() as session:
            run, version = (await session.execute(
                select(Run, FlowVersion.number).join(FlowVersion).where(Run.id == run_id)
            )).one()
            assert run.trigger == "test"

        async def runner(segment, text, on_event, version=version):
            result = run_case(version, text)
            if isinstance(result, SegmentResult):
                return result
            if segment.exits:
                return SegmentResult(handoffs=dict.fromkeys(segment.exits, result))
            await on_event(StepEvent("out", StepStatus.DONE, output=result, elapsed_ms=5))
            return SegmentResult(outputs={"out": result})

        monkeypatch.setattr(worker, "run_segment", runner)
        await worker.execute_run_job({}, raw_id)
        assert await rawstore.get_input(run_id) is None
    assert len(queue.jobs) == len(execute_jobs)
    assert all(job == "score_comparison_item" for job, _ in queue.jobs)


async def score_jobs(queue):
    from catalyflow.worker import score_comparison_item_job

    await asyncio.gather(*(score_comparison_item_job({}, item) for _, item in queue.jobs * 2))
    await score_comparison_item_job({}, queue.jobs[0][1])


@pytest.mark.parametrize("failed_run", [False, True])
async def test_comparison_scores_and_flags_regressions(client, db, queue, monkeypatch, failed_run):
    flow_id = await two_versions(client)
    test_set_id = await upload(client, flow_id, [
        {"input": "甲", "expected": "甲"}, {"input": "乙", "expected": "乙"},
        {"input": "丙", "expected": " \t "},
    ])
    response = await start_comparison(client, flow_id, test_set_id)
    assert response.status_code == 201, response.text
    comparison_id = response.json()["id"]
    detail_url = f"/api/comparisons/{comparison_id}"
    pending = (await client.get(detail_url)).json()
    assert pending["status"] == "running" and pending["summary"] is None
    assert pending["progress"] == {"finished": 0, "scored": 0, "total": 6}
    assert len(queue.jobs) == 6

    def run_case(version, text):
        if version == 2 and text == "乙":
            if failed_run:
                return SegmentResult(failed_block="out", error="輸出失敗，請重試。")
            return "錯誤答案"
        return text

    await execute_comparison_runs(db, queue, monkeypatch, run_case)
    # 評分工作排在所有執行之後；這段期間進度要看得出執行已經完成
    executed = (await client.get(detail_url)).json()
    # 預期答案空白的 2 筆不必等評分
    assert executed["progress"] == {"finished": 6, "scored": 2, "total": 6}
    await score_jobs(queue)
    detail = (await client.get(detail_url)).json()
    assert detail["status"] == "done" and detail["finished_at"]
    assert detail["output_block_id"] == "out"
    assert detail["progress"] == {"finished": 6, "scored": 6, "total": 6}
    summary = detail["summary"]
    for side, accuracy, passed in [("a", 1, 2), ("b", 0.5, 1)]:
        assert summary[side]["accuracy"] == accuracy
        assert summary[side]["passed"] == passed
        assert summary[side]["scored"] == (1 if side == "b" and failed_run else 2)
        assert summary[side]["avg_ms"] >= 0
    assert summary["regressions"] == 1 and summary["improvements"] == 0
    assert summary["a"]["unscorable"] == summary["b"]["unscorable"] == 1
    assert summary["a"]["execution_failed"] == 0
    assert summary["b"]["execution_failed"] == int(failed_run)
    good, worse, without_expected = detail["items"]
    assert [row["case"]["input_text"] for row in detail["items"]] == ["甲", "乙", "丙"]
    assert good["a"]["output"] == "甲" and good["a"]["elapsed_ms"] is not None
    assert not good["regression"] and worse["regression"] and not without_expected["regression"]
    assert worse["a"]["passed"] is True and worse["b"]["passed"] is False
    assert worse["b"]["status"] == ("failed" if failed_run else "done")
    assert worse["b"]["assessment"] == ("execution_failed" if failed_run else "scored")
    assert without_expected["b"]["passed"] is None
    assert without_expected["b"]["assessment"] == "unscorable"
    listed = (await client.get(f"/api/flows/{flow_id}/comparisons")).json()
    assert [entry["id"] for entry in listed] == [comparison_id]
    assert listed[0]["summary"] == summary
    assert (await client.delete(f"/api/test-sets/{test_set_id}")).status_code == 409


@pytest.mark.parametrize("file_input", [False, True])
async def test_comparison_never_persists_raw_execution_pii(
    client, db, queue, monkeypatch, file_input,
):
    pii = ["A123456789", "0912-345-678", "testing@example.com"]
    original = " ".join(pii)
    masked = "[身分證字號_1] [手機號碼_1] [Email_1]"
    if file_input:
        from catalyflow.runner import pipeline

        async def no_model_problem(spec):
            return None

        monkeypatch.setattr(pipeline, "ollama_problem", no_model_problem)
        flow_id = await two_versions(client, doc_spec())
        filename = "02-2345-6789.txt"
        pii.append("02-2345-6789")
        test_set_id = await upload(client, flow_id, [{"input": filename, "expected": original}],
                                   [("files", (filename, b"document"))])

        def run_case(version, path):
            if path != original:
                assert Path(path).read_bytes() == b"document"
            return original

    else:
        flow_id = await two_versions(client)
        test_set_id = await upload(client, flow_id, [{"input": original, "expected": original}])

        def run_case(version, text):
            assert text == original
            return text

    response = await start_comparison(client, flow_id, test_set_id)
    assert response.status_code == 201, response.text
    await execute_comparison_runs(db, queue, monkeypatch, run_case)
    await score_jobs(queue)
    detail_response = await client.get(f"/api/comparisons/{response.json()['id']}")
    detail = detail_response.json()
    assert detail["status"] == "done" and detail["summary"]["a"]["accuracy"] == 1
    async with db() as session:
        assert await find_raw_pii(session, pii) == []
    dataset = await client.get(f"/api/test-sets/{test_set_id}")
    [case] = dataset.json()["cases"]
    [row] = detail["items"]
    assert row["case"] == case and row["a"]["output"] == masked
    assert case["expected"] == masked
    assert (case["input_file"] if file_input else case["input_text"]) == (
        "[電話_1].txt" if file_input else masked
    )
    for value in pii:
        assert value not in detail_response.text and value not in dataset.text
    directory = dataset_directory(uuid.UUID(test_set_id))
    for path in directory.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600
        assert all(value not in path.name for value in pii)


@pytest.mark.parametrize(("mode", "prefix"), [("exact", ""), ("contains", "地址：")])
async def test_comparison_scores_original_email_and_deletes_it(
    client, db, queue, monkeypatch, mode, prefix,
):
    flow_id = await two_versions(client)
    expected = "a@example.com"
    test_set_id = await upload(client, flow_id, [{"input": "聯絡方式", "expected": expected}])
    response = await start_comparison(client, flow_id, test_set_id, scoring={"mode": mode})
    assert response.status_code == 201, response.text
    run_ids = [uuid.UUID(raw_id) for _, raw_id in queue.jobs]
    await execute_comparison_runs(
        db, queue, monkeypatch,
        lambda version, text: prefix + (expected if version == 1 else "b@example.com"),
    )
    for run_id in run_ids:
        assert await rawstore.redis_client().ttl(rawstore.comparison_output_key(run_id)) > 0
    await score_jobs(queue)
    detail = (await client.get(f"/api/comparisons/{response.json()['id']}")).json()
    [row] = detail["items"]
    assert row["a"]["passed"] is True and row["b"]["passed"] is False
    assert row["a"]["output"] == row["b"]["output"] == prefix + "[Email_1]"
    assert detail["summary"]["regressions"] == 1
    for run_id in run_ids:
        assert not await rawstore.redis_client().exists(rawstore.comparison_output_key(run_id))


async def test_comparison_settles_unqueued_runs_after_queue_failure(client, db, queue, monkeypatch):
    flow_id = await two_versions(client)
    test_set_id = await upload(client, flow_id, [{"input": "甲", "expected": "甲"}])
    enqueue = queue.enqueue

    async def enqueue_one_run(job, item):
        if job == "execute_run" and queue.jobs:
            raise ConnectionError
        await enqueue(job, item)

    monkeypatch.setattr(queue, "enqueue", enqueue_one_run)
    response = await start_comparison(client, flow_id, test_set_id)
    assert response.status_code == 503, response.text
    [comparison] = (await client.get(f"/api/flows/{flow_id}/comparisons")).json()
    detail_url = f"/api/comparisons/{comparison['id']}"
    detail = (await client.get(detail_url)).json()
    assert detail["progress"] == {"finished": 1, "scored": 1, "total": 2}
    [row] = detail["items"]
    assert row["b"]["status"] == "failed" and row["b"]["passed"] is False
    assert await rawstore.get_input(uuid.UUID(row["b"]["run_id"])) is None
    await execute_comparison_runs(db, queue, monkeypatch, lambda version, text: text)
    await score_jobs(queue)
    detail = (await client.get(detail_url)).json()
    assert detail["status"] == "done" and detail["summary"]["regressions"] == 1


async def test_comparison_judge_counts_improvements(client, db, queue, monkeypatch):
    from catalyflow.testing import scoring

    def judge(output, expected, *, question, model):
        assert question == "請聯絡 sender@example.com"
        assert expected == "請留下 testing@example.com"
        assert model == "評審模型:測試"
        return "是，符合" if output == "請提供 testing@example.com" else "否"

    monkeypatch.setattr(scoring, "judge_answer", judge)
    flow_id = await two_versions(client)
    test_set_id = await upload(client, flow_id, [
        {"input": "請聯絡 sender@example.com", "expected": "請留下 testing@example.com"},
    ])
    response = await start_comparison(
        client, flow_id, test_set_id, scoring={"mode": "judge", "judge_model": "評審模型:測試"},
    )
    assert response.status_code == 201, response.text
    def run_case(version, text):
        return "請提供 testing@example.com" if version == 2 else "錯誤答案"

    await execute_comparison_runs(db, queue, monkeypatch, run_case)
    await score_jobs(queue)
    detail = (await client.get(f"/api/comparisons/{response.json()['id']}")).json()
    assert detail["summary"]["improvements"] == 1 and detail["summary"]["regressions"] == 0
    [row] = detail["items"]
    assert row["a"]["passed"] is False and row["b"]["passed"] is True


async def assert_incomplete_promotion(client, flow_id, reason):
    url = f"/api/flows/{flow_id}/versions/2"
    result = (await client.get(f"{url}/promotion-check")).json()
    assert not result["allowed"] and result["code"] == "incomplete"
    assert reason in result["message"] and "重新比較" in result["message"]
    response = await client.post(f"{url}/promote", json={"force_reason": "先上線觀察"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "incomplete"
    assert (await client.get(f"/api/flows/{flow_id}")).json()["live_version"] == 1


@pytest.mark.parametrize("invalid_reply", [False, True])
async def test_judge_failure_blocks_promotion(client, db, queue, monkeypatch, invalid_reply):
    from catalyflow.testing import scoring

    def unavailable(*args, **kwargs):
        if invalid_reply:
            return "無法判斷"
        raise ConnectionError

    monkeypatch.setattr(scoring, "judge_answer", unavailable)
    flow_id = await two_versions(client)
    test_set_id = await upload(client, flow_id, [{"input": "甲", "expected": "甲"}])
    response = await start_comparison(client, flow_id, test_set_id, scoring={"mode": "judge"})
    assert response.status_code == 201, response.text
    await execute_comparison_runs(db, queue, monkeypatch, lambda version, text: text)
    await score_jobs(queue)
    await assert_incomplete_promotion(client, flow_id, "Ollama")
    detail = (await client.get(f"/api/comparisons/{response.json()['id']}")).json()
    assert detail["status"] == "done"
    [row] = detail["items"]
    for side in ("a", "b"):
        assert detail["summary"][side]["unscorable"] == 1
        assert row[side]["assessment"] == "unscorable" and row[side]["passed"] is None


async def test_execution_failure_without_expected_blocks_promotion(client, db, queue, monkeypatch):
    flow_id = await two_versions(client)
    test_set_id = await upload(client, flow_id, [{"input": "甲"}])
    response = await start_comparison(client, flow_id, test_set_id)
    assert response.status_code == 201, response.text

    def run_case(version, text):
        if version == 2:
            return SegmentResult(failed_block="out", error="輸出失敗，請重試。")
        return text

    await execute_comparison_runs(db, queue, monkeypatch, run_case)
    await score_jobs(queue)
    await assert_incomplete_promotion(client, flow_id, "執行失敗")
    detail = (await client.get(f"/api/comparisons/{response.json()['id']}")).json()
    [row] = detail["items"]
    assert detail["summary"]["a"]["unscorable"] == 1
    assert detail["summary"]["b"]["execution_failed"] == 1
    assert row["b"]["assessment"] == "execution_failed"


async def test_expired_original_output_blocks_promotion(client, db, queue, monkeypatch):
    flow_id = await two_versions(client)
    test_set_id = await upload(client, flow_id, [
        {"input": "a@example.com", "expected": "a@example.com"},
    ])
    response = await start_comparison(client, flow_id, test_set_id)
    assert response.status_code == 201, response.text
    candidate_run_id = uuid.UUID(queue.jobs[1][1])
    await execute_comparison_runs(db, queue, monkeypatch, lambda version, text: text)
    assert await rawstore.redis_client().delete(rawstore.comparison_output_key(candidate_run_id))
    await score_jobs(queue)
    await assert_incomplete_promotion(client, flow_id, "原文")
    detail = (await client.get(f"/api/comparisons/{response.json()['id']}")).json()
    [row] = detail["items"]
    assert row["a"]["passed"] is True and row["b"]["passed"] is None
    assert row["b"]["output"] == "[Email_1]" and row["b"]["assessment"] == "unscorable"
    assert detail["summary"]["regressions"] == 0


async def test_execution_failures_with_expected_block_promotion(client, db, queue, monkeypatch):
    # Ollama 在比較期間斷線：兩版都 0%、沒有退步，但沒有任何有效證據，不能據此上線
    flow_id = await two_versions(client)
    test_set_id = await upload(client, flow_id, [{"input": "甲", "expected": "甲"}])
    response = await start_comparison(client, flow_id, test_set_id)
    assert response.status_code == 201, response.text

    def run_case(version, text):
        return SegmentResult(failed_block="out", error="無法連線到 Ollama。")

    await execute_comparison_runs(db, queue, monkeypatch, run_case)
    await score_jobs(queue)
    detail = (await client.get(f"/api/comparisons/{response.json()['id']}")).json()
    assert detail["summary"]["regressions"] == 0
    summary = detail["summary"]
    assert summary["a"]["execution_errors"] == summary["b"]["execution_errors"] == 1
    await assert_incomplete_promotion(client, flow_id, "執行失敗")

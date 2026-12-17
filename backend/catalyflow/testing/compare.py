import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from functools import partial
from statistics import mean
from typing import Literal

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.compiler.compile import CompiledSegment
from catalyflow.db.models import (
    Comparison,
    ComparisonItem,
    FlowVersion,
    Run,
    RunOutput,
    TestCase,
    TestSet,
)
from catalyflow.db.session import session_factory
from catalyflow.engine.constants import JUDGE_MODEL
from catalyflow.queue import JobQueue, get_queue
from catalyflow.runner import persist, rawstore
from catalyflow.runner.segment_runner import OnEvent, SegmentResult
from catalyflow.safety.pii import PII_TOKEN
from catalyflow.testing import scoring, testsets

logger = logging.getLogger(__name__)
QUEUE_ERROR = "無法將測試排入執行佇列，請確認 Redis 正在執行後重新比較。"
SegmentRunner = Callable[[CompiledSegment, str, OnEvent], Awaitable[SegmentResult]]
Assessment = Literal["pending", "scored", "unscorable", "execution_failed"]


class ComparisonUnavailable(Exception):
    pass


async def purge_inputs(run_ids: Sequence[uuid.UUID]) -> None:
    for run_id in run_ids:
        try:
            await rawstore.purge(run_id)
        except Exception as exc:
            logger.warning("無法刪除測試執行 %s 暫存的原文（%s）", run_id, type(exc).__name__)


async def create_comparison(
    session: AsyncSession, queue: JobQueue, test_set: TestSet,
    version_a: FlowVersion, version_b: FlowVersion, output_block_id: str, settings: dict[str, str],
) -> Comparison:
    cases = await testsets.load_cases(session, test_set.id)
    try:
        originals = await asyncio.to_thread(testsets.load_originals, test_set.id)
    except (OSError, ValueError) as exc:
        raise ComparisonUnavailable(
            "無法讀取這份測試集的原始案例，請確認儲存空間或重新上傳測試集。"
        ) from exc
    comparison = Comparison(
        id=uuid.uuid4(), flow_id=test_set.flow_id, test_set_id=test_set.id,
        version_a=version_a.number, version_b=version_b.number, output_block_id=output_block_id,
        scoring=settings,
    )
    persist.write_comparison(session, comparison)

    items = []
    staged: list[uuid.UUID] = []
    try:
        for case in cases:
            if case.input_file is not None:
                if case.attachment_name is None:
                    raise ComparisonUnavailable("找不到測試案例的附件，請重新上傳測試集及附件。")
                input_ref = str(testsets.test_set_directory(test_set.id) / case.attachment_name)
            else:
                input_ref = (
                    originals[case.position - 1].input if originals else case.input_text or ""
                )
            for version in (version_a, version_b):
                run = persist.create_run(
                    session, flow_version_id=version.id, input_kind=test_set.input_kind,
                    input_ref=input_ref, trigger="test",
                )
                items.append(ComparisonItem(
                    comparison_id=comparison.id, case_id=case.id, version=version.number,
                    run_id=run.id,
                ))
                if case.input_text is not None:
                    staged.append(run.id)
                    try:
                        await rawstore.put_input(run.id, input_ref)
                    except Exception as exc:
                        raise ComparisonUnavailable(
                            "無法暫存測試輸入，請確認 Redis 正在執行後重新比較。"
                        ) from exc
        # 先寫入比較與執行，評分項目才能引用這兩張表。
        await session.flush()
        for item in items:
            persist.write_comparison_item(session, item)
        await session.commit()
    except (Exception, asyncio.CancelledError):
        await session.rollback()
        await purge_inputs(staged)
        raise

    runs = [item.run_id for item in items]
    for index, run_id in enumerate(runs):
        try:
            await queue.enqueue("execute_run", str(run_id))
        except Exception as exc:
            logger.warning("無法將測試執行 %s 排入佇列（%s）", run_id, type(exc).__name__)
            await settle_unqueued(session, comparison.id, runs[index:])
            raise ComparisonUnavailable(QUEUE_ERROR) from exc
    return comparison


async def settle_unqueued(
    session: AsyncSession, comparison_id: uuid.UUID, run_ids: list[uuid.UUID],
) -> None:
    await persist.fail_queued_runs(session, run_ids, QUEUE_ERROR)
    failed = list((await session.execute(
        select(ComparisonItem, TestCase.expected)
        .join(Run, Run.id == ComparisonItem.run_id)
        .join(TestCase, TestCase.id == ComparisonItem.case_id)
        .where(ComparisonItem.run_id.in_(run_ids), Run.status == "failed",
               ComparisonItem.passed.is_(None))
        .with_for_update(of=ComparisonItem)
    )).all())
    for item, expected in failed:
        persist.write_comparison_item(session, item, passed=False, scored=expected is not None)
    await session.flush()
    comparison = await session.get(Comparison, comparison_id, with_for_update=True)
    assert comparison is not None
    await finish_if_scored(session, comparison)
    await session.commit()
    await purge_inputs([item.run_id for item, _ in failed])


async def comparison_runner(run_id: uuid.UUID, runner: SegmentRunner) -> SegmentRunner:
    """在積木輸出寫入資料庫前，暫存指定輸出的原文供評分使用。"""
    async with session_factory()() as session:
        output_id = await session.scalar(
            select(Comparison.output_block_id)
            .join(ComparisonItem, ComparisonItem.comparison_id == Comparison.id)
            .join(Run, Run.id == ComparisonItem.run_id)
            .join(TestCase, TestCase.id == ComparisonItem.case_id)
            .where(
                Run.id == run_id, Run.trigger == "test", Comparison.status == "running",
                TestCase.expected.is_not(None),
            )
        )
    if output_id is None:
        return runner

    async def run_and_capture(
        segment: CompiledSegment, text: str, on_event: OnEvent,
    ) -> SegmentResult:
        result = await runner(segment, text, on_event)
        output = result.outputs.get(output_id)
        if output is not None:
            try:
                await rawstore.put_comparison_output(run_id, output)
            except Exception as exc:
                logger.warning("無法暫存測試執行 %s 的原始輸出（%s）", run_id, type(exc).__name__)
        return result

    return run_and_capture


async def on_run_finished(run_id: uuid.UUID) -> None:
    try:
        async with session_factory()() as session:
            item_id = await session.scalar(
                select(ComparisonItem.id).where(ComparisonItem.run_id == run_id)
            )
        if item_id is None:
            return
        try:
            await get_queue().enqueue("score_comparison_item", str(item_id))
        except Exception as exc:
            logger.warning(
                "評分項目 %s 無法排入佇列，改為直接評分（%s）", item_id, type(exc).__name__
            )
            await score_comparison_item(item_id)
    except Exception as exc:
        logger.error("無法安排執行 %s 的評分，請確認資料庫與 Redis 連線（%s）", run_id,
                     type(exc).__name__)


def output_join() -> ColumnElement[bool]:
    return and_(RunOutput.run_id == Run.id, RunOutput.block_id == Comparison.output_block_id)


async def score_comparison_item(item_id: uuid.UUID) -> None:
    async with session_factory()() as session:
        row = (await session.execute(
            select(ComparisonItem, Comparison, Run.status, TestCase)
            .join(Comparison, Comparison.id == ComparisonItem.comparison_id)
            .join(Run, Run.id == ComparisonItem.run_id)
            .join(TestCase, TestCase.id == ComparisonItem.case_id)
            .where(ComparisonItem.id == item_id)
            .with_for_update(of=ComparisonItem)
        )).one_or_none()
        if row is None:
            return
        item, comparison, status, case = row
        if item.scored or item.passed is not None or comparison.status == "done":
            return
        if status not in persist.TERMINAL_RUNS:
            return
        output = None
        if case.expected is not None:
            try:
                output = await rawstore.take_comparison_output(item.run_id)
            except Exception as exc:
                logger.warning(
                    "無法讀取測試執行 %s 的原始輸出（%s）", item.run_id, type(exc).__name__,
                )
        passed = await evaluate(comparison, case, output) if status == "done" else False
        # 有預期答案卻無法評分時，保留空的通過結果，並記下評分工作已完成。
        persist.write_comparison_item(
            session, item, passed=passed, scored=case.expected is not None,
        )
        await session.flush()
        locked = await session.get(
            Comparison, comparison.id, with_for_update=True, populate_existing=True,
        )
        assert locked is not None
        await finish_if_scored(session, locked)
        await session.commit()


async def evaluate(
    comparison: Comparison, case: TestCase, output: str | None,
) -> bool | None:
    expected = case.expected
    if output is None or expected is None:
        return None
    question = case.input_text or case.input_file or ""
    try:
        originals = await asyncio.to_thread(testsets.load_originals, case.test_set_id)
        if originals is not None:
            original = originals[case.position - 1]
            question, expected = original.input, original.expected
        elif PII_TOKEN.search(expected) or PII_TOKEN.search(question):
            return None
    except (OSError, ValueError, IndexError, TypeError) as exc:
        logger.warning("無法讀取案例 %s 的原始資料（%s）", case.id, type(exc).__name__)
        return None
    if expected is None:
        return None
    mode = comparison.scoring["mode"]
    if mode != "judge":
        return scoring.score_output(mode, output, expected)
    judge = partial(
        scoring.judge_answer, question=question,
        model=comparison.scoring.get("judge_model", JUDGE_MODEL),
    )
    try:
        return await asyncio.to_thread(scoring.score_output, mode, output, expected, judge=judge)
    except Exception as exc:
        logger.warning("比較 %s 的案例 %s 評審失敗，請確認 Ollama 和評審模型後重新比較（%s）",
                       comparison.id, case.id, type(exc).__name__)
        return None


async def finish_if_scored(session: AsyncSession, comparison: Comparison) -> None:
    """持有比較紀錄的列鎖時，檢查評分進度並結算一次。"""
    if comparison.status == "done":
        return
    pending = await session.scalar(
        select(ComparisonItem.id)
        .join(Run, Run.id == ComparisonItem.run_id)
        .join(TestCase, TestCase.id == ComparisonItem.case_id)
        .where(ComparisonItem.comparison_id == comparison.id, ComparisonItem.passed.is_(None),
               ComparisonItem.scored.is_(False),
               or_(Run.status != "done", TestCase.expected.is_not(None)))
        .limit(1)
    )
    if pending is not None:
        return
    rows = (await session.execute(
        select(ComparisonItem, Run.status, Run.started_at, Run.finished_at)
        .join(Run, Run.id == ComparisonItem.run_id)
        .where(ComparisonItem.comparison_id == comparison.id)
    )).all()
    a = [(item, status, elapsed_ms(start, end)) for item, status, start, end in rows
         if item.version == comparison.version_a]
    b = [(item, status, elapsed_ms(start, end)) for item, status, start, end in rows
         if item.version == comparison.version_b]
    a_by_case = {item.case_id: item.passed for item, _, _ in a if item.scored}
    b_by_case = {item.case_id: item.passed for item, _, _ in b if item.scored}
    scored_cases = a_by_case.keys() & b_by_case.keys()
    regressions = sum(is_regression(a_by_case[case], b_by_case[case]) for case in scored_cases)
    improvements = sum(is_regression(b_by_case[case], a_by_case[case]) for case in scored_cases)
    persist.write_comparison(session, comparison, summary={
        "a": version_stats(a), "b": version_stats(b),
        "regressions": regressions, "improvements": improvements,
    })


def is_regression(a: bool | None, b: bool | None) -> bool:
    return a is True and b is False


def assessment(item: ComparisonItem, run_status: str, *, has_expected: bool) -> Assessment:
    if item.passed is None and not item.scored:
        return "unscorable" if run_status == "done" and not has_expected else "pending"
    if run_status != "done":
        return "execution_failed"
    return "unscorable" if item.passed is None else "scored"


def elapsed_ms(start: datetime | None, end: datetime | None) -> int | None:
    return round((end - start).total_seconds() * 1000) if start and end else None


def version_stats(
    items: list[tuple[ComparisonItem, str, int | None]],
) -> dict[str, int | float]:
    times = [ms for _, _, ms in items if ms is not None]
    scored = sum(status == "done" and item.passed is not None for item, status, _ in items)
    passed = sum(status == "done" and item.passed is True for item, status, _ in items)
    unscorable = sum(status == "done" and item.passed is None for item, status, _ in items)
    failed = sum(status != "done" for _, status, _ in items)
    failed_without_expected = sum(status != "done" and not item.scored for item, status, _ in items)
    # 有預期答案的執行失敗計為不通過，且在摘要中保留獨立的失敗數量。
    denominator = scored + failed - failed_without_expected
    return {
        "accuracy": passed / denominator if denominator else 0,
        "avg_ms": mean(times) if times else 0,
        "passed": passed,
        "scored": scored,
        "unscorable": unscorable,
        "execution_failed": failed,
        "execution_failed_without_expected": failed_without_expected,
        # 執行本身出錯（例如 Ollama 斷線）：不是版本的表現，上線檢查不能把它當成有效結果
        "execution_errors": sum(status == "failed" for _, status, _ in items),
    }


async def load_items(
    session: AsyncSession, comparison_id: uuid.UUID,
) -> list[tuple[Comparison, TestCase, ComparisonItem, Run, str | None]]:
    rows = await session.execute(
        select(Comparison, TestCase, ComparisonItem, Run, RunOutput.content)
        .select_from(TestCase)
        .join(ComparisonItem, ComparisonItem.case_id == TestCase.id)
        .join(Comparison, Comparison.id == ComparisonItem.comparison_id)
        .join(Run, Run.id == ComparisonItem.run_id)
        .outerjoin(RunOutput, output_join())
        .where(ComparisonItem.comparison_id == comparison_id)
        .order_by(TestCase.position)
    )
    return [(comparison, case, item, run, output) for comparison, case, item, run, output in rows]

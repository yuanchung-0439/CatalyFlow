import asyncio
import logging
import uuid
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from statistics import mean

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.compiler.expand import JUDGE_MODEL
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
from catalyflow.queue import JobQueue, get_queue
from catalyflow.runner import persist, rawstore
from catalyflow.testing import scoring, testsets

logger = logging.getLogger(__name__)
QUEUE_ERROR = "無法將測試排入執行佇列，請確認 Redis 正在執行後重新比較。"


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
    comparison = await session.get(Comparison, comparison_id, with_for_update=True)
    assert comparison is not None
    await persist.fail_queued_runs(session, run_ids, QUEUE_ERROR)
    failed = list((await session.execute(
        select(ComparisonItem, TestCase.expected)
        .join(Run, Run.id == ComparisonItem.run_id)
        .join(TestCase, TestCase.id == ComparisonItem.case_id)
        .where(ComparisonItem.run_id.in_(run_ids), Run.status == "failed",
               ComparisonItem.passed.is_(None))
    )).all())
    for item, expected in failed:
        persist.write_comparison_item(session, item, passed=False, scored=expected is not None)
    await session.flush()
    await finish_if_scored(session, comparison)
    await session.commit()
    await purge_inputs([item.run_id for item, _ in failed])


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
    sessions = session_factory()
    async with sessions() as session:
        row = (await session.execute(
            select(ComparisonItem, Comparison, Run.status, TestCase, RunOutput.content)
            .join(Comparison, Comparison.id == ComparisonItem.comparison_id)
            .join(Run, Run.id == ComparisonItem.run_id)
            .join(TestCase, TestCase.id == ComparisonItem.case_id)
            .outerjoin(RunOutput, output_join())
            .where(ComparisonItem.id == item_id)
        )).one_or_none()
    if row is None:
        return
    item, comparison, status, case, output = row
    if item.passed is not None or comparison.status == "done":
        return
    if status not in persist.TERMINAL_RUNS:
        return
    expected = case.expected
    passed: bool | None = False
    if status == "done":
        passed = None if expected is None else await evaluate(comparison, case, output, expected)

    async with sessions() as session:
        locked = await session.get(Comparison, comparison.id, with_for_update=True)
        assert locked is not None
        current = await session.get(ComparisonItem, item_id)
        assert current is not None
        if locked.status == "done" or current.passed is not None:
            return
        if passed is not None:
            persist.write_comparison_item(
                session, current, passed=passed, scored=expected is not None
            )
            await session.flush()
        await finish_if_scored(session, locked)
        await session.commit()


async def evaluate(
    comparison: Comparison, case: TestCase, output: str | None, expected: str,
) -> bool:
    if output is None:
        return False
    mode = comparison.scoring["mode"]
    if mode != "judge":
        return scoring.score_output(mode, output, expected)
    judge = partial(
        scoring.judge_answer, question=case.input_text or case.input_file or "",
        model=comparison.scoring.get("judge_model", JUDGE_MODEL),
    )
    try:
        return await asyncio.to_thread(scoring.score_output, mode, output, expected, judge=judge)
    except Exception as exc:
        logger.warning("比較 %s 的案例 %s 評審失敗，請確認 Ollama 和評審模型後重新比較（%s）",
                       comparison.id, case.id, type(exc).__name__)
        return False


async def finish_if_scored(session: AsyncSession, comparison: Comparison) -> None:
    """持有比較紀錄的列鎖時，檢查評分進度並結算一次。"""
    if comparison.status == "done":
        return
    pending = await session.scalar(
        select(ComparisonItem.id)
        .join(Run, Run.id == ComparisonItem.run_id)
        .join(TestCase, TestCase.id == ComparisonItem.case_id)
        .where(ComparisonItem.comparison_id == comparison.id, ComparisonItem.passed.is_(None),
               or_(Run.status != "done", TestCase.expected.is_not(None)))
        .limit(1)
    )
    if pending is not None:
        return
    rows = (await session.execute(
        select(ComparisonItem, Run.started_at, Run.finished_at)
        .join(Run, Run.id == ComparisonItem.run_id)
        .where(ComparisonItem.comparison_id == comparison.id)
    )).all()
    a = [(item, elapsed_ms(start, end)) for item, start, end in rows
         if item.version == comparison.version_a]
    b = [(item, elapsed_ms(start, end)) for item, start, end in rows
         if item.version == comparison.version_b]
    a_by_case = {item.case_id: item.passed for item, _ in a if item.scored}
    b_by_case = {item.case_id: item.passed for item, _ in b if item.scored}
    scored_cases = a_by_case.keys() & b_by_case.keys()
    regressions = sum(is_regression(a_by_case[case], b_by_case[case]) for case in scored_cases)
    improvements = sum(is_regression(b_by_case[case], a_by_case[case]) for case in scored_cases)
    persist.write_comparison(session, comparison, summary={
        "a": version_stats(a), "b": version_stats(b),
        "regressions": regressions, "improvements": improvements,
    })


def is_regression(a: bool | None, b: bool | None) -> bool:
    return a is True and b is False


def elapsed_ms(start: datetime | None, end: datetime | None) -> int | None:
    return round((end - start).total_seconds() * 1000) if start and end else None


def version_stats(items: list[tuple[ComparisonItem, int | None]]) -> dict[str, int | float]:
    times = [ms for _, ms in items if ms is not None]
    scored = sum(item.scored for item, _ in items)
    passed = sum(item.scored and item.passed is True for item, _ in items)
    return {"accuracy": passed / scored if scored else 0, "avg_ms": mean(times) if times else 0,
            "passed": passed, "scored": scored}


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

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

from redis.asyncio import Redis

from catalyflow.compiler.compile import CompileError, compile_flow
from catalyflow.config import get_settings
from catalyflow.db.models import FlowVersion, Run
from catalyflow.db.queries import compile_context
from catalyflow.db.session import session_factory
from catalyflow.flowspec.model import FlowSpec
from catalyflow.runner import persist
from catalyflow.runner.events import StepEvent
from catalyflow.runner.segment_runner import humanize_error, run_segment

logger = logging.getLogger(__name__)

Publish = Callable[[uuid.UUID, dict[str, Any]], Awaitable[None]]


def channel(run_id: uuid.UUID) -> str:
    return f"run:{run_id}"


@lru_cache
def redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url)


async def redis_publish(run_id: uuid.UUID, message: dict[str, Any]) -> None:
    await redis_client().publish(channel(run_id), json.dumps(message, ensure_ascii=False))


def step_message(event: StepEvent) -> dict[str, Any]:
    return {
        "block_id": event.block_id,
        "status": event.status.value,
        "output_preview": persist.preview(event.output),
        "error": event.error,
        "elapsed_ms": event.elapsed_ms,
    }


async def execute_run(
    run_id: uuid.UUID, *, runner: Any = run_segment, publish: Publish = redis_publish
) -> None:
    """執行一筆紀錄：編譯它綁定的版本，逐段執行，前一段的 handoff 當下一段的輸入。"""
    sessions = session_factory()
    async with sessions() as session:
        run = await session.get(Run, run_id)
        if run is None:
            logger.warning("找不到執行 %s", run_id)
            return
        version = await session.get(FlowVersion, run.flow_version_id)
        assert version is not None
        spec = FlowSpec.model_validate(version.spec)
        input_value = run.input_ref
        ctx = await compile_context(session)
        await persist.mark_run(session, run_id, "running")
        await session.commit()

    async def finish(status: str, error: str | None = None) -> None:
        async with sessions() as session:
            await persist.mark_run(session, run_id, status, error)
            await session.commit()
        await publish(run_id, {"type": "run_end", "status": status, "error": error})

    async def on_event(event: StepEvent) -> None:
        async with sessions() as session:
            await persist.record_step(session, run_id, event)
            await session.commit()
        await publish(run_id, step_message(event))

    try:
        compiled = compile_flow(spec, ctx)
        outputs: dict[str, str] = {}
        current = input_value
        for segment in compiled.segments:
            result = await runner(segment, current, on_event)
            if result.failed_block is not None or result.error:
                await finish("failed", result.error or "執行失敗")
                return
            outputs.update({k: v for k, v in result.outputs.items() if k != "handoff"})
            current = result.outputs.get("handoff", "")
        async with sessions() as session:
            await persist.record_run_result(session, run_id, outputs)
            await session.commit()
        await finish("done")
    except CompileError as exc:
        await finish("failed", f"流程無法編譯：{exc}")
    except Exception as exc:  # noqa: BLE001 - worker 不可因單筆執行而崩潰
        logger.exception("執行 %s 失敗", run_id)
        await finish("failed", humanize_error(exc, ""))

import uuid
from typing import Any

from arq import func

from catalyflow.config import get_settings
from catalyflow.queue import redis_settings
from catalyflow.runner.pipeline import execute_run


async def execute_run_job(ctx: dict[str, Any], run_id: str) -> None:
    await execute_run(uuid.UUID(run_id))


class WorkerSettings:
    functions = [
        func(execute_run_job, name="execute_run"),  # type: ignore[arg-type]
    ]
    redis_settings = redis_settings()
    max_jobs = get_settings().worker_concurrency
    job_timeout = 3600
    max_tries = 1

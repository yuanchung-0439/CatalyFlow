import uuid
from typing import Any

from arq import func

from catalyflow.config import get_settings
from catalyflow.kb.ingest import ingest_document
from catalyflow.queue import redis_settings
from catalyflow.runner.pipeline import execute_run, resume_approved
from catalyflow.testing.compare import score_comparison_item


async def execute_run_job(ctx: dict[str, Any], run_id: str) -> None:
    await execute_run(uuid.UUID(run_id))


async def resume_run_job(ctx: dict[str, Any], run_id: str, block_id: str) -> None:
    await resume_approved(uuid.UUID(run_id), block_id)


async def ingest_document_job(ctx: dict[str, Any], kb_id: str, doc_id: str, path: str) -> int:
    return await ingest_document(uuid.UUID(kb_id), uuid.UUID(doc_id), path)


async def score_comparison_item_job(ctx: dict[str, Any], item_id: str) -> None:
    await score_comparison_item(uuid.UUID(item_id))


class WorkerSettings:
    functions = [
        func(execute_run_job, name="execute_run"),  # type: ignore[arg-type]
        func(ingest_document_job, name="ingest_document"),  # type: ignore[arg-type]
        func(resume_run_job, name="resume_run"),  # type: ignore[arg-type]
        func(score_comparison_item_job, name="score_comparison_item"),  # type: ignore[arg-type]
    ]
    redis_settings = redis_settings()
    max_jobs = get_settings().worker_concurrency
    job_timeout = 3600
    max_tries = 1

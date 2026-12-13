"""執行中需要的原文只暫存在 Redis（有到期時間），不寫進 PostgreSQL（設計文件 9.4）。"""

import json
import uuid
from functools import lru_cache

from redis.asyncio import Redis

from catalyflow.config import get_settings

PREFIX = "catalyflow:raw"


@lru_cache
def redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True)


def input_key(run_id: uuid.UUID) -> str:
    return f"{PREFIX}:{run_id}:input"


def pending_key(run_id: uuid.UUID, gate_id: str) -> str:
    return f"{PREFIX}:{run_id}:gate:{gate_id}"


async def put_input(run_id: uuid.UUID, text: str) -> None:
    seconds = get_settings().raw_input_ttl_hours * 3600
    await redis_client().set(input_key(run_id), text, ex=seconds)


async def get_input(run_id: uuid.UUID) -> str | None:
    value: str | None = await redis_client().get(input_key(run_id))
    return value


def comparison_output_key(run_id: uuid.UUID) -> str:
    return f"{PREFIX}:comparison:{run_id}"


async def put_comparison_output(run_id: uuid.UUID, output: str) -> None:
    seconds = get_settings().raw_input_ttl_hours * 3600
    await redis_client().set(comparison_output_key(run_id), output, ex=seconds)


async def take_comparison_output(run_id: uuid.UUID) -> str | None:
    value: str | None = await redis_client().getdel(comparison_output_key(run_id))
    return value


async def put_pending(
    run_id: uuid.UUID, gate_id: str, text: str, originals: dict[str, str]
) -> None:
    """暫存等待審核的原文，以及遮罩標記對照表（核准後用來換回原文）。"""
    seconds = get_settings().approval_ttl_hours * 3600
    value = json.dumps({"text": text, "originals": originals}, ensure_ascii=False)
    await redis_client().set(pending_key(run_id, gate_id), value, ex=seconds)


async def take_pending(
    run_id: uuid.UUID, gate_id: str
) -> tuple[str, dict[str, str]] | None:
    """取出並刪除暫存的原文與對照表；已過期或已取出時回傳 None。"""
    value: str | None = await redis_client().getdel(pending_key(run_id, gate_id))
    if value is None:
        return None
    data = json.loads(value)
    return data["text"], data["originals"]


async def peek_pending(
    run_id: uuid.UUID, gate_id: str
) -> tuple[str, dict[str, str]] | None:
    """讀取暫存的原文與對照表，但不刪除。"""
    value: str | None = await redis_client().get(pending_key(run_id, gate_id))
    if value is None:
        return None
    data = json.loads(value)
    return data["text"], data["originals"]


async def has_pending(run_id: uuid.UUID, gate_id: str) -> bool:
    return bool(await redis_client().exists(pending_key(run_id, gate_id)))


async def purge(run_id: uuid.UUID) -> None:
    client = redis_client()
    keys = [key async for key in client.scan_iter(match=f"{PREFIX}:{run_id}:*")]
    if keys:
        await client.delete(*keys)

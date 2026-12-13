from functools import lru_cache
from typing import Any, Protocol

from arq import ArqRedis, create_pool
from arq.connections import RedisSettings

from catalyflow.config import get_settings


class JobQueue(Protocol):
    async def enqueue(self, name: str, *args: Any, defer_seconds: int | None = None) -> None: ...


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class ArqQueue:
    def __init__(self) -> None:
        self._pool: ArqRedis | None = None

    async def enqueue(self, name: str, *args: Any, defer_seconds: int | None = None) -> None:
        if self._pool is None:
            self._pool = await create_pool(redis_settings())
        await self._pool.enqueue_job(name, *args, _defer_by=defer_seconds)


@lru_cache
def get_queue() -> JobQueue:
    return ArqQueue()

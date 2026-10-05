"""Redis client (ARCHITECTURE §7)."""

import asyncio
from collections.abc import Awaitable
from typing import cast

from redis.asyncio import Redis

from app.core.config import get_settings

_client: Redis | None = None


def get_redis() -> Redis:
    global _client
    if _client is None:
        _client = Redis.from_url(get_settings().REDIS_URL, decode_responses=True)
    return _client


def as_str(value: bytes | str) -> str:
    """A reply as `str`. The client decodes replies, but redis-py types them as bytes | str."""
    return value.decode() if isinstance(value, bytes) else value


async def reply[T](value: Awaitable[T] | T) -> T:
    """Await a command result. redis-py 5 types some commands as `Awaitable[T] | T`
    (one signature for the sync and asyncio clients); on `redis.asyncio` they are
    always awaitable (A-41)."""
    return await cast(Awaitable[T], value)


async def ping_redis(within_s: float = 1.0) -> bool:
    """True if Redis answers PING within `within_s` seconds (SRS OPS-02)."""
    try:
        async with asyncio.timeout(within_s):
            return bool(await get_redis().ping())
    except Exception:
        return False


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None

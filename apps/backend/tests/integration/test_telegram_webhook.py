"""POST /telegram/webhook (SRS BOT-03, BOT-04; ARCHITECTURE §8.3; A-38)."""

import os
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.jobs import Job
from fastapi import FastAPI
from redis.asyncio import Redis

from app.api.telegram import DEDUP_TTL_S, SECRET_HEADER, dedup_key
from app.core.queue import DEFAULT_QUEUE, get_queue
from app.core.redis import get_redis
from app.main import create_app

URL = "/api/v1/telegram/webhook"


@pytest.fixture
async def queue(redis: Redis) -> AsyncIterator[ArqRedis]:
    pool = await create_pool(
        RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"]), default_queue_name=DEFAULT_QUEUE
    )
    yield pool
    await pool.aclose()


@pytest.fixture
def app(redis: Redis, queue: ArqRedis) -> FastAPI:
    app = create_app()
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_queue] = lambda: queue
    return app


@pytest.fixture
def secret(fake_env: dict[str, str]) -> str:
    return fake_env["TELEGRAM_WEBHOOK_SECRET"]


async def post(app: FastAPI, body: Any, secret: str | None) -> httpx.Response:
    # No Origin header: Telegram sends none, and the route is exempt from the check (A-38).
    headers = {SECRET_HEADER: secret} if secret is not None else {}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        return await client.post(URL, json=body, headers=headers)


def update(update_id: int = 100, chat_type: str = "private") -> dict[str, Any]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 1,
            "date": 1_765_000_000,
            "chat": {"id": 42, "type": chat_type},
            "from": {"id": 42, "is_bot": False},
            "text": "/help",
        },
    }


async def queued(queue: ArqRedis) -> list[str]:
    return [
        j.decode() if isinstance(j, bytes) else j for j in await queue.zrange(DEFAULT_QUEUE, 0, -1)
    ]


async def test_valid_update_is_queued_for_worker_bot(
    app: FastAPI, queue: ArqRedis, secret: str
) -> None:  # BOT-04
    response = await post(app, update(), secret)
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert await queued(queue) == ["tg-update:100"]
    info = await Job("tg-update:100", queue, _queue_name=DEFAULT_QUEUE).info()
    assert info is not None
    assert info.function == "handle_update"
    assert info.args[0]["message"]["from"]["id"] == 42


async def test_missing_secret_is_rejected(app: FastAPI, queue: ArqRedis) -> None:  # BOT-04
    response = await post(app, update(), None)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert await queued(queue) == []


async def test_wrong_secret_is_rejected(
    app: FastAPI, queue: ArqRedis, secret: str
) -> None:  # BOT-04
    response = await post(app, update(), secret + "x")
    assert response.status_code == 403
    assert await queued(queue) == []


async def test_group_and_channel_updates_are_ignored(
    app: FastAPI, queue: ArqRedis, secret: str
) -> None:  # BOT-03
    for i, chat_type in enumerate(("group", "supergroup", "channel")):
        assert (await post(app, update(200 + i, chat_type), secret)).status_code == 200
    channel_post = {
        "update_id": 210,
        "channel_post": {"message_id": 1, "date": 1, "chat": {"id": -5, "type": "channel"}},
    }
    assert (await post(app, channel_post, secret)).status_code == 200
    assert await queued(queue) == []


async def test_duplicate_update_id_is_queued_once(
    app: FastAPI, queue: ArqRedis, redis: Redis, secret: str
) -> None:  # BOT-04
    for _ in range(3):
        assert (await post(app, update(300), secret)).status_code == 200
    assert await queued(queue) == ["tg-update:300"]
    ttl = await redis.ttl(dedup_key(300))
    assert DEDUP_TTL_S - 60 < ttl <= DEDUP_TTL_S


async def test_unreadable_body_gets_200_so_telegram_does_not_retry(
    app: FastAPI, queue: ArqRedis, secret: str
) -> None:  # BOT-04
    assert (await post(app, {"no_update_id": True}, secret)).status_code == 200
    assert (await post(app, [1, 2], secret)).status_code == 200
    assert await queued(queue) == []


async def test_enqueue_failure_frees_the_id_for_telegrams_retry(
    redis: Redis, queue: ArqRedis, secret: str
) -> None:  # BOT-04
    class BrokenQueue:
        async def enqueue_job(self, *_args: Any, **_kwargs: Any) -> None:
            raise ConnectionError("redis down")

    app = create_app()
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_queue] = lambda: BrokenQueue()
    response = await post(app, update(400), secret)
    assert response.status_code == 503
    assert await redis.exists(dedup_key(400)) == 0


async def test_webhook_answers_quickly(app: FastAPI, secret: str) -> None:  # BOT-04: 200 within 1 s
    start = time.perf_counter()
    assert (await post(app, update(500), secret)).status_code == 200
    assert time.perf_counter() - start < 1.0


async def test_webhook_is_not_in_the_public_schema(app: FastAPI) -> None:  # ARCH §12
    assert URL not in app.openapi()["paths"]

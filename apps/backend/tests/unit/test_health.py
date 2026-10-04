import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from app.api import health
from app.core import redis as core_redis
from app.db import engine as db_engine
from app.main import create_app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _pings(monkeypatch: pytest.MonkeyPatch, db: bool, redis: bool) -> None:
    async def fake_db(within_s: float) -> bool:
        return db

    async def fake_redis(within_s: float) -> bool:
        return redis

    monkeypatch.setattr(db_engine, "ping_db", fake_db)
    monkeypatch.setattr(core_redis, "ping_redis", fake_redis)


async def test_health_ok(client: httpx.AsyncClient) -> None:  # OPS-02
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_ready_when_db_and_redis_answer(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:  # OPS-02
    _pings(monkeypatch, db=True, redis=True)
    resp = await client.get("/api/v1/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready"}


@pytest.mark.parametrize(("db", "redis"), [(False, True), (True, False), (False, False)])
async def test_not_ready_when_a_dependency_is_down(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, db: bool, redis: bool
) -> None:  # OPS-02, SRS §4
    _pings(monkeypatch, db=db, redis=redis)
    resp = await client.get("/api/v1/ready")
    assert resp.status_code == 503
    assert resp.json() == {
        "error": {"code": "SERVICE_UNAVAILABLE", "message": "The service is not ready."}
    }


async def test_ready_fails_fast_when_postgres_hangs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:  # OPS-02 (respond within 1 second)
    async def hang() -> None:
        await asyncio.sleep(10)

    class HangingEngine:
        def connect(self) -> "HangingEngine":
            return self

        async def __aenter__(self) -> None:
            await hang()

        async def __aexit__(self, *args: object) -> None:
            return None

    async def fake_redis(within_s: float) -> bool:
        return True

    monkeypatch.setattr(db_engine, "get_engine", lambda: HangingEngine())
    monkeypatch.setattr(core_redis, "ping_redis", fake_redis)
    monkeypatch.setattr(health, "READY_TIMEOUT_S", 0.05)

    loop = asyncio.get_running_loop()
    start = loop.time()
    resp = await client.get("/api/v1/ready")
    assert resp.status_code == 503
    assert loop.time() - start < 1.0


async def test_docs_enabled_in_dev(client: httpx.AsyncClient) -> None:  # SEC-07
    assert (await client.get("/docs")).status_code == 200
    assert (await client.get("/openapi.json")).status_code == 200


@pytest.mark.parametrize("env", ["staging", "production"])
async def test_docs_disabled_outside_dev(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    # SEC-07
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("SENTRY_DSN_API", "https://public@sentry.example.invalid/1")
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await c.get(path)).status_code == 404

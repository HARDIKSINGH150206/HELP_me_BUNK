"""Integration tests against a real Postgres and Redis (ARCHITECTURE §17).

They run only when TEST_DATABASE_URL (and, for Redis, TEST_REDIS_URL) is set
(CI sets both; locally use `make test-integration`). The database name must end
in `_test` and the Redis database must be 15: these tests drop and flush data,
so they must never point at real data.
"""

import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from redis.asyncio import Redis
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.integration.erp_support import admin, ctx, erp_app, sessions  # noqa: F401 (fixtures)

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = url
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL", "")
    if not raw:
        pytest.skip("TEST_DATABASE_URL not set (run `make test-integration`)")
    url = make_url(raw).set(drivername="postgresql+asyncpg")
    if not (url.database or "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must name a database ending in _test")
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated(database_url: str) -> Iterator[str]:
    """The test database at the latest migration."""
    command.upgrade(alembic_config(database_url), "head")
    yield database_url


@pytest.fixture
async def engine(migrated: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated)
    yield engine
    await engine.dispose()


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    """The test Redis database, emptied before and after each test.

    TEST_REDIS_URL must name database 15: it is flushed, so it must never be
    the database the dev stack uses (0).
    """
    raw = os.environ.get("TEST_REDIS_URL", "")
    if not raw:
        pytest.skip("TEST_REDIS_URL not set (run `make test-integration`)")
    if not raw.rstrip("/").endswith("/15"):
        pytest.fail("TEST_REDIS_URL must name Redis database 15")
    client = Redis.from_url(raw, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


class FakeClock:
    """Replaces `app.core.clock.now` so tests can move time (A-38)."""

    def __init__(self, start: float) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def fake_clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    # 2026-10-05 09:30 IST
    clock = FakeClock(datetime(2026, 10, 5, 4, 0, tzinfo=UTC).timestamp())
    monkeypatch.setattr("app.core.clock.now", clock.now)
    return clock

# Fixtures are imported from test_admin_terms, so pytest arguments shadow them.
# ruff: noqa: F811
"""GET /admin/health on a real Postgres and Redis (SRS OPS-01, AUTHZ-03; A-56)."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core import clock
from app.core.circuit_state import OPEN_S, STATE_KEY
from app.core.queue import ERP_QUEUE
from app.core.redis import reply
from app.db.models import CalendarEntry, ErpLink, SyncJob, User
from tests.integration.test_admin_terms import (  # noqa: F401 (fixtures)
    _client,
    admin,
    app,
    clean,
    student,
)

pytestmark = pytest.mark.integration

HEALTH = "/api/v1/admin/health"


def now() -> datetime:
    return datetime.fromtimestamp(clock.now(), UTC)


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def new_user(sessions: async_sessionmaker[AsyncSession], link: str | None) -> uuid.UUID:
    async with sessions.begin() as db:
        user = User(
            username=f"u{uuid.uuid4().hex[:10]}",
            email=f"{uuid.uuid4().hex[:10]}@example.test",
            password_hash="x",
        )
        db.add(user)
        await db.flush()
        if link is not None:
            db.add(
                ErpLink(
                    user_id=user.id,
                    erp_username=f"seed-{user.id.hex[:8]}",
                    erp_user_id=f"seed-{user.id}",
                    erp_student_id="1",
                    status=link,
                )
            )
        return user.id


async def job(
    sessions: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    status: str,
    *,
    ago: timedelta,
    took: timedelta = timedelta(seconds=10),
    error_code: str | None = None,
) -> None:
    finished = now() - ago
    async with sessions.begin() as db:
        db.add(
            SyncJob(
                user_id=user_id,
                kind="sync",
                trigger="manual",
                status=status,
                error_code=error_code,
                started_at=finished - took,
                finished_at=finished,
            )
        )


async def get(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get(HEALTH)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_health_needs_an_admin(app: FastAPI, student: httpx.AsyncClient) -> None:  # AUTHZ-03
    assert (await student.get(HEALTH)).status_code == 403
    async with _client(app) as anonymous:
        assert (await anonymous.get(HEALTH)).status_code == 401


async def test_health_with_nothing_happening(admin: httpx.AsyncClient) -> None:  # OPS-01
    assert await get(admin) == {
        "queue_depth": {"erp": 0, "default": 0, "cron": 0},
        "succeeded_last_hour": 0,
        "failed_last_hour": 0,
        "success_rate_tenths": None,
        "failures_by_code": {},
        "sync_p95_ms": None,
        "circuit": "closed",
        "last_schema_changed_at": None,
        "linked_users": 0,
        "invalid_links": 0,
        "unmatched_blocks": 0,
    }


async def test_health_aggregates(
    admin: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:  # OPS-01, A-56
    a = await new_user(sessions, "active")
    b = await new_user(sessions, "active")
    await new_user(sessions, "invalid")
    await new_user(sessions, None)
    for seconds in (10, 20, 30):
        await job(
            sessions, a, "succeeded", ago=timedelta(minutes=5), took=timedelta(seconds=seconds)
        )
    await job(sessions, b, "failed", ago=timedelta(minutes=10), error_code="ERP_UNAVAILABLE")
    await job(sessions, b, "failed", ago=timedelta(minutes=20), error_code="ERP_SCHEMA_CHANGED")
    # Outside the hour: not counted, but still the last schema change before the one above.
    await job(sessions, b, "failed", ago=timedelta(hours=2), error_code="ERP_DATA_INVALID")
    await job(sessions, b, "running", ago=timedelta(minutes=1))  # not finished
    starts = datetime(2026, 10, 5, 9, tzinfo=clock.IST)
    async with sessions.begin() as db:
        for hour in (9, 10):
            db.add(
                CalendarEntry(
                    user_id=a,
                    day=date(2026, 10, 5),
                    subject_id=None,
                    erp_time_table_id=f"t{hour}",
                    label="XX999",
                    starts_at=starts.replace(hour=hour),
                    ends_at=starts.replace(hour=hour) + timedelta(hours=1),
                )
            )
    await redis.zadd(ERP_QUEUE, {"job-1": 1, "job-2": 2})

    body = await get(admin)
    assert body["queue_depth"] == {"erp": 2, "default": 0, "cron": 0}
    assert (body["succeeded_last_hour"], body["failed_last_hour"]) == (3, 2)
    assert body["success_rate_tenths"] == 600
    assert body["failures_by_code"] == {"ERP_SCHEMA_CHANGED": 1, "ERP_UNAVAILABLE": 1}
    assert body["sync_p95_ms"] == 29_000  # continuous 95th percentile of 10, 20, 30 s
    assert datetime.fromisoformat(body["last_schema_changed_at"]) == now() - timedelta(minutes=20)
    assert (body["linked_users"], body["invalid_links"]) == (3, 1)
    assert body["unmatched_blocks"] == 2
    # Aggregates only: no username, ERP id or course code (AUTHZ-03).
    raw = str(body)
    assert "seed-" not in raw and "XX999" not in raw and "@example" not in raw


@pytest.mark.parametrize(("opened_ago", "state"), [(60, "open"), (OPEN_S + 60, "half_open")])
async def test_health_shows_the_circuit_state(
    admin: httpx.AsyncClient, redis: Redis, opened_ago: int, state: str
) -> None:  # OPS-01, SYNC-08
    await reply(redis.hset(STATE_KEY, "opened_at", repr(clock.now() - opened_ago)))
    assert (await get(admin))["circuit"] == state

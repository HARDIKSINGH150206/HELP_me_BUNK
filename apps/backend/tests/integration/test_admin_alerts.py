"""Admin alerts through the bot (ARCHITECTURE §15; P8-03; A-79)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core import clock
from app.core.circuit_state import STATE_KEY
from app.core.queue import ERP_QUEUE
from app.core.redis import reply
from app.db.models import SyncJob, User
from app.jobs.bot import check_admin_alerts
from app.services import admin_alerts

pytestmark = pytest.mark.integration

ADMIN_CHAT = 777


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(
        self, chat_id: int, text_: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append((chat_id, text_))
        return {}


@pytest.fixture(autouse=True)
async def clean(engine: AsyncEngine) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))
    yield
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))


async def jobs(
    engine: AsyncEngine,
    *,
    ok: int = 0,
    failed: int = 0,
    code: str = "ERP_UNAVAILABLE",
    ago: timedelta = timedelta(minutes=5),
) -> None:
    finished = datetime.fromtimestamp(clock.now(), UTC) - ago
    async with AsyncSession(engine) as db:
        user = User(
            username=f"u{uuid.uuid4().hex[:8]}",
            email=f"{uuid.uuid4().hex[:8]}@x.test",
            password_hash="x",
        )
        db.add(user)
        await db.flush()
        for i in range(ok + failed):
            db.add(
                SyncJob(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    kind="sync",
                    trigger="scheduled",
                    status="succeeded" if i < ok else "failed",
                    error_code=None if i < ok else code,
                    created_at=finished - timedelta(seconds=30),
                    started_at=finished - timedelta(seconds=20),
                    finished_at=finished,
                )
            )
        await db.commit()


async def kinds(engine: AsyncEngine, redis: Redis) -> list[str]:
    async with AsyncSession(engine) as db:
        return [a.kind for a in await admin_alerts.due(db, redis)]


def ctx(
    engine: AsyncEngine, redis: Redis, telegram: FakeTelegram, chat: int | None = ADMIN_CHAT
) -> dict[str, Any]:
    return {"engine": engine, "app_redis": redis, "telegram": telegram, "admin_chat_id": chat}


async def test_nothing_when_healthy(engine: AsyncEngine, redis: Redis) -> None:  # ARCH §15
    await jobs(engine, ok=20, failed=1)
    assert await kinds(engine, redis) == []


async def test_failure_rate_over_20_percent(engine: AsyncEngine, redis: Redis) -> None:  # ARCH §15
    await jobs(engine, ok=7, failed=3)  # 30%
    assert await kinds(engine, redis) == ["failure_rate"]


async def test_failure_rate_needs_enough_jobs_and_a_recent_window(
    engine: AsyncEngine, redis: Redis
) -> None:  # ARCH §15: no alert from 1 failure of 2, or from an old hour
    await jobs(engine, ok=1, failed=1)
    await jobs(engine, failed=10, ago=timedelta(minutes=40))
    assert await kinds(engine, redis) == []


async def test_circuit_open(engine: AsyncEngine, redis: Redis) -> None:  # ARCH §15
    await reply(redis.hset(STATE_KEY, "opened_at", str(clock.now())))
    assert await kinds(engine, redis) == ["circuit_open"]


async def test_queue_depth(engine: AsyncEngine, redis: Redis) -> None:  # ARCH §15
    await reply(redis.zadd(ERP_QUEUE, {f"job-{i}": i for i in range(admin_alerts.QUEUE_LIMIT + 1)}))
    assert await kinds(engine, redis) == ["queue_depth"]


async def test_schema_change_alerts_once_per_new_occurrence(
    engine: AsyncEngine, redis: Redis
) -> None:  # ARCH §15
    await jobs(engine, ok=10, failed=1, code="ERP_SCHEMA_CHANGED")
    assert await kinds(engine, redis) == ["schema_changed"]
    assert await kinds(engine, redis) == []  # already seen
    await jobs(engine, ok=10, failed=1, code="ERP_SCHEMA_CHANGED", ago=timedelta(minutes=1))
    assert await kinds(engine, redis) == ["schema_changed"]


async def test_database_down_for_three_minutes(redis: Redis) -> None:  # ARCH §15 (/ready)
    class DownDb:
        async def execute(self, *_: Any) -> None:
            raise ConnectionError("database down")

        async def rollback(self) -> None:
            return None

    for minute in range(1, admin_alerts.READY_MINUTES + 1):
        found = [a.kind for a in await admin_alerts.due(DownDb(), redis)]  # type: ignore[arg-type]
        assert found == (["not_ready"] if minute >= admin_alerts.READY_MINUTES else [])


async def test_sent_once_an_hour_to_the_admin_chat(
    engine: AsyncEngine, redis: Redis
) -> None:  # A-79
    await jobs(engine, ok=5, failed=5)
    telegram = FakeTelegram()
    await check_admin_alerts(ctx(engine, redis, telegram))
    await check_admin_alerts(ctx(engine, redis, telegram))
    assert len(telegram.sent) == 1
    chat, message = telegram.sent[0]
    assert chat == ADMIN_CHAT and message.startswith("⚠️ Sync failures: 50%")
    await redis.delete(admin_alerts.sent_key("failure_rate"))  # an hour later
    await check_admin_alerts(ctx(engine, redis, telegram))
    assert len(telegram.sent) == 2


async def test_off_without_an_admin_chat(engine: AsyncEngine, redis: Redis) -> None:  # A-79
    await jobs(engine, ok=5, failed=5)
    telegram = FakeTelegram()
    await check_admin_alerts(ctx(engine, redis, telegram, chat=None))
    assert telegram.sent == []


async def test_alert_text_names_no_student(engine: AsyncEngine, redis: Redis) -> None:  # AUTHZ-03
    await jobs(engine, ok=5, failed=5)
    await reply(redis.hset(STATE_KEY, "opened_at", str(clock.now())))
    telegram = FakeTelegram()
    await check_admin_alerts(ctx(engine, redis, telegram))
    assert len(telegram.sent) == 2
    async with AsyncSession(engine) as db:
        rows = (await db.execute(text("SELECT username, email, id::text FROM users"))).all()
    identifiers = [value for row in rows for value in row]
    for _, message in telegram.sent:
        assert not any(value in message for value in identifiers)

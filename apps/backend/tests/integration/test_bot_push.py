"""Alerts, morning briefing, quiet hours and blocked chats (SRS BOT-15, BOT-16, BOT-18,
BOT-20; P6-05; A-64)."""

# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811

import time
import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.attendance.rules import Status
from app.bot.client import TelegramBlocked
from app.bot.models import Update
from app.core import clock
from app.core.clock import IST
from app.core.queue import DEFAULT_QUEUE
from app.db.models import TelegramLink
from app.jobs.erp import queue_alerts
from app.services import bot, bot_push
from app.services.sync import AlertTransition, SyncResult
from tests.integration.conftest import FakeClock
from tests.integration.test_attendance_routes import (  # noqa: F401 (fixtures)
    app,
    clean,
    mode,
    queue,
    seed,
    sessions,
    student,
)

pytestmark = pytest.mark.integration

WEB = "https://bunk.example"
CHAT = 6001


class FakeTelegram:
    def __init__(self, blocked: bool = False) -> None:
        self.sent: list[str] = []
        self.blocked = blocked

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        if self.blocked:
            raise TelegramBlocked("sendMessage", 403, "Forbidden: bot was blocked by the user")
        self.sent.append(text)
        return {}


@pytest.fixture
async def linked(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> dict[str, uuid.UUID]:
    _client, user_id = student
    ids = await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=CHAT, briefing_on=True))
    ids["user"] = user_id
    return ids


def ctx(
    db: AsyncSession, redis: Redis, telegram: FakeTelegram, queue: ArqRedis | None = None
) -> bot.BotContext:
    return bot.BotContext(
        db=db,
        redis=redis,
        telegram=telegram,  # type: ignore[arg-type]
        web_url=WEB,
        tz="Asia/Kolkata",
        queue=queue,
    )


async def flags(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, **values: bool
) -> None:
    async with sessions.begin() as db:
        await db.execute(
            update(TelegramLink).where(TelegramLink.user_id == user_id).values(**values)
        )


async def is_active(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> bool:
    async with sessions() as db:
        row = await db.get(TelegramLink, user_id)
        assert row is not None
        return row.active


async def alerts(
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    user_id: uuid.UUID,
    pairs: list[tuple[uuid.UUID, str]],
) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as db:
        await bot_push.send_alerts(ctx(db, redis, telegram), user_id, pairs)


# --- Alerts (BOT-15, BOT-18) -----------------------------------------------------------------


async def test_alerts_one_message_per_subject(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-15, BOT-18
    telegram = FakeTelegram()
    await alerts(
        engine,
        redis,
        telegram,
        linked["user"],
        [(linked["CS501"], "BELOW"), (linked["CS504"], "EDGE")],
    )
    assert telegram.sent == [
        "🔴 OS dropped below 75% (74.3%, 26/35).\n"
        "Attend the next 1 OS class to get back above 75%.\n"
        "Updated 8:30 AM.",
        "🟡 No skips left in CD (75.0%, 3/4).\n"
        "Missing the next class takes you below 75%.\n"
        "Updated 8:30 AM.",
    ]


async def test_alert_for_a_status_that_changed_again_is_dropped(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-15: held overnight, then out of date
    telegram = FakeTelegram()
    await alerts(
        engine, redis, telegram, linked["user"], [(linked["CS501"], "EDGE")]
    )  # it is BELOW now
    assert telegram.sent == []


async def test_alerts_off_or_inactive_send_nothing(
    linked: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-15, BOT-19
    telegram = FakeTelegram()
    await flags(sessions, linked["user"], alerts_on=False)
    await alerts(engine, redis, telegram, linked["user"], [(linked["CS501"], "BELOW")])
    await flags(sessions, linked["user"], alerts_on=True, active=False)
    await alerts(engine, redis, telegram, linked["user"], [(linked["CS501"], "BELOW")])
    assert telegram.sent == []


async def test_blocked_chat_is_marked_inactive(
    linked: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # P6-05
    await alerts(
        engine, redis, FakeTelegram(blocked=True), linked["user"], [(linked["CS501"], "BELOW")]
    )
    assert not await is_active(sessions, linked["user"])


SYNCED_AT = datetime(2026, 10, 5, 4, 0, tzinfo=UTC)


def job_id(user_id: uuid.UUID) -> str:
    return f"alerts:{user_id}:{int(SYNCED_AT.timestamp())}"


def result(subject_id: uuid.UUID) -> SyncResult:
    return SyncResult(
        synced_at=datetime(2026, 10, 5, 4, 0, tzinfo=UTC),
        alerts=[AlertTransition(subject_id, Status.BELOW)],
    )


async def test_alerts_are_queued_at_once_in_the_day(
    linked: Any, queue: ArqRedis
) -> None:  # BOT-15, BOT-20
    await queue_alerts(queue, linked["user"], result(linked["CS501"]))
    [job] = await queue.queued_jobs(queue_name=DEFAULT_QUEUE)
    assert job.function == "send_alerts"
    assert job.args == (str(linked["user"]), [[str(linked["CS501"]), "BELOW"]])
    score = await queue.zscore(DEFAULT_QUEUE, job_id(linked["user"]))
    # Not deferred: arq scores it with the real time of enqueueing.
    assert score is not None and abs(score - time.time() * 1000) < 60_000


async def test_alerts_wait_for_07_00_in_quiet_hours(
    linked: Any, queue: ArqRedis, fake_clock: FakeClock
) -> None:  # BOT-20
    fake_clock.t = datetime(2026, 10, 5, 23, 15, tzinfo=IST).timestamp()
    await queue_alerts(queue, linked["user"], result(linked["CS501"]))
    score = await queue.zscore(DEFAULT_QUEUE, job_id(linked["user"]))
    assert score == datetime(2026, 10, 6, 7, 0, tzinfo=IST).timestamp() * 1000


async def test_no_alerts_no_job(queue: ArqRedis) -> None:  # BOT-15
    await queue_alerts(queue, uuid.uuid4(), SyncResult(synced_at=datetime.now(UTC), alerts=[]))
    assert await queue.queued_jobs(queue_name=DEFAULT_QUEUE) == []


# --- Morning briefing (BOT-16, BOT-18) -----------------------------------------------------------


async def briefing(
    engine: AsyncEngine, redis: Redis, telegram: FakeTelegram, user_id: uuid.UUID
) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as db:
        await bot_push.send_briefing(ctx(db, redis, telegram), user_id)


async def test_briefing_sends_today_with_the_sync_time(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-16, BOT-18
    telegram = FakeTelegram()
    await briefing(engine, redis, telegram, linked["user"])
    [text] = telegram.sent
    assert text.startswith("Good morning. Data updated 8:30 AM.\n\nToday · Mon 5 Oct\n")
    assert "✅ safe to skip" in text and "❌ attend (below 75%)" in text


async def test_no_briefing_without_classes_or_when_off(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
) -> None:  # BOT-16
    user_id = student[1]
    await seed(sessions, user_id, calendar_to=date(2026, 10, 4))  # nothing today
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=CHAT, briefing_on=True))
    telegram = FakeTelegram()
    await briefing(engine, redis, telegram, user_id)
    await flags(sessions, user_id, briefing_on=False)
    await briefing(engine, redis, telegram, user_id)
    assert telegram.sent == []


async def test_briefings_fan_out_once_per_student(
    linked: Any,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
) -> None:  # BOT-16
    async with AsyncSession(engine, expire_on_commit=False) as db:
        c = ctx(db, redis, FakeTelegram())
        assert await bot_push.queue_briefings(c, queue, date(2026, 10, 5)) == 1
        assert await bot_push.queue_briefings(c, queue, date(2026, 10, 5)) == 1
    jobs = await queue.queued_jobs(queue_name=DEFAULT_QUEUE)
    assert [(j.function, j.args) for j in jobs] == [("send_briefing", (str(linked["user"]),))]


# --- Blocking and unblocking (P6-05) ------------------------------------------------


async def handle(engine: AsyncEngine, redis: Redis, raw: dict[str, Any]) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as db:
        await bot.handle(ctx(db, redis, FakeTelegram()), Update.model_validate(raw))


def member(status: str) -> dict[str, Any]:
    chat = {"id": CHAT, "type": "private"}
    return {
        "update_id": 9,
        "my_chat_member": {"chat": chat, "date": 1, "new_chat_member": {"status": status}},
    }


async def test_block_and_unblock_events(
    linked: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # P6-05
    await handle(engine, redis, member("kicked"))
    assert not await is_active(sessions, linked["user"])
    await handle(engine, redis, member("member"))
    assert await is_active(sessions, linked["user"])


async def test_writing_to_the_bot_makes_the_chat_active_again(
    linked: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # P6-05
    await flags(sessions, linked["user"], active=False)
    msg = {
        "message_id": 1,
        "date": int(clock.now()),
        "chat": {"id": CHAT, "type": "private"},
        "text": "/help",
    }
    await handle(engine, redis, {"update_id": 10, "message": msg})
    assert await is_active(sessions, linked["user"])

"""Free text in the bot (SRS BOT-11; UI-UX §6.2; P6-04; A-63)."""

# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811

import uuid
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.bot import templates
from app.bot.models import Update
from app.core import clock
from app.db.models import Attendance, Subject, TelegramLink
from app.services import bot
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
CHAT = 5001


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append((text, reply_markup))
        return {}


@pytest.fixture
async def linked(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> dict[str, uuid.UUID]:
    _client, user_id = student
    ids = await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=CHAT))
    ids["user"] = user_id
    return ids


async def say(engine: AsyncEngine, redis: Redis, text: str) -> list[tuple[str, Any]]:
    telegram = FakeTelegram()
    msg = {
        "message_id": 1,
        "date": int(clock.now()),
        "chat": {"id": CHAT, "type": "private"},
        "text": text,
    }
    async with AsyncSession(engine, expire_on_commit=False) as db:
        ctx = bot.BotContext(db=db, redis=redis, telegram=telegram, web_url=WEB, tz="Asia/Kolkata")  # type: ignore[arg-type]
        await bot.handle(ctx, Update.model_validate({"update_id": 1, "message": msg}))
    return telegram.sent


async def texts(engine: AsyncEngine, redis: Redis, text: str) -> list[str]:
    return [t for t, _ in await say(engine, redis, text)]


async def test_two_subjects_tomorrow_give_one_block_each(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-11, UI-UX §6.2
    # Mon: OS 09:00 + DS 11:00 (the seed timetable); next Monday is 12 Oct.
    replies = await texts(engine, redis, "can I bunk OS and DS on 12-10")
    assert replies == [
        *await texts(engine, redis, "/bunk os 12-10"),
        *await texts(engine, redis, "/bunk ds 12-10"),
    ]
    assert replies[0].startswith("❌ Not safe to skip OS on Mon 12 Oct.")
    assert replies[1].startswith("✅ Safe to skip DS on Mon 12 Oct.")


async def test_full_name_and_code_work(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-11
    expected = await texts(engine, redis, "/bunk os")
    assert await texts(engine, redis, "can i miss operating systems") == expected
    assert await texts(engine, redis, "skip CS501?") == expected


async def test_ambiguous_subject_asks_with_buttons(
    linked: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-11, SRS §8 "Two subjects share an acronym"
    async with sessions.begin() as db:
        subject = Subject(
            user_id=linked["user"], course_code="CS598", name="Data Science", semester_no=5
        )
        db.add(subject)
        await db.flush()
        synced = await db.scalar(select(Attendance.synced_at).limit(1))
        db.add(Attendance(subject_id=subject.id, present=8, total=10, synced_at=synced))
    [(text, markup)] = await say(engine, redis, "can I bunk ds tomorrow")
    assert text == templates.which_one()
    picked = [b for row in markup["inline_keyboard"] for b in row]
    assert sorted(b["text"] for b in picked) == ["CS502", "CS598"]  # shown by code (A-60)
    assert all(b["callback_data"].endswith(":20261006") for b in picked)


async def test_leave_for_a_day_is_a_plan(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-11, PRD F5
    assert await texts(engine, redis, "can I take leave tomorrow") == await texts(
        engine, redis, "/plan 6-10"
    )


async def test_leave_for_a_range_is_a_plan(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-11
    [text] = await texts(engine, redis, "leave from 6-10 to 7-10")
    assert text.startswith(f"Plan: Tue 6 Oct {chr(0x2013)} Wed 7 Oct\n")


async def test_status_and_today_words(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-11
    assert await texts(engine, redis, "what's my attendance?") == await texts(
        engine, redis, "/status"
    )
    assert await texts(engine, redis, "what do I have today") == await texts(
        engine, redis, "/today"
    )


async def test_bunk_without_a_subject_asks_which(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-11
    [(text, _)] = await say(engine, redis, "can I bunk?")
    assert text == templates.which_subject()


async def test_unrecognised_text(linked: Any, engine: AsyncEngine, redis: Redis) -> None:  # BOT-11
    for text in ("hello", "who made you", "os"):
        assert await say(engine, redis, text) == [(templates.not_understood(), templates.menu())]


async def test_free_text_before_the_first_sync(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
) -> None:  # BOT-11, BOT-17
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=student[1], chat_id=CHAT))
    assert await texts(engine, redis, "can I bunk OS tomorrow") == [templates.erp_not_linked(WEB)]

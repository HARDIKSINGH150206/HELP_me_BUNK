"""Bot rate limit and password warning (SRS BOT-13, BOT-14; P6-06; A-65)."""

# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811

import uuid
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.bot import templates
from app.bot.models import Update
from app.core import clock, ratelimit
from app.db.models import TelegramLink
from app.services import bot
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
CHAT = 7001
LIMIT = ratelimit.BOT.limit


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.answered = 0

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append(text)
        return {}

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.answered += 1


@pytest.fixture
async def linked(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> uuid.UUID:
    _client, user_id = student
    await seed(sessions, user_id)  # ERP username "seed-student"
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=CHAT))
    return user_id


async def run(
    engine: AsyncEngine, redis: Redis, telegram: FakeTelegram, raw: dict[str, Any]
) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as db:
        ctx = bot.BotContext(db=db, redis=redis, telegram=telegram, web_url=WEB, tz="Asia/Kolkata")  # type: ignore[arg-type]
        await bot.handle(ctx, Update.model_validate(raw))


def message(text: str, chat_id: int = CHAT) -> dict[str, Any]:
    chat = {"id": chat_id, "type": "private"}
    return {
        "update_id": 1,
        "message": {"message_id": 1, "date": int(clock.now()), "chat": chat, "text": text},
    }


def tap(data: str) -> dict[str, Any]:
    msg = {"message_id": 2, "date": int(clock.now()), "chat": {"id": CHAT, "type": "private"}}
    return {
        "update_id": 2,
        "callback_query": {"id": "cb", "from": {"id": CHAT}, "message": msg, "data": data},
    }


# --- BOT-14 ---------------------------------------------------------------------------------


async def test_thirty_an_hour_then_one_slow_down(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-14
    telegram = FakeTelegram()
    for _ in range(LIMIT):
        await run(engine, redis, telegram, message("/help"))
    assert telegram.sent == [templates.help_text()] * LIMIT
    await run(engine, redis, telegram, message("/help"))
    await run(engine, redis, telegram, message("/status"))
    assert telegram.sent[LIMIT:] == [templates.slow_down()]  # once, then silence


async def test_the_limit_resets_with_the_hour(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis, fake_clock: FakeClock
) -> None:  # BOT-14
    telegram = FakeTelegram()
    for _ in range(LIMIT + 1):
        await run(engine, redis, telegram, message("/help"))
    fake_clock.advance(3600)
    await run(engine, redis, telegram, message("/help"))
    assert telegram.sent[-1] == templates.help_text()


async def test_button_taps_count(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-14
    telegram = FakeTelegram()
    for _ in range(LIMIT):
        await run(engine, redis, telegram, tap("pl:pick"))
    await run(engine, redis, telegram, tap("pl:pick"))
    assert telegram.answered == LIMIT + 1  # buttons never spin
    assert telegram.sent[-1] == templates.slow_down()


async def test_unlinked_chats_are_limited_per_chat(
    engine: AsyncEngine, redis: Redis
) -> None:  # BOT-14
    telegram = FakeTelegram()
    for _ in range(LIMIT + 2):
        await run(engine, redis, telegram, message("hi", chat_id=CHAT + 1))
    assert telegram.sent == [templates.unlinked(WEB)] * LIMIT + [templates.slow_down()]
    await run(engine, redis, telegram, message("hi", chat_id=CHAT + 2))  # another chat
    assert telegram.sent[-1] == templates.unlinked(WEB)


# --- BOT-13 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["seed-student hunter2", "/bunk SEED-STUDENT p4ss", "login seed-student: x"]
)
async def test_password_like_message_gets_only_the_warning(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis, text: str
) -> None:  # BOT-13
    telegram = FakeTelegram()
    await run(engine, redis, telegram, message(text))
    assert telegram.sent == [templates.password_warning()]


async def test_username_alone_is_fine(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-13
    telegram = FakeTelegram()
    await run(engine, redis, telegram, message("my erp id is seed-student"))
    assert telegram.sent == [templates.not_understood()]


async def test_password_text_is_not_logged(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis, capsys: pytest.CaptureFixture[str]
) -> None:  # BOT-13, SEC-04
    await run(engine, redis, FakeTelegram(), message("seed-student hunter2-secret"))
    out = capsys.readouterr()
    assert "hunter2-secret" not in out.out + out.err

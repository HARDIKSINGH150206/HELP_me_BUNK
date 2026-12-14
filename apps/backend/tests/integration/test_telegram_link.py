"""Telegram linking (SRS BOT-01, BOT-02, BOT-12, OPS-04; P6-02; A-59)."""

# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811

import uuid
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.bot import templates
from app.bot.models import Update
from app.db.models import AuditEvent, TelegramLink, User, UserActivityDay
from app.services import bot, telegram_link
from tests.conftest import FAKE_ENV
from tests.integration.test_attendance_routes import (  # noqa: F401 (fixtures)
    PASSWORD,
    _client,
    app,
    clean,
    mode,
    queue,
    sessions,
    student,
)

pytestmark = pytest.mark.integration

WEB = "https://bunk.example"
CHAT_A = 1001
CHAT_B = 1002


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.answered: list[str] = []

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append((chat_id, text))
        return {}

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.answered.append(callback_query_id)


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


def message(chat_id: int, text: str, update_id: int = 1) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": 1,
                "date": 1,
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": chat_id},
                "text": text,
            },
        }
    )


async def send(
    engine: AsyncEngine, redis: Redis, telegram: FakeTelegram, chat_id: int, text: str
) -> list[str]:
    """Run one message through the bot and return the replies to that chat."""
    before = len(telegram.sent)
    async with AsyncSession(engine, expire_on_commit=False) as db:
        ctx = bot.BotContext(db=db, redis=redis, telegram=telegram, web_url=WEB, tz="Asia/Kolkata")  # type: ignore[arg-type]
        await bot.handle(ctx, message(chat_id, text))
    return [t for c, t in telegram.sent[before:] if c == chat_id]


async def new_code(client: httpx.AsyncClient) -> str:
    response = await client.post("/api/v1/telegram/link")
    assert response.status_code == 200
    return str(response.json()["deep_link"]).rsplit("=", 1)[1]


async def link_row(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> TelegramLink | None:
    async with sessions() as db:
        return await db.get(TelegramLink, user_id)


async def actions(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> list[str]:
    async with sessions() as db:
        rows = await db.scalars(
            select(AuditEvent.action).where(AuditEvent.user_id == user_id).order_by(AuditEvent.at)
        )
        return list(rows)


# --- POST /telegram/link (BOT-01) -------------------------------------------------


async def test_link_returns_a_one_time_deep_link(
    student: tuple[httpx.AsyncClient, uuid.UUID], redis: Redis
) -> None:  # BOT-01
    client, user_id = student
    response = await client.post("/api/v1/telegram/link")
    assert response.status_code == 200
    body = response.json()
    assert body["expires_in_s"] == 600
    prefix = f"https://t.me/{FAKE_ENV['TELEGRAM_BOT_USERNAME']}?start="
    assert body["deep_link"].startswith(prefix)
    code = body["deep_link"].removeprefix(prefix)
    assert len(code) == 32 and telegram_link.looks_like_code(code)
    assert await redis.get(telegram_link.code_key(code)) == str(user_id)
    assert 590 < await redis.ttl(telegram_link.code_key(code)) <= 600


async def test_each_request_makes_a_new_code(
    student: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:  # BOT-01
    client, _ = student
    assert await new_code(client) != await new_code(client)


async def test_link_needs_a_session(app: Any) -> None:  # AUTHZ-01
    async with _client(app) as client:
        response = await client.post("/api/v1/telegram/link")
    assert response.status_code == 401


async def test_link_requests_are_rate_limited(
    student: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:  # BOT-01
    client, _ = student
    for _ in range(telegram_link.CREATE_LIMIT.limit):
        assert (await client.post("/api/v1/telegram/link")).status_code == 200
    response = await client.post("/api/v1/telegram/link")
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "RATE_LIMITED"


# --- /start <code> (BOT-02) ---------------------------------------------------------


async def test_start_with_code_links_the_chat(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # BOT-02, OPS-04
    client, user_id = student
    code = await new_code(client)
    assert await send(engine, redis, telegram, CHAT_A, f"/start {code}") == [templates.linked()]
    row = await link_row(sessions, user_id)
    assert row is not None and row.chat_id == CHAT_A and row.active
    assert "telegram_link" in await actions(sessions, user_id)
    async with sessions() as db:
        day = await db.scalar(select(UserActivityDay).where(UserActivityDay.user_id == user_id))
    assert day is not None and day.via_bot
    me = (await client.get("/api/v1/me")).json()
    assert me["telegram"] == {"active": True, "alerts_on": True, "briefing_on": False}


async def test_code_works_once(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
) -> None:  # BOT-01
    client, _ = student
    code = await new_code(client)
    await send(engine, redis, telegram, CHAT_A, f"/start {code}")
    assert await send(engine, redis, telegram, CHAT_B, f"/start {code}") == [
        templates.link_invalid(WEB)
    ]


async def test_expired_and_unknown_codes_are_refused(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # BOT-01
    client, user_id = student
    code = await new_code(client)
    await redis.delete(telegram_link.code_key(code))  # what Redis does after 600 s
    for text in (f"/start {code}", "/start " + "x" * 32, "/start short", "/start ../../etc"):
        assert await send(engine, redis, telegram, CHAT_A, text) == [templates.link_invalid(WEB)]
    assert await link_row(sessions, user_id) is None


async def test_start_with_bot_suffix_is_understood(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
) -> None:  # BOT-02
    client, _ = student
    code = await new_code(client)
    replies = await send(
        engine, redis, telegram, CHAT_A, f"/start@{FAKE_ENV['TELEGRAM_BOT_USERNAME']} {code}"
    )
    assert replies == [templates.linked()]


async def test_linking_again_moves_the_user_to_the_new_chat(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # BOT-02: a user links to one chat
    client, user_id = student
    await send(engine, redis, telegram, CHAT_A, f"/start {await new_code(client)}")
    assert (
        await client.patch("/api/v1/me/settings", json={"briefing_on": True})
    ).status_code == 200
    await send(engine, redis, telegram, CHAT_B, f"/start {await new_code(client)}")
    row = await link_row(sessions, user_id)
    assert row is not None and row.chat_id == CHAT_B
    assert row.briefing_on  # settings survive a re-link
    assert await send(engine, redis, telegram, CHAT_A, "hello") == [templates.unlinked(WEB)]


async def test_a_chat_links_to_one_user(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    app: Any,
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # BOT-02: a chat links to one user
    client, first = student
    await send(engine, redis, telegram, CHAT_A, f"/start {await new_code(client)}")
    async with _client(app) as other:
        body = {
            "username": "student_2",
            "email": "s2@example.test",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
        }
        assert (await other.post("/api/v1/auth/register", json=body)).status_code == 201
        await send(engine, redis, telegram, CHAT_A, f"/start {await new_code(other)}")
    assert await link_row(sessions, first) is None
    async with sessions() as db:
        owner = await db.scalar(select(TelegramLink.user_id).where(TelegramLink.chat_id == CHAT_A))
        second = await db.scalar(select(User.id).where(User.username == "student_2"))
    assert owner == second


async def test_code_of_a_deleted_account_is_refused(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # BOT-02, ACC-02
    client, user_id = student
    code = await new_code(client)
    response = await client.request("DELETE", "/api/v1/me", json={"password": PASSWORD})
    assert response.status_code == 204
    assert await send(engine, redis, telegram, CHAT_A, f"/start {code}") == [
        templates.link_invalid(WEB)
    ]
    assert await link_row(sessions, user_id) is None


# --- Unlinked and linked chats (BOT-12, OPS-04) ---------------------------------------


async def test_unlinked_chat_gets_only_the_link_message(
    engine: AsyncEngine, redis: Redis, telegram: FakeTelegram
) -> None:  # BOT-12
    for text in ("/help", "/status", "can I bunk OS", "/start"):
        assert await send(engine, redis, telegram, CHAT_A, text) == [templates.unlinked(WEB)]


async def test_linked_chat_records_bot_activity_once_a_day(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # OPS-04
    client, user_id = student
    await send(engine, redis, telegram, CHAT_A, f"/start {await new_code(client)}")
    async with sessions() as db:
        await db.execute(delete(UserActivityDay))
        await db.commit()
    await redis.delete(*[k async for k in redis.scan_iter("activity:*:bot")])
    assert await send(engine, redis, telegram, CHAT_A, "/start") == [templates.already_linked()]
    await send(engine, redis, telegram, CHAT_A, "hello")
    async with sessions() as db:
        days = list(
            await db.scalars(select(UserActivityDay).where(UserActivityDay.user_id == user_id))
        )
    assert len(days) == 1 and days[0].via_bot and not days[0].via_web


# --- DELETE /telegram/link --------------------------------------------------------------


async def test_disconnect_removes_the_link(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    engine: AsyncEngine,
    redis: Redis,
    telegram: FakeTelegram,
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # BOT-19 (web side), ACC-04
    client, user_id = student
    await send(engine, redis, telegram, CHAT_A, f"/start {await new_code(client)}")
    assert (await client.delete("/api/v1/telegram/link")).status_code == 204
    assert await link_row(sessions, user_id) is None
    assert (await client.get("/api/v1/me")).json()["telegram"] is None
    assert "telegram_unlink" in await actions(sessions, user_id)
    assert await send(engine, redis, telegram, CHAT_A, "hi") == [templates.unlinked(WEB)]
    assert (await client.delete("/api/v1/telegram/link")).status_code == 204  # idempotent


async def test_disconnect_needs_the_origin_check(
    student: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:  # AUTH-11
    client, _ = student
    response = await client.delete(
        "/api/v1/telegram/link", headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403

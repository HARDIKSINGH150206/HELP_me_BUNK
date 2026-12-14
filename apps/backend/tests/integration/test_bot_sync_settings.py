"""/sync, its follow-up, the bot_open auto-sync and /settings (SRS BOT-10, BOT-19,
SYNC-01/02, SYNC-10, ERP-08; UI-UX §6.2, §8; P6-03 part 3; A-62)."""

# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from arq.connections import ArqRedis
from arq.jobs import Job
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.bot import templates
from app.bot.models import Update
from app.core import clock
from app.core.erp_token import token_key
from app.core.queue import DEFAULT_QUEUE, ERP_QUEUE
from app.db.models import SyncJob, TelegramLink
from app.services import bot, bot_sync, sync_notify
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
CHAT = 4001
ERP_DOWN = (
    "The college ERP isn't responding. Showing your last saved data. We'll retry automatically."
)
READ_FAILED = (
    "We couldn't read the ERP's data this time. Your saved data is unchanged, "
    "and we've been alerted."
)


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str, Any]] = []
        self.edited: list[tuple[int, str, Any]] = []
        self.answered: list[str] = []

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append((chat_id, text, reply_markup))
        return {}

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, reply_markup: Any = None
    ) -> None:
        self.edited.append((message_id, text, reply_markup))

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.answered.append(callback_query_id)


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
async def linked(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> uuid.UUID:
    _client, user_id = student
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=CHAT))
    return user_id


def context(
    db: AsyncSession, redis: Redis, telegram: FakeTelegram, queue: ArqRedis
) -> bot.BotContext:
    return bot.BotContext(
        db=db,
        redis=redis,
        telegram=telegram,  # type: ignore[arg-type]
        web_url=WEB,
        tz="Asia/Kolkata",
        queue=queue,
    )


async def say(
    engine: AsyncEngine, redis: Redis, queue: ArqRedis, telegram: FakeTelegram, text: str
) -> list[tuple[str, Any]]:
    before = len(telegram.sent)
    msg = {
        "message_id": 1,
        "date": int(clock.now()),
        "chat": {"id": CHAT, "type": "private"},
        "text": text,
    }
    async with AsyncSession(engine, expire_on_commit=False) as db:
        await bot.handle(
            context(db, redis, telegram, queue),
            Update.model_validate({"update_id": 1, "message": msg}),
        )
    return [(t, m) for _c, t, m in telegram.sent[before:]]


async def tap(
    engine: AsyncEngine, redis: Redis, queue: ArqRedis, telegram: FakeTelegram, data: str
) -> None:
    msg = {"message_id": 77, "date": int(clock.now()), "chat": {"id": CHAT, "type": "private"}}
    raw = {
        "update_id": 2,
        "callback_query": {"id": "cb", "from": {"id": CHAT}, "message": msg, "data": data},
    }
    async with AsyncSession(engine, expire_on_commit=False) as db:
        await bot.handle(context(db, redis, telegram, queue), Update.model_validate(raw))


async def jobs(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> list[SyncJob]:
    async with sessions() as db:
        return list(
            await db.scalars(
                select(SyncJob).where(SyncJob.user_id == user_id).order_by(SyncJob.created_at)
            )
        )


async def queued(queue: ArqRedis, name: str) -> list[str]:
    return [j.decode() if isinstance(j, bytes) else j for j in await queue.zrange(name, 0, -1)]


async def finish(
    sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID, code: str | None = None
) -> None:
    async with sessions.begin() as db:
        await db.execute(
            update(SyncJob)
            .where(SyncJob.id == job_id)
            .values(status="failed" if code else "succeeded", error_code=code)
        )


async def notify(
    engine: AsyncEngine, redis: Redis, queue: ArqRedis, telegram: FakeTelegram, job_id: uuid.UUID
) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as db:
        await bot_sync.notify(context(db, redis, telegram, queue), job_id)


# --- /sync (BOT-10, SYNC-01/02, ERP-08) ---------------------------------------------------------


async def test_sync_queues_a_job_and_watches_it(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-10, SYNC-01
    await seed(sessions, linked)
    await redis.set(token_key(linked), "{}")
    assert await say(engine, redis, queue, telegram, "/sync") == [
        (templates.syncing(), templates.menu())
    ]
    [job] = await jobs(sessions, linked)
    assert job.kind == "sync" and job.trigger == "bot" and job.status == "queued"
    assert await queued(queue, ERP_QUEUE) == [str(job.id)]
    watch = await sync_notify.take(redis, job.id)
    assert watch is not None and watch.chat_id == CHAT and watch.user_id == linked
    assert watch.before["CS501"] == 743

    # Same job while it is queued (SYNC-01); the 🔄 Sync button works the same.
    assert (await say(engine, redis, queue, telegram, "🔄 Sync"))[0][0] == templates.syncing()
    assert len(await jobs(sessions, linked)) == 1


async def test_sync_without_a_token_asks_for_a_refresh(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # ERP-08, UI-UX §8
    await seed(sessions, linked)
    [(text, keyboard)] = await say(engine, redis, queue, telegram, "/sync")
    assert text == "Your ERP session expired. Enter your ERP password to refresh."
    assert keyboard == {"inline_keyboard": [[{"text": "Refresh on web", "url": WEB}]]}
    assert await jobs(sessions, linked) == []


async def test_sync_cooldown(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # SYNC-02, UI-UX §8
    await seed(sessions, linked)
    await redis.set(token_key(linked), "{}")
    await say(engine, redis, queue, telegram, "/sync")
    [job] = await jobs(sessions, linked)
    await finish(sessions, job.id)
    assert await say(engine, redis, queue, telegram, "/sync") == [
        ("You can sync again in 10 minutes.", templates.menu())
    ]


async def test_sync_without_erp(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis, queue: ArqRedis, telegram: FakeTelegram
) -> None:  # BOT-17
    assert (await say(engine, redis, queue, telegram, "/sync"))[0][0] == templates.erp_not_linked(
        WEB
    )


# --- The follow-up (BOT-10) ---------------------------------------------------------------------


async def watched_job(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    user_id: uuid.UUID,
    before: dict[str, int | None],
) -> uuid.UUID:
    job_id = uuid.uuid4()
    async with sessions.begin() as db:
        db.add(
            SyncJob(
                id=job_id,
                user_id=user_id,
                kind="sync",
                trigger="bot",
                status="running",
                created_at=clock.now_ist(),
            )
        )
    assert await sync_notify.watch(redis, job_id, sync_notify.Watch(user_id, CHAT, before))
    return job_id


async def test_follow_up_lists_what_changed(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-10, UI-UX §6.2
    await seed(sessions, linked)
    job_id = await watched_job(sessions, redis, linked, {"CS501": 743, "CS502": 800})
    await finish(sessions, job_id)
    await notify(engine, redis, queue, telegram, job_id)
    [(_chat, text, keyboard)] = telegram.sent
    assert text == "Updated 8:30 AM. Changed: DS 80.0% → 82.1%."
    assert keyboard == templates.status_button()
    await notify(engine, redis, queue, telegram, job_id)  # sent once
    assert len(telegram.sent) == 1


async def test_follow_up_without_changes(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-10
    await seed(sessions, linked)
    job_id = await watched_job(sessions, redis, linked, {"CS501": 743})
    await finish(sessions, job_id)
    await notify(engine, redis, queue, telegram, job_id)
    assert telegram.sent[0][1] == "Updated 8:30 AM. No changes."


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (
            "ERP_UNAVAILABLE",
            ERP_DOWN,
        ),
        (
            "CIRCUIT_OPEN",
            ERP_DOWN,
        ),
        (
            "ERP_SCHEMA_CHANGED",
            READ_FAILED,
        ),
        ("ERP_FORBIDDEN", "The ERP refused access. We've been alerted."),
        ("JOB_TIMEOUT", "That took too long. Please try again in a few minutes."),
        ("INTERNAL_ERROR", "Something went wrong on our side. Please try again."),
        ("ERP_AUTH_INVALID", f"Your ERP password has changed. Re-link your ERP account. {WEB}"),
    ],
)
async def test_follow_up_on_failure(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
    code: str,
    text: str,
) -> None:  # BOT-10, UI-UX §8
    await seed(sessions, linked)
    job_id = await watched_job(sessions, redis, linked, {})
    await finish(sessions, job_id, code)
    await notify(engine, redis, queue, telegram, job_id)
    assert telegram.sent[0][1] == text


async def test_follow_up_for_an_expired_session_has_the_refresh_button(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # ERP-08, UI-UX §8
    await seed(sessions, linked)
    job_id = await watched_job(sessions, redis, linked, {})
    await finish(sessions, job_id, "ERP_SESSION_EXPIRED")
    await notify(engine, redis, queue, telegram, job_id)
    assert telegram.sent[0][2] == templates.refresh_on_web(WEB)


async def test_no_follow_up_after_disconnecting(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-10, BOT-19
    await seed(sessions, linked)
    job_id = await watched_job(sessions, redis, linked, {})
    await finish(sessions, job_id)
    async with sessions.begin() as db:
        await db.delete(await db.get(TelegramLink, linked))
    await notify(engine, redis, queue, telegram, job_id)
    assert telegram.sent == []


async def test_worker_erp_queues_the_follow_up_only_when_watched(
    linked: uuid.UUID, sessions: async_sessionmaker[AsyncSession], redis: Redis, queue: ArqRedis
) -> None:  # BOT-10
    job_id = await watched_job(sessions, redis, linked, {})
    await sync_notify.job_finished(redis, queue, uuid.uuid4())  # not watched
    await sync_notify.job_finished(redis, queue, job_id)
    assert await queued(queue, DEFAULT_QUEUE) == [f"sync-notify:{job_id}"]
    info = await Job(f"sync-notify:{job_id}", queue, _queue_name=DEFAULT_QUEUE).info()
    assert info is not None and info.function == "notify_sync_done" and info.args == (str(job_id),)


async def test_job_that_finished_before_the_watch_is_still_reported(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-10: no lost follow-up in the race
    job_id = uuid.uuid4()
    async with sessions.begin() as db:
        db.add(
            SyncJob(
                id=job_id,
                user_id=linked,
                kind="sync",
                trigger="bot",
                status="succeeded",
                created_at=clock.now_ist(),
            )
        )
    async with AsyncSession(engine, expire_on_commit=False) as db:
        assert await bot_sync._watch(
            context(db, redis, telegram, queue), queue, linked, CHAT, job_id
        )
    assert await queued(queue, DEFAULT_QUEUE) == [f"sync-notify:{job_id}"]


# --- bot_open auto-sync (SYNC-10) ----------------------------------------------------------------


async def test_old_data_starts_a_sync_once(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # SYNC-10
    await seed(sessions, linked, synced_ago=timedelta(hours=3))
    await redis.set(token_key(linked), "{}")
    replies = [t for t, _ in await say(engine, redis, queue, telegram, "/status")]
    assert replies[0].startswith("Attendance · updated") and replies[-1] == templates.syncing()
    [job] = await jobs(sessions, linked)
    assert job.trigger == "bot_open"
    again = [t for t, _ in await say(engine, redis, queue, telegram, "/today")]
    assert templates.syncing() not in again  # the same job, already watched
    assert len(await jobs(sessions, linked)) == 1


async def test_fresh_data_starts_no_sync(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # SYNC-10
    await seed(sessions, linked)  # synced 1 h ago
    await redis.set(token_key(linked), "{}")
    replies = [t for t, _ in await say(engine, redis, queue, telegram, "/status")]
    assert templates.syncing() not in replies
    assert await jobs(sessions, linked) == []


async def test_help_never_starts_a_sync(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # SYNC-10: only data replies
    await seed(sessions, linked, synced_ago=timedelta(hours=3))
    await redis.set(token_key(linked), "{}")
    await say(engine, redis, queue, telegram, "/help")
    assert await jobs(sessions, linked) == []


# --- /settings (BOT-19) ---------------------------------------------------------------------------


async def test_settings_shows_toggles(
    linked: uuid.UUID, engine: AsyncEngine, redis: Redis, queue: ArqRedis, telegram: FakeTelegram
) -> None:  # BOT-19, UI-UX §6.2
    [(text, keyboard)] = await say(engine, redis, queue, telegram, "/settings")
    assert text == "Settings\n\nAlerts: on\nMorning briefing (07:30): off"
    labels = [[b["text"] for b in row] for row in keyboard["inline_keyboard"]]
    assert labels == [["Turn alerts off", "Turn briefing on"], ["Disconnect Telegram"]]


async def link_flags(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> tuple[bool, bool] | None:
    async with sessions() as db:
        row = await db.get(TelegramLink, user_id)
        return None if row is None else (row.alerts_on, row.briefing_on)


async def test_toggles_edit_the_message_in_place(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-19
    await tap(engine, redis, queue, telegram, "set:alerts")
    assert await link_flags(sessions, linked) == (False, False)
    await tap(engine, redis, queue, telegram, "set:brief")
    assert await link_flags(sessions, linked) == (False, True)
    message_id, text, keyboard = telegram.edited[-1]
    assert message_id == 77
    assert text == "Settings\n\nAlerts: off\nMorning briefing (07:30): on"
    assert [b["text"] for b in keyboard["inline_keyboard"][0]] == [
        "Turn alerts on",
        "Turn briefing off",
    ]
    assert telegram.sent == []


async def test_disconnect_asks_first(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-19
    await tap(engine, redis, queue, telegram, "set:disc")
    assert telegram.edited[-1][1:] == (
        templates.disconnect_confirm(),
        templates.disconnect_keyboard(),
    )
    await tap(engine, redis, queue, telegram, "set:disc:no")
    assert telegram.edited[-1][1].startswith("Settings")
    assert await link_flags(sessions, linked) is not None
    await tap(engine, redis, queue, telegram, "set:disc")
    await tap(engine, redis, queue, telegram, "set:disc:yes")
    assert telegram.edited[-1][1:] == (templates.disconnected(), None)
    assert await link_flags(sessions, linked) is None
    assert (await say(engine, redis, queue, telegram, "/status"))[0][0] == templates.unlinked(WEB)


async def test_status_button(
    linked: uuid.UUID,
    sessions: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    telegram: FakeTelegram,
) -> None:  # BOT-10: [Status] under the follow-up
    await seed(sessions, linked)
    await tap(engine, redis, queue, telegram, "st")
    assert telegram.sent[0][1].startswith("Attendance · updated 8:30 AM")

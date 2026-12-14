"""Bot read commands (SRS BOT-05, BOT-06, BOT-09, BOT-17; UI-UX §6, §8; P6-03 part 1)."""

# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811

import uuid
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.bot import templates
from app.bot.models import Update
from app.db.models import AcademicTerm, Attendance, ErpLink, Subject, TelegramLink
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
CHAT = 2001


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str, Any]] = []

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append((chat_id, text, reply_markup))
        return {}

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        return None


@pytest.fixture
async def chat(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> tuple[httpx.AsyncClient, uuid.UUID]:
    """A student whose Telegram chat CHAT is linked."""
    _client, user_id = student
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=CHAT))
    return student


async def ask(engine: AsyncEngine, redis: Redis, text: str) -> list[tuple[str, Any]]:
    telegram = FakeTelegram()
    message = {"message_id": 1, "date": 1, "chat": {"id": CHAT, "type": "private"}, "text": text}
    async with AsyncSession(engine, expire_on_commit=False) as db:
        ctx = bot.BotContext(db=db, redis=redis, telegram=telegram, web_url=WEB, tz="Asia/Kolkata")  # type: ignore[arg-type]
        await bot.handle(ctx, Update.model_validate({"update_id": 1, "message": message}))
    return [(text_, markup) for _chat, text_, markup in telegram.sent]


async def texts(engine: AsyncEngine, redis: Redis, text: str) -> list[str]:
    return [t for t, _ in await ask(engine, redis, text)]


# --- Menu and help (BOT-05) ---------------------------------------------------------------


async def test_every_reply_ends_with_the_menu(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-05
    await seed(sessions, chat[1])
    for command in ("/status", "/today", "/semester", "/help", "/start", "hello"):
        replies = await ask(engine, redis, command)
        assert replies, command
        assert all(markup == templates.menu() for _, markup in replies), command


def test_menu_matches_ui_ux() -> None:  # BOT-05, UI-UX §6.1
    rows = [[b["text"] for b in row] for row in templates.menu()["keyboard"]]
    assert rows == [["📊 Status", "📅 Today"], ["🎯 Bunk", "🗓 Plan"], ["📈 Semester", "🔄 Sync"]]
    assert templates.menu()["is_persistent"] is True


async def test_menu_buttons_work_like_commands(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # UI-UX §6.1
    await seed(sessions, chat[1])
    assert await texts(engine, redis, "📊 Status") == await texts(engine, redis, "/status")
    assert await texts(engine, redis, "📈 Semester") == await texts(engine, redis, "/semester")


async def test_help(chat: Any, engine: AsyncEngine, redis: Redis) -> None:  # BOT-05
    assert await texts(engine, redis, "/help") == [templates.help_text()]


async def test_commands_not_built_yet_are_not_understood(
    chat: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-05 (/sync and /settings arrive in P6-03 part 3, free text in P6-04)
    for text in ("/sync", "🔄 Sync", "/settings", "/nonsense", "can I bunk OS"):
        assert await texts(engine, redis, text) == [templates.not_understood()]


# --- /status (BOT-06) ----------------------------------------------------------------------


async def test_status_matches_the_api(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-06
    client, user_id = chat
    await seed(sessions, user_id)
    api = (await client.get("/api/v1/attendance")).json()
    [reply] = await texts(engine, redis, "/status")

    assert reply.startswith("Attendance · updated 8:30 AM\n")  # fake clock 09:30, synced 1 h ago
    body = reply.split("<pre>")[1].split("</pre>")[0].splitlines()
    assert len(body) == len(api["subjects"])

    def expected_hint(s: dict[str, Any]) -> str:
        return {
            "BELOW": f"attend {s['must_attend']} more",
            "EDGE": "no skips left",
            "OK": f"can skip {s['can_skip_now']}",
            "NO_CLASSES": "no classes yet",
        }[s["status"]]

    for line, s in zip(body, api["subjects"], strict=True):  # same order as the API
        assert s["status"].replace("NO_CLASSES", "NONE") in line
        assert f"{s['present']}/{s['total']}" in line
        assert line.endswith(expected_hint(s))
        if s["percent_tenths"] is not None:
            assert templates.pct(s["percent_tenths"]) in line
    assert reply.endswith(f"Overall {templates.pct(api['overall_tenths'])} (for information only)")
    assert "OS" in body[1] and "CN" in body[0]  # short forms (UI-UX §6.3)


async def test_status_warns_when_stale(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-06, UI-UX §6.2
    await seed(sessions, chat[1], synced_ago=timedelta(hours=7))
    [reply] = await texts(engine, redis, "/status")
    assert reply.startswith("⚠️ This data is 7 hours old. Tap 🔄 Sync to refresh.\n")


async def test_long_status_is_split_by_status(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # UI-UX §6.3: replies stay under 25 lines
    user_id = chat[1]
    await seed(sessions, user_id)
    async with sessions.begin() as db:
        for i in range(30):
            subject = Subject(
                user_id=user_id, course_code=f"EX{i:03d}", name=f"Extra {i}", semester_no=5
            )
            db.add(subject)
            await db.flush()
            synced = await db.scalar(
                Attendance.__table__.select().with_only_columns(Attendance.synced_at).limit(1)
            )
            db.add(Attendance(subject_id=subject.id, present=9, total=10, synced_at=synced))
    replies = await texts(engine, redis, "/status")
    assert len(replies) > 1
    assert all(len(r.splitlines()) <= templates.MAX_LINES for r in replies)
    assert replies[0].startswith("Attendance · updated")
    assert replies[-1].endswith("(for information only)")


async def test_subject_names_are_escaped(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # A-60: HTML parse mode
    user_id = chat[1]
    await seed(sessions, user_id)
    async with sessions.begin() as db:
        await db.execute(update(Subject).where(Subject.course_code == "CS599").values(name="<b>&x"))
    [reply] = await texts(engine, redis, "/status")
    assert "&lt;b&gt;&amp;x" in reply and "<b>" not in reply


# --- Next steps (BOT-17) ---------------------------------------------------------------------


async def test_erp_not_linked(chat: Any, engine: AsyncEngine, redis: Redis) -> None:  # BOT-17
    for command in ("/status", "/today", "/semester"):
        assert await texts(engine, redis, command) == [templates.erp_not_linked(WEB)]


async def test_first_sync_running(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-17
    async with sessions.begin() as db:
        db.add(
            ErpLink(
                user_id=chat[1],
                erp_username="u",
                erp_user_id="x",
                erp_student_id="1",
                status="active",
                semester_no=5,
            )
        )
    for command in ("/status", "/today", "/semester"):
        assert await texts(engine, redis, command) == [templates.first_sync_running()]


# --- /today ---------------------------------------------------------------------------------


async def test_today_marks_safe_skips(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-05, BR-11
    await seed(sessions, chat[1])
    [reply] = await texts(engine, redis, "/today")
    assert reply.startswith("Today · Mon 5 Oct\n")
    lines = reply.split("<pre>")[1].split("</pre>")[0].splitlines()
    assert lines[0].startswith("09:00  OS") and lines[0].endswith("❌ attend (below 75%)")
    assert lines[1].startswith("11:00  DS") and lines[1].endswith("✅ safe to skip")


async def test_today_without_classes(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # UI-UX §6.2
    await seed(sessions, chat[1], calendar_to=date(2026, 10, 4))
    assert await texts(engine, redis, "/today") == ["No classes today."]


# --- /semester (BOT-09) -------------------------------------------------------------------------


async def test_semester_matches_the_api(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-09
    client, user_id = chat
    await seed(sessions, user_id)
    api = (await client.get("/api/v1/attendance/semester")).json()
    [reply] = await texts(engine, redis, "/semester")
    assert reply.startswith("Until semester end (16 Oct) · estimated from your weekly timetable")
    lines = reply.split("<pre>")[1].split("</pre>")[0].splitlines()
    assert len(lines) == len(api["subjects"])
    for line, s in zip(lines, api["subjects"], strict=True):
        if s["schedule_unknown"]:
            assert line.endswith("not on the timetable yet")
        elif s["skips_left_semester"] == "CANNOT_RECOVER":
            assert "can't reach 75% even attending all" in line
        else:
            assert line.endswith(f"can skip about {s['skips_left_semester']}")


async def test_semester_without_term(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-09, UI-UX §8
    await seed(sessions, chat[1], term=None)
    assert await texts(engine, redis, "/semester") == [templates.term_not_set()]


async def test_semester_with_too_little_history(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-09, UI-UX §8
    await seed(sessions, chat[1], calendar_from=date(2026, 10, 2))
    assert await texts(engine, redis, "/semester") == [templates.not_enough_timetable()]


# --- Failures -----------------------------------------------------------------------------------


async def test_unexpected_error_gets_a_friendly_reply(
    chat: Any, engine: AsyncEngine, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:  # UI-UX §8
    async def broken(*_args: Any) -> list[str]:
        raise RuntimeError("boom")

    monkeypatch.setitem(bot.COMMANDS, "/status", broken)
    assert await texts(engine, redis, "/status") == [templates.internal_error()]


async def test_deleted_term_and_unlink_do_not_crash(
    chat: Any, sessions: async_sessionmaker[AsyncSession], engine: AsyncEngine, redis: Redis
) -> None:  # BOT-12 after disconnect
    await seed(sessions, chat[1])
    async with sessions.begin() as db:
        await db.execute(delete(AcademicTerm))
        await db.execute(delete(TelegramLink))
    assert await texts(engine, redis, "/status") == [templates.unlinked(WEB)]

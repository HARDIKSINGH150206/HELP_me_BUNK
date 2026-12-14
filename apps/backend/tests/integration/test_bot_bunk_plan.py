"""/bunk and /plan in the bot (SRS BOT-07, BOT-08, ATT-03; UI-UX §6.2; P6-03 part 2)."""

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
from app.core import clock
from app.db.models import TelegramLink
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
CHAT = 3001


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.answered: list[tuple[str, str | None]] = []

    async def send_message(
        self, chat_id: int, text: str, reply_markup: Any = None
    ) -> dict[str, Any]:
        self.sent.append((text, reply_markup))
        return {}

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.answered.append((callback_query_id, text))


@pytest.fixture
async def linked(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> tuple[httpx.AsyncClient, dict[str, uuid.UUID]]:
    client, user_id = student
    ids = await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=CHAT))
    return client, ids


async def run(engine: AsyncEngine, redis: Redis, raw: dict[str, Any]) -> FakeTelegram:
    telegram = FakeTelegram()
    async with AsyncSession(engine, expire_on_commit=False) as db:
        ctx = bot.BotContext(db=db, redis=redis, telegram=telegram, web_url=WEB, tz="Asia/Kolkata")  # type: ignore[arg-type]
        await bot.handle(ctx, Update.model_validate(raw))
    return telegram


def _message(text: str) -> dict[str, Any]:
    return {
        "message_id": 1,
        "date": int(clock.now()),
        "chat": {"id": CHAT, "type": "private"},
        "text": text,
    }


async def say(engine: AsyncEngine, redis: Redis, text: str) -> list[tuple[str, Any]]:
    return (await run(engine, redis, {"update_id": 1, "message": _message(text)})).sent


async def tap(engine: AsyncEngine, redis: Redis, data: str, age_s: int = 0) -> FakeTelegram:
    msg = _message("")
    msg["date"] = int(clock.now()) - age_s
    raw = {
        "update_id": 2,
        "callback_query": {"id": "cb", "from": {"id": CHAT}, "message": msg, "data": data},
    }
    return await run(engine, redis, raw)


def buttons(markup: Any) -> list[list[tuple[str, str]]]:
    return [[(b["text"], b["callback_data"]) for b in row] for row in markup["inline_keyboard"]]


async def api_simulate(client: httpx.AsyncClient, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/api/v1/attendance/simulate", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


# --- /bunk (BOT-07) ----------------------------------------------------------------------------


async def test_bunk_shows_subject_buttons_two_per_row(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-07
    _client, ids = linked
    [(text, markup)] = await say(engine, redis, "/bunk")
    assert text == templates.which_subject()
    rows = buttons(markup)
    assert all(len(row) <= 2 for row in rows)
    flat = dict(b for row in rows for b in row)
    assert flat["OS"] == f"bk:{ids['CS501'].hex}"
    assert len(flat) == 5
    assert (await say(engine, redis, "🎯 Bunk"))[0][0] == templates.which_subject()  # menu button


async def test_bunk_safe_subject_matches_the_api(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-07, ATT-03
    client, ids = linked
    api = (await api_simulate(client, {"subject_id": str(ids["CS502"]), "count": 1}))["results"][0]
    [(text, markup)] = await say(engine, redis, "/bunk ds")
    lines = text.splitlines()
    assert lines[0] == "✅ Safe to skip DS."
    assert lines[1] == (
        f"{templates.pct(api['before_tenths'])} → {templates.pct(api['after_tenths'])} "
        f"({api['present_after']}/{api['total_after']})"
    )
    assert lines[1] == "82.1% → 80.0% (32/40)"  # UI-UX §6.2 example
    assert lines[2] == f"You can still skip {api['can_skip_after']} more after this."
    tomorrow = clock.now_ist().date().toordinal() + 1
    labels = [b for row in buttons(markup) for b in row]
    assert labels[0][0] == "Tomorrow's classes" and labels[1] == ("Another subject", "bkl")
    assert labels[0][1].endswith(clock.now_ist().date().fromordinal(tomorrow).strftime("%Y%m%d"))


async def test_bunk_below_subject_matches_the_api(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-07, ATT-03
    client, ids = linked
    api = (await api_simulate(client, {"subject_id": str(ids["CS501"]), "count": 1}))["results"][0]
    [(text, _)] = await say(engine, redis, "/bunk Operating Systems")
    lines = text.splitlines()
    assert lines[0] == "❌ Not safe to skip OS. It's already below 75%."
    assert lines[1] == "74.3% → 72.2% (26/36)"  # UI-UX §6.2 example
    must = api["must_attend_after"]
    assert lines[2] == f"You'd then need to attend the next {must} OS classes to get back to 75%."


async def test_bunk_a_day_covers_that_days_classes(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-07
    client, _ids = linked
    api = await api_simulate(client, {"from": "2026-10-07", "to": "2026-10-07"})
    os_ = next(r for r in api["results"] if r["course_code"] == "CS501")
    [(text, _)] = await say(engine, redis, "/bunk os wed")
    assert text.splitlines()[0].startswith("❌ Not safe to skip OS on Wed 7 Oct.")
    assert f"({os_['present_after']}/{os_['total_after']})" in text
    [(none, _)] = await say(engine, redis, "/bunk os sat")
    assert none == "No OS classes on Sat 10 Oct."


async def test_bunk_unknown_and_ambiguous_subjects(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-07, UI-UX §6.2
    [(text, markup)] = await say(engine, redis, "/bunk physics")
    assert text == templates.unknown_subject("physics")
    assert len([b for row in buttons(markup) for b in row]) == 5
    [(text, markup)] = await say(engine, redis, "/bunk comp tomorrow")
    assert text == templates.which_one()
    picked = [b for row in buttons(markup) for b in row]
    assert sorted(label for label, _ in picked) == ["CD", "CN"]
    assert all(data.endswith(":20261006") for _, data in picked)  # the day is kept


async def test_bunk_buttons(linked: Any, engine: AsyncEngine, redis: Redis) -> None:  # BOT-07
    _client, ids = linked
    telegram = await tap(engine, redis, f"bk:{ids['CS502'].hex}")
    assert telegram.answered == [("cb", None)]
    assert telegram.sent[0][0].startswith("✅ Safe to skip DS.")
    telegram = await tap(engine, redis, "bkl")
    assert telegram.sent[0][0] == templates.which_subject()
    telegram = await tap(engine, redis, f"bk:{ids['CS501'].hex}:20261009")
    assert telegram.sent[0][0] == "No OS classes on Fri 9 Oct."


async def test_old_buttons_expire(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # UI-UX §6.3
    _client, ids = linked
    telegram = await tap(engine, redis, f"bk:{ids['CS502'].hex}", age_s=templates.BUTTON_TTL_S + 1)
    assert telegram.answered == [("cb", templates.button_expired())]
    assert telegram.sent == []


async def test_buttons_from_an_unlinked_chat(
    student: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-12
    telegram = await tap(engine, redis, "bkl")
    assert telegram.sent == [(templates.unlinked(WEB), None)]


# --- /plan (BOT-08) ----------------------------------------------------------------------------


async def test_plan_offers_the_preset_buttons(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-08
    [(text, markup)] = await say(engine, redis, "/plan")
    assert text == templates.which_days()
    assert [label for row in buttons(markup) for label, _ in row] == [
        "Today",
        "Tomorrow",
        "Next 3 days",
        "This week",
        "Pick dates",
    ]


async def test_plan_this_week_matches_the_api(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-08, ATT-03
    client, _ids = linked
    api = await api_simulate(client, {"from": "2026-10-05", "to": "2026-10-11"})
    [(text, markup)] = (await tap(engine, redis, "pl:week")).sent
    assert markup == templates.menu()
    lines = text.splitlines()
    assert lines[0] == "Plan: Mon 5 Oct \u2013 Sun 11 Oct"
    s = api["summary"]
    assert lines[1] == f"{s['stay_ok']} of {s['total_affected']} subjects stay above 75%."
    rows = text.split("<pre>")[1].split("</pre>")[0].splitlines()
    assert len(rows) == len(api["results"])
    for row, r in zip(rows, api["results"], strict=True):
        assert f"miss {r['classes_missed']}" in row
        if r["status_after"] == "BELOW":
            assert row.endswith(f"attend {r['must_attend_after']} after") or row.endswith(
                "can't recover"
            )
    assert "No classes: " in text  # CS504 and CS599 have no classes this week


async def test_pick_dates_then_type_a_range(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-08
    telegram = await tap(engine, redis, "pl:pick")
    assert telegram.sent[0][0] == templates.pick_dates()
    [(text, _)] = await say(engine, redis, "6-10 to 7-10")
    assert text.startswith("Plan: Tue 6 Oct \u2013 Wed 7 Oct\n")
    [(same, _)] = await say(engine, redis, "/plan 6-10 to 7-10")
    assert same == text


async def test_plan_day_without_classes(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-08
    [(text, _)] = await say(engine, redis, "/plan 10-10")
    assert text == "Plan: Sat 10 Oct\nNo classes on these days."


async def test_plan_outside_the_semester_explains(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # ATT-03
    [(text, _)] = await say(engine, redis, "/plan 20-10 to 21-10")
    assert text == "Pick dates within the semester."


async def test_plan_with_unreadable_dates(
    linked: Any, engine: AsyncEngine, redis: Redis
) -> None:  # BOT-08
    [(text, _)] = await say(engine, redis, "/plan sometime")
    assert text == templates.pick_dates()

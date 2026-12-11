# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811
"""Calendar routes on a real Postgres and Redis.

SRS ATT-04, BR-11, OPS-06; A-54. Shares the invented student from
test_attendance_routes: Monday 5 Oct 2026, 09:30 IST; Mon OS 09:00 + DBMS
11:00, Wed OS 09:00, Fri CN 10:00; OS 26/35 (BELOW), DBMS 32/39.
"""

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.attendance import rules
from app.core import clock
from app.db.models import CalendarEntry, Holiday, TermHoliday, User
from tests.integration.test_attendance_routes import (  # noqa: F401 (fixtures)
    TODAY,
    app,
    clean,
    mode,
    queue,
    seed,
    sessions,
    student,
)

pytestmark = pytest.mark.integration

Student = tuple[httpx.AsyncClient, uuid.UUID]
Sessions = async_sessionmaker[AsyncSession]


async def get(client: httpx.AsyncClient, url: str, status: int = 200) -> dict[str, Any]:
    response = await client.get(url)
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


async def add_block(
    sessions: Sessions,
    user_id: uuid.UUID,
    day: date,
    start: time,
    label: str,
    subject_id: uuid.UUID | None,
) -> None:
    starts_at = datetime.combine(day, start, clock.IST)
    async with sessions.begin() as db:
        db.add(
            CalendarEntry(
                user_id=user_id,
                day=day,
                subject_id=subject_id,
                erp_time_table_id=f"extra-{label}-{start.hour}",
                label=label,
                starts_at=starts_at,
                ends_at=starts_at + timedelta(hours=1),
            )
        )


# --- ATT-04 -----------------------------------------------------------------------


async def test_today_lists_classes_in_time_order_with_marks(
    student: Student, sessions: Sessions
) -> None:  # ATT-04, BR-11
    client, user_id = student
    await seed(sessions, user_id)
    body = await get(client, "/api/v1/calendar/today")
    assert (body["day"], body["holiday"]) == ("2026-10-05", None)
    classes = [(c["course_code"], c["safe_to_skip"], c["subject_status"]) for c in body["classes"]]
    # OS is BELOW: not safe. DBMS can skip 3: safe. Started classes are still listed (A-54).
    assert classes == [("CS501", False, "BELOW"), ("CS502", True, "OK")]
    first = body["classes"][0]
    assert first["name"] == "Operating Systems"
    assert first["starts_at"] == "2026-10-05T09:00:00+05:30"


async def test_two_classes_with_one_skip_left(
    student: Student, sessions: Sessions
) -> None:  # ATT-04, BR-11 (SRS verify)
    client, user_id = student
    ids = await seed(sessions, user_id)
    async with sessions.begin() as db:
        await db.execute(update(User).where(User.id == user_id).values(target_pct=80))
    assert rules.can_skip_now(32, 39, 80) == 1
    await add_block(sessions, user_id, TODAY, time(14), "CS502", ids["CS502"])
    body = await get(client, "/api/v1/calendar/today")
    dbms = [c["safe_to_skip"] for c in body["classes"] if c["course_code"] == "CS502"]
    assert dbms == [True, False]


async def test_unmatched_block_has_no_mark(student: Student, sessions: Sessions) -> None:  # ATT-04
    client, user_id = student
    await seed(sessions, user_id)
    await add_block(sessions, user_id, TODAY, time(15), "XX999", None)
    [extra] = [
        c
        for c in (await get(client, "/api/v1/calendar/today"))["classes"]
        if c["course_code"] == "XX999"
    ]
    assert (extra["subject_id"], extra["name"], extra["safe_to_skip"], extra["subject_status"]) == (
        None,
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    ("erp_name", "expected"), [("Gandhi Jayanti", "Gandhi Jayanti"), (None, "Holiday")]
)
async def test_erp_holiday_today(
    student: Student, sessions: Sessions, erp_name: str | None, expected: str
) -> None:  # ATT-04
    client, user_id = student
    await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(Holiday(user_id=user_id, day=TODAY, name=erp_name))
    body = await get(client, "/api/v1/calendar/today")
    assert (body["holiday"], body["classes"]) == (expected, [])


async def test_term_holiday_today_counts_as_a_holiday(
    student: Student, sessions: Sessions
) -> None:  # OPS-06
    client, user_id = student
    ids = await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(TermHoliday(term_id=ids["term"], day=TODAY, name="Internal exams"))
    body = await get(client, "/api/v1/calendar/today")
    assert (body["holiday"], body["classes"]) == ("Internal exams", [])


async def test_no_classes_today(student: Student, sessions: Sessions) -> None:  # ATT-04
    client, user_id = student
    await seed(sessions, user_id, calendar_to=TODAY - timedelta(days=1))
    assert await get(client, "/api/v1/calendar/today") == {
        "day": "2026-10-05",
        "holiday": None,
        "classes": [],
    }


# --- GET /calendar ----------------------------------------------------------------


async def test_range_lists_published_classes_and_holidays(
    student: Student, sessions: Sessions
) -> None:  # UI-UX §4.5, A-54
    client, user_id = student
    await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(Holiday(user_id=user_id, day=date(2026, 10, 7), name="ERP holiday"))
    body = await get(client, "/api/v1/calendar?from=2026-10-05&to=2026-10-16")
    assert (body["from"], body["to"]) == ("2026-10-05", "2026-10-16")
    # Wed 7 is a holiday; nothing is published after Fri 9 (no estimates, D-10).
    assert [(c["starts_at"][:10], c["course_code"]) for c in body["classes"]] == [
        ("2026-10-05", "CS501"),
        ("2026-10-05", "CS502"),
        ("2026-10-09", "CS503"),
    ]
    assert body["holidays"] == [{"day": "2026-10-07", "name": "ERP holiday"}]


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("from=2026-10-09&to=2026-10-08", "to"),
        ("from=2026-10-01&to=2026-11-01", "to"),  # 32 days
        ("from=2026-10-01", "to"),
        ("from=nope&to=2026-10-08", "from"),
    ],
)
async def test_range_validation(
    student: Student, sessions: Sessions, query: str, field: str
) -> None:  # A-54
    client, user_id = student
    await seed(sessions, user_id)
    body = await get(client, f"/api/v1/calendar?{query}", status=422)
    assert field in body["error"]["fields"]


@pytest.mark.parametrize(
    "url", ["/api/v1/calendar/today", "/api/v1/calendar?from=2026-10-05&to=2026-10-06"]
)
async def test_calendar_needs_a_linked_erp(student: Student, url: str) -> None:  # ATT-04
    client, _ = student
    assert (await get(client, url, status=409))["error"]["code"] == "ERP_NOT_LINKED"

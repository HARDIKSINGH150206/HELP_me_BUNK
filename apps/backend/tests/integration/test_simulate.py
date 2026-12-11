# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811
"""POST /attendance/simulate on a real Postgres and Redis.

SRS ATT-03, BR-10, BR-12, OPS-06, OPS-07; D-10; A-53. Shares the invented
student from test_attendance_routes: Monday 5 Oct 2026, 09:30 IST; term
1 Aug to Fri 16 Oct; Mon OS 09:00 + DBMS 11:00, Wed OS 09:00, Fri CN 10:00.
"""

import uuid
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.attendance import rules
from app.db.models import Holiday, TermHoliday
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

SIMULATE = "/api/v1/attendance/simulate"
Student = tuple[httpx.AsyncClient, uuid.UUID]
Sessions = async_sessionmaker[AsyncSession]


async def post(
    client: httpx.AsyncClient, body: dict[str, Any], status: int = 200
) -> dict[str, Any]:
    response = await client.post(SIMULATE, json=body)
    assert response.status_code == status, response.text
    out: dict[str, Any] = response.json()
    return out


def by_code(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["course_code"]: r for r in body["results"]}


def unaffected(body: dict[str, Any]) -> list[str]:
    return [u["course_code"] for u in body["unaffected"]]


# --- Skip a subject's next classes (BR-10) ---------------------------------------


async def test_worked_example_dbms_skip_1(student: Student, sessions: Sessions) -> None:  # ATT-03
    client, user_id = student
    ids = await seed(sessions, user_id)
    body = await post(client, {"subject_id": str(ids["CS502"]), "count": 1})
    [dbms] = body["results"]
    assert (dbms["before_percent"], dbms["after_percent"]) == ("82.1", "80.0")
    assert (dbms["present_after"], dbms["total_after"]) == (32, 40)
    assert (dbms["status_after"], dbms["can_skip_after"]) == ("OK", 2)
    assert dbms["recovery_possible"] is True  # R = 2
    assert dbms["estimated"] is True
    assert unaffected(body) == ["CS504", "CS503", "CS599", "CS501"]  # by name
    assert body["summary"] == {"stay_ok": 1, "total_affected": 1}
    assert body["projection_status"] == "ESTIMATED"


async def test_worked_example_os_skip_1(student: Student, sessions: Sessions) -> None:  # ATT-03
    client, user_id = student
    ids = await seed(sessions, user_id)
    [os_] = (await post(client, {"subject_id": str(ids["CS501"]), "count": 1}))["results"]
    assert (os_["after_percent"], os_["status_after"], os_["must_attend_after"]) == (
        "72.2",
        "BELOW",
        4,
    )
    # R = 3: attending the other 2 can't make up 4 (BR-10).
    assert os_["recovery_possible"] is False


async def test_skipping_more_than_remain_is_rejected(
    student: Student, sessions: Sessions
) -> None:  # BR-10
    client, user_id = student
    ids = await seed(sessions, user_id)
    body = await post(client, {"subject_id": str(ids["CS502"]), "count": 3}, status=422)
    assert body["error"]["fields"] == {"count": "more_than_remaining"}


async def test_unknown_schedule_gives_unknown_recovery(
    student: Student, sessions: Sessions
) -> None:  # BR-10
    client, user_id = student
    ids = await seed(sessions, user_id)
    [elective] = (await post(client, {"subject_id": str(ids["CS599"]), "count": 5}))["results"]
    assert elective["recovery_possible"] is None
    assert elective["estimated"] is False
    assert (elective["total_after"], elective["status_after"]) == (5, "BELOW")


async def test_another_students_subject_is_not_found(
    student: Student, sessions: Sessions
) -> None:  # AUTHZ-02
    client, user_id = student
    await seed(sessions, user_id)
    body = await post(client, {"subject_id": str(uuid.uuid4()), "count": 1}, status=404)
    assert body["error"]["code"] == "NOT_FOUND"


# --- Skip a date range (BR-12) ----------------------------------------------------


def days(first: date, last: date) -> dict[str, str]:
    return {"from": first.isoformat(), "to": last.isoformat()}


async def test_range_affecting_dbms_and_os(student: Student, sessions: Sessions) -> None:  # ATT-03
    client, user_id = student
    await seed(sessions, user_id)
    monday = date(2026, 10, 12)  # after the published week: estimated classes
    body = await post(client, days(monday, monday))
    assert body["summary"] == {"stay_ok": 1, "total_affected": 2}
    results = by_code(body)
    assert list(results) == ["CS501", "CS502"]  # BELOW first
    assert (results["CS501"]["classes_missed"], results["CS502"]["classes_missed"]) == (1, 1)
    assert all(r["estimated"] for r in body["results"])
    assert unaffected(body) == ["CS504", "CS503", "CS599"]


async def test_range_counts_published_then_estimated_classes(
    student: Student, sessions: Sessions
) -> None:  # BR-12
    client, user_id = student
    await seed(sessions, user_id)
    # Wed 7 OS, Fri 9 CN (published); Mon 12 OS + DBMS, Wed 14 OS (estimated).
    results = by_code(await post(client, days(date(2026, 10, 7), date(2026, 10, 14))))
    assert {c: r["classes_missed"] for c, r in results.items()} == {
        "CS501": 3,
        "CS502": 1,
        "CS503": 1,
    }
    os_ = results["CS501"]
    expected = rules.simulate(26, 35, 3, remaining=3)
    assert (os_["after_tenths"], os_["must_attend_after"]) == (
        expected.display_tenths,
        expected.must_attend,
    )
    assert os_["recovery_possible"] is expected.recovery_possible is False


async def test_today_counts_only_classes_still_to_come(
    student: Student, sessions: Sessions
) -> None:  # BR-12
    client, user_id = student
    await seed(sessions, user_id)
    # 09:30: OS 09:00 has started; only DBMS 11:00 is left today.
    body = await post(client, days(TODAY, TODAY))
    assert list(by_code(body)) == ["CS502"]
    assert by_code(body)["CS502"]["estimated"] is True  # recovery depends on R


async def test_holidays_in_the_range_skip_nothing(
    student: Student, sessions: Sessions
) -> None:  # BR-12, OPS-06
    client, user_id = student
    ids = await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(Holiday(user_id=user_id, day=date(2026, 10, 7), name="ERP holiday"))
        db.add(TermHoliday(term_id=ids["term"], day=date(2026, 10, 9), name="Exam day"))
    body = await post(client, days(date(2026, 10, 7), date(2026, 10, 9)))
    assert body["results"] == []
    assert body["summary"] == {"stay_ok": 0, "total_affected": 0}
    assert len(body["unaffected"]) == 5


@pytest.mark.parametrize(
    ("first", "last", "field", "reason"),
    [
        (TODAY - timedelta(days=1), TODAY, "from", "in_past"),
        (date(2026, 10, 9), date(2026, 10, 8), "to", "before_from"),
        (date(2026, 10, 6), date(2026, 10, 16), None, None),  # within the term: fine
        (date(2026, 10, 6), date(2026, 10, 17), "to", "after_semester_end"),
    ],
)
async def test_range_validation(
    student: Student,
    sessions: Sessions,
    first: date,
    last: date,
    field: str | None,
    reason: str | None,
) -> None:  # BR-12, UI-UX §4.6
    client, user_id = student
    await seed(sessions, user_id)
    if field is None:
        await post(client, days(first, last))
    else:
        body = await post(client, days(first, last), status=422)
        assert body["error"]["fields"] == {field: reason}


async def test_range_over_31_days_is_rejected(
    student: Student, sessions: Sessions
) -> None:  # UI-UX §4.6
    client, user_id = student
    await seed(sessions, user_id, term=(date(2026, 8, 1), date(2026, 12, 15)))
    await post(client, days(TODAY, TODAY + timedelta(days=30)))  # 31 days
    body = await post(client, days(TODAY, TODAY + timedelta(days=31)), status=422)
    assert body["error"]["fields"] == {"to": "range_too_long"}


# --- Without a semester projection (A-53) -----------------------------------------


async def test_without_a_term_the_plan_works_but_recovery_is_unknown(
    student: Student, sessions: Sessions
) -> None:  # ATT-03, OPS-07, A-53
    client, user_id = student
    await seed(sessions, user_id, term=None)
    body = await post(client, days(date(2026, 10, 7), date(2026, 10, 14)))
    assert body["projection_status"] == "TERM_NOT_SET"
    assert body["semester_end"] is None
    assert {c: r["classes_missed"] for c, r in by_code(body).items()} == {
        "CS501": 3,
        "CS502": 1,
        "CS503": 1,
    }
    assert all(r["recovery_possible"] is None for r in body["results"])
    assert body["summary"] == {"stay_ok": 1, "total_affected": 3}


async def test_with_little_history_recovery_is_unknown(
    student: Student, sessions: Sessions
) -> None:  # BR-08, A-53
    client, user_id = student
    start = TODAY - timedelta(days=5)
    ids = await seed(sessions, user_id, calendar_from=start, term=(start, date(2026, 12, 15)))
    body = await post(client, {"subject_id": str(ids["CS502"]), "count": 3})  # no R cap
    assert body["projection_status"] == "NOT_ENOUGH_TIMETABLE_DATA"
    assert body["results"][0]["recovery_possible"] is None


# --- Request shape and access -----------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"count": 1},
        {"subject_id": "not-a-uuid", "count": 1},
        {"from": "2026-10-06"},
        {"subject_id": str(uuid.uuid4()), "count": 0},
        {"from": "2026-10-06", "to": "2026-10-07", "extra": 1},
    ],
)
async def test_bad_bodies_are_rejected(
    student: Student, sessions: Sessions, body: dict[str, Any]
) -> None:  # ATT-03
    client, user_id = student
    await seed(sessions, user_id)
    assert (await post(client, body, status=422))["error"]["code"] == "VALIDATION_ERROR"


async def test_simulate_needs_a_linked_erp(student: Student) -> None:  # ATT-03
    client, _ = student
    body = await post(client, days(TODAY, TODAY), status=409)
    assert body["error"]["code"] == "ERP_NOT_LINKED"

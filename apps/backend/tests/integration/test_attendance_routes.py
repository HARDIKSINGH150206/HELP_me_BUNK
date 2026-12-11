"""Attendance read routes on a real Postgres and Redis.

SRS ATT-01, ATT-02, ATT-05, ATT-06, BR-08, BR-09, BR-15, OPS-06, OPS-07, SYNC-10; A-50, A-52.
All attendance data is invented (CLAUDE.md hard rule 1).
"""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx
import pytest
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.attendance import rules
from app.core import clock
from app.core.config import ApiSettings, get_settings
from app.core.erp_token import token_key
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.db.models import (
    AcademicTerm,
    Attendance,
    AttendanceSnapshot,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    TermHoliday,
    User,
)
from app.db.session import get_db
from app.main import create_app
from tests.conftest import FAKE_ENV
from tests.integration.conftest import FakeClock

pytestmark = pytest.mark.integration

ORIGIN = FAKE_ENV["APP_ORIGIN"]
PASSWORD = "a-long-test-passphrase"
SEMESTER = 5
# fake_clock: Monday 5 Oct 2026, 09:30 IST.
TODAY = date(2026, 10, 5)
# Invented subjects: (course code, name, present, total).
SUBJECTS = [
    ("CS501", "Operating Systems", 26, 35),  # 74.3%, BELOW, attend 1
    ("CS502", "Database Systems", 32, 39),  # 82.1%, OK, can skip 3
    ("CS503", "Computer Networks", 3, 10),  # 30.0%, BELOW
    ("CS504", "Compiler Design", 3, 4),  # 75.0%, EDGE
    ("CS599", "Open Elective", 0, 0),  # NO_CLASSES, not on the calendar
]
# Weekly timetable: Mon OS 09:00 + DBMS 11:00, Wed OS 09:00, Fri CN 10:00.
TIMETABLE = {
    0: [(time(9), "CS501"), (time(11), "CS502")],
    2: [(time(9), "CS501")],
    4: [(time(10), "CS503")],
}


@pytest.fixture
async def queue(redis: Redis) -> AsyncIterator[ArqRedis]:
    pool = await create_pool(RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"]))
    yield pool
    await pool.aclose()


@pytest.fixture
def mode() -> str:
    return "token_only"


@pytest.fixture(autouse=True)
async def clean(engine: AsyncEngine) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, academic_terms CASCADE"))
    yield
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, academic_terms CASCADE"))


@pytest.fixture
async def app(
    engine: AsyncEngine, redis: Redis, queue: ArqRedis, fake_clock: FakeClock, mode: str
) -> FastAPI:
    app = create_app()

    async def db() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    def settings() -> ApiSettings:
        return get_settings().model_copy(update={"ERP_CREDENTIAL_MODE": mode})

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_settings] = settings
    return app


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("192.0.2.1", 50000))
    return httpx.AsyncClient(
        transport=transport, base_url="https://test", headers={"Origin": ORIGIN}
    )


@pytest.fixture
async def student(
    app: FastAPI, sessions: async_sessionmaker[AsyncSession]
) -> AsyncIterator[tuple[httpx.AsyncClient, uuid.UUID]]:
    async with _client(app) as client:
        body = {
            "username": "student_1",
            "email": "student_1@example.test",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
        }
        assert (await client.post("/api/v1/auth/register", json=body)).status_code == 201
        async with sessions() as db:
            user_id = await db.scalar(select(User.id).where(User.username == "student_1"))
        assert user_id is not None
        yield client, user_id


def _now() -> datetime:
    return datetime.fromtimestamp(clock.now(), UTC)


async def seed(
    sessions: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    *,
    synced_ago: timedelta = timedelta(hours=1),
    calendar_from: date = TODAY - timedelta(days=14),
    calendar_to: date = date(2026, 10, 9),
    term: tuple[date, date] | None = (date(2026, 8, 1), date(2026, 10, 16)),
) -> dict[str, uuid.UUID]:
    """A linked student with invented subjects, attendance, calendar and term."""
    ids: dict[str, uuid.UUID] = {}
    async with sessions.begin() as db:
        db.add(
            ErpLink(
                user_id=user_id,
                erp_username="seed-student",
                erp_user_id=f"seed-{user_id}",
                erp_student_id="1",
                status="active",
                semester_no=SEMESTER,
                last_ok_at=_now() - synced_ago,
            )
        )
        for code, name, present, total in SUBJECTS:
            subject = Subject(user_id=user_id, course_code=code, name=name, semester_no=SEMESTER)
            db.add(subject)
            await db.flush()
            ids[code] = subject.id
            db.add(
                Attendance(
                    subject_id=subject.id,
                    present=present,
                    total=total,
                    synced_at=_now() - synced_ago,
                )
            )
        day = calendar_from
        while day <= calendar_to:
            for start, code in TIMETABLE.get(day.weekday(), []):
                starts_at = datetime.combine(day, start, clock.IST)
                db.add(
                    CalendarEntry(
                        user_id=user_id,
                        day=day,
                        subject_id=ids[code],
                        erp_time_table_id=f"{code}-{start.hour}",
                        label=code,
                        starts_at=starts_at,
                        ends_at=starts_at + timedelta(hours=1),
                    )
                )
            day += timedelta(days=1)
        if term is not None:
            row = AcademicTerm(semester_no=SEMESTER, starts_on=term[0], ends_on=term[1])
            db.add(row)
            await db.flush()
            ids["term"] = row.id
    return ids


# --- ERP not linked ---------------------------------------------------------------


@pytest.mark.parametrize("path", ["", "/semester", "/history"])
async def test_attendance_needs_a_linked_erp(
    student: tuple[httpx.AsyncClient, uuid.UUID], path: str
) -> None:  # ATT-01, ATT-02, ATT-05
    client, _ = student
    response = await client.get(f"/api/v1/attendance{path}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ERP_NOT_LINKED"


@pytest.mark.parametrize("path", ["", "/semester", "/history"])
async def test_attendance_needs_a_session(app: FastAPI, path: str) -> None:  # AUTHZ-01
    async with _client(app) as anonymous:
        assert (await anonymous.get(f"/api/v1/attendance{path}")).status_code == 401


# --- ATT-01 -----------------------------------------------------------------------


async def test_attendance_matches_the_calculator_and_is_sorted(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-01, BR-01..06
    client, user_id = student
    await seed(sessions, user_id)
    body = (await client.get("/api/v1/attendance")).json()

    assert [s["course_code"] for s in body["subjects"]] == [
        "CS503",  # BELOW, Computer Networks
        "CS501",  # BELOW, Operating Systems
        "CS504",  # EDGE
        "CS502",  # OK
        "CS599",  # NO_CLASSES
    ]
    by_code = {s["course_code"]: s for s in body["subjects"]}
    for code, _name, present, total in SUBJECTS:
        subject = by_code[code]
        assert (subject["present"], subject["total"]) == (present, total)
        assert subject["percent_tenths"] == rules.display_tenths(present, total)
        assert subject["status"] == rules.status(present, total)
        assert subject["can_skip_now"] == rules.can_skip_now(present, total)
        assert subject["must_attend"] == rules.must_attend(present, total)
    assert by_code["CS501"]["percent"] == "74.3"
    assert (by_code["CS501"]["status"], by_code["CS501"]["must_attend"]) == ("BELOW", 1)
    assert (by_code["CS502"]["percent"], by_code["CS502"]["can_skip_now"]) == ("82.1", 3)
    assert by_code["CS504"]["status"] == "EDGE"
    assert (by_code["CS599"]["percent"], by_code["CS599"]["status"]) == ("—", "NO_CLASSES")
    # BR-01: ΣP / ΣT = 64 / 88.
    assert (body["overall_tenths"], body["overall_percent"]) == (727, "72.7")
    assert body["target_pct"] == 75


async def test_users_target_changes_the_numbers(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-06
    client, user_id = student
    await seed(sessions, user_id)
    async with sessions.begin() as db:
        await db.execute(update(User).where(User.id == user_id).values(target_pct=80))
    body = (await client.get("/api/v1/attendance")).json()
    dbms = next(s for s in body["subjects"] if s["course_code"] == "CS502")
    assert body["target_pct"] == 80
    assert dbms["can_skip_now"] == rules.can_skip_now(32, 39, 80) == 1


@pytest.mark.parametrize(("hours", "stale"), [(1, False), (6, False), (7, True)])
async def test_stale_after_6_hours(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    hours: int,
    stale: bool,
) -> None:  # BR-15
    client, user_id = student
    await seed(sessions, user_id, synced_ago=timedelta(hours=hours))
    body = (await client.get("/api/v1/attendance")).json()
    assert body["stale"] is stale
    assert datetime.fromisoformat(body["synced_at"]) == _now() - timedelta(hours=hours)


async def test_linked_before_the_first_sync_has_no_subjects(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-01
    client, user_id = student
    async with sessions.begin() as db:
        db.add(
            ErpLink(
                user_id=user_id,
                erp_username="seed-student",
                erp_user_id="seed-1",
                erp_student_id="1",
                status="active",
            )
        )
    body = (await client.get("/api/v1/attendance")).json()
    assert body["subjects"] == []
    assert (body["synced_at"], body["stale"], body["overall_percent"]) == (None, False, "—")


async def test_opening_the_dashboard_with_old_data_queues_a_sync(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> None:  # SYNC-10, A-50
    client, user_id = student
    await seed(sessions, user_id, synced_ago=timedelta(hours=3))
    assert (await client.get("/api/v1/attendance")).json()["syncing_job_id"] is None  # no token

    await redis.set(token_key(user_id), "{}")
    body = (await client.get("/api/v1/attendance")).json()
    assert body["syncing_job_id"] is not None
    assert len(body["subjects"]) == len(SUBJECTS)  # the read still answers with saved data
    # A second open returns the same job rather than a new one.
    again = (await client.get("/api/v1/attendance")).json()
    assert again["syncing_job_id"] == body["syncing_job_id"]


@pytest.mark.parametrize("mode", ["stored"])
async def test_no_auto_sync_in_stored_mode(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> None:  # SYNC-10
    client, user_id = student
    await seed(sessions, user_id, synced_ago=timedelta(hours=3))
    await redis.set(token_key(user_id), "{}")
    assert (await client.get("/api/v1/attendance")).json()["syncing_job_id"] is None


async def test_students_see_only_their_own_attendance(
    app: FastAPI,
    student: tuple[httpx.AsyncClient, uuid.UUID],
    sessions: async_sessionmaker[AsyncSession],
) -> None:  # AUTHZ-02
    _client_a, user_a = student
    await seed(sessions, user_a)
    async with _client(app) as other:
        body = {
            "username": "student_2",
            "email": "student_2@example.test",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
        }
        assert (await other.post("/api/v1/auth/register", json=body)).status_code == 201
        assert (await other.get("/api/v1/attendance")).status_code == 409


# --- ATT-02 -----------------------------------------------------------------------


async def semester(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get("/api/v1/attendance/semester")
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


async def test_semester_projection_with_a_known_calendar(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-02, BR-08, BR-09
    client, user_id = student
    await seed(sessions, user_id)
    body = await semester(client)
    assert body["projection_status"] == "ESTIMATED"
    assert body["semester_end"] == "2026-10-16"
    by_code = {s["course_code"]: s for s in body["subjects"]}
    # Published: Mon 5 DBMS 11:00 (OS 09:00 has started), Wed 7 OS, Fri 9 CN.
    # Estimated: Mon 12 OS + DBMS, Wed 14 OS, Fri 16 CN.
    assert {c: s["remaining"] for c, s in by_code.items()} == {
        "CS501": 3,
        "CS502": 2,
        "CS503": 2,
        "CS504": None,
        "CS599": None,
    }
    assert by_code["CS501"]["skips_left_semester"] == rules.skips_left_semester(26, 35, 3) == 0
    assert by_code["CS502"]["skips_left_semester"] == 2  # min(R, 3)
    assert by_code["CS503"]["skips_left_semester"] == "CANNOT_RECOVER"
    assert by_code["CS599"]["schedule_unknown"] is True
    assert by_code["CS501"]["schedule_unknown"] is False
    assert all(s["estimated"] is True for s in body["subjects"])


async def test_holidays_add_no_classes(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # BR-08, OPS-06
    client, user_id = student
    ids = await seed(sessions, user_id)
    async with sessions.begin() as db:
        db.add(Holiday(user_id=user_id, day=date(2026, 10, 7), name="ERP holiday"))
        db.add(TermHoliday(term_id=ids["term"], day=date(2026, 10, 12), name="Exam day"))
    by_code = {s["course_code"]: s for s in (await semester(client))["subjects"]}
    # Lost: Wed 7 OS (ERP holiday, published) and Mon 12 OS + DBMS (term holiday, estimated).
    assert (by_code["CS501"]["remaining"], by_code["CS502"]["remaining"]) == (1, 1)
    assert by_code["CS503"]["remaining"] == 2


async def test_no_current_term_gives_term_not_set(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-02, OPS-07
    client, user_id = student
    await seed(sessions, user_id, term=None)
    assert await semester(client) == {
        "projection_status": "TERM_NOT_SET",
        "semester_end": None,
        "subjects": [],
    }


async def test_another_semesters_term_does_not_count(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # OPS-07
    client, user_id = student
    await seed(sessions, user_id, term=None)
    async with sessions.begin() as db:
        db.add(AcademicTerm(semester_no=3, starts_on=date(2026, 8, 1), ends_on=date(2026, 12, 1)))
        # Semester 5's term that has already ended.
        db.add(AcademicTerm(semester_no=5, starts_on=date(2026, 1, 5), ends_on=date(2026, 5, 30)))
    assert (await semester(client))["projection_status"] == "TERM_NOT_SET"


async def test_term_started_5_days_ago_is_not_enough_data(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-02, BR-08
    client, user_id = student
    start = TODAY - timedelta(days=5)
    await seed(sessions, user_id, calendar_from=start, term=(start, date(2026, 12, 15)))
    assert await semester(client) == {
        "projection_status": "NOT_ENOUGH_TIMETABLE_DATA",
        "semester_end": "2026-12-15",
        "subjects": [],
    }


# --- ATT-05 -----------------------------------------------------------------------


async def test_history_covers_the_current_term_and_current_subjects(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-05, A-52
    client, user_id = student
    await seed(sessions, user_id)

    def totals(*rows: tuple[str, int, int]) -> list[dict[str, Any]]:
        return [{"course_code": c, "present": p, "total": t} for c, p, t in rows]

    async with sessions.begin() as db:
        db.add_all(
            [
                # Last semester: before the term start, not returned.
                AttendanceSnapshot(
                    user_id=user_id, day=date(2026, 5, 20), totals=totals(("CS301", 9, 10))
                ),
                AttendanceSnapshot(
                    user_id=user_id,
                    day=date(2026, 10, 2),
                    totals=totals(("CS501", 25, 33), ("CS502", 31, 37), ("CS401", 5, 5)),
                ),
                AttendanceSnapshot(
                    user_id=user_id, day=date(2026, 10, 5), totals=totals(("CS501", 26, 35))
                ),
            ]
        )
    body = (await client.get("/api/v1/attendance/history")).json()
    assert body["since"] == "2026-08-01"
    assert [d["day"] for d in body["days"]] == ["2026-10-02", "2026-10-05"]
    first = body["days"][0]
    # CS401 is not a current subject (A-52).
    assert [p["course_code"] for p in first["subjects"]] == ["CS501", "CS502"]
    assert first["subjects"][0]["percent_tenths"] == rules.display_tenths(25, 33)
    assert first["overall_tenths"] == rules.overall_tenths([(25, 33), (31, 37)])


async def test_history_without_a_term_covers_120_days(
    student: tuple[httpx.AsyncClient, uuid.UUID], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ATT-05, A-52
    client, user_id = student
    await seed(sessions, user_id, term=None)
    async with sessions.begin() as db:
        for day in (TODAY - timedelta(days=121), TODAY - timedelta(days=120)):
            db.add(
                AttendanceSnapshot(
                    user_id=user_id,
                    day=day,
                    totals=[{"course_code": "CS501", "present": 1, "total": 1}],
                )
            )
    body = (await client.get("/api/v1/attendance/history")).json()
    assert body["since"] == (TODAY - timedelta(days=120)).isoformat()
    assert [d["day"] for d in body["days"]] == [(TODAY - timedelta(days=120)).isoformat()]

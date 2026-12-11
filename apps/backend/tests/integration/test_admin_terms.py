"""Academic terms and term holidays on a real Postgres and Redis.

SRS OPS-05, OPS-06, OPS-07, AUTHZ-03, ACC-04; A-35, A-51.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import get_settings
from app.core.redis import get_redis
from app.db.models import AcademicTerm, AuditEvent, TermHoliday, User
from app.db.session import get_db
from app.main import create_app
from app.services import terms
from tests.conftest import FAKE_ENV
from tests.integration.conftest import FakeClock

pytestmark = pytest.mark.integration

ORIGIN = FAKE_ENV["APP_ORIGIN"]
PASSWORD = "a-long-test-passphrase"
TERMS = "/api/v1/admin/terms"
# fake_clock: 2026-10-05 IST
ODD_SEM = {"semester_no": 3, "starts_on": "2026-08-01", "ends_on": "2026-12-15"}


@pytest.fixture(autouse=True)
async def clean(engine: AsyncEngine) -> AsyncIterator[None]:
    """Terms are college-wide rows: leave none behind for other test modules."""
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, academic_terms CASCADE"))
    yield
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, academic_terms CASCADE"))


@pytest.fixture
async def app(engine: AsyncEngine, redis: Redis, fake_clock: FakeClock) -> FastAPI:
    app = create_app()

    async def db() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_settings] = get_settings
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("192.0.2.1", 50000))
    return httpx.AsyncClient(
        transport=transport, base_url="https://test", headers={"Origin": ORIGIN}
    )


async def _register(client: httpx.AsyncClient, engine: AsyncEngine, name: str) -> uuid.UUID:
    body = {
        "username": name,
        "email": f"{name}@example.test",
        "password": PASSWORD,
        "password_confirm": PASSWORD,
    }
    assert (await client.post("/api/v1/auth/register", json=body)).status_code == 201
    async with AsyncSession(engine) as db:
        user_id = await db.scalar(select(User.id).where(User.username == name))
    assert user_id is not None
    return user_id


@pytest.fixture
async def admin(app: FastAPI, engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    async with _client(app) as client:
        user_id = await _register(client, engine, "admin_1")
        async with engine.begin() as conn:
            await conn.execute(update(User).where(User.id == user_id).values(is_admin=True))
        yield client


@pytest.fixture
async def student(app: FastAPI, engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    async with _client(app) as client:
        await _register(client, engine, "student_1")
        yield client


async def _create(client: httpx.AsyncClient, **override: Any) -> dict[str, Any]:
    response = await client.post(TERMS, json={**ODD_SEM, **override})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _audit_actions(engine: AsyncEngine) -> list[str]:
    async with AsyncSession(engine) as db:
        rows = await db.scalars(select(AuditEvent.action).order_by(AuditEvent.at))
        return [a for a in rows.all() if a.startswith("term")]


# --- AUTHZ-03 --------------------------------------------------------------------


async def test_admin_routes_need_a_session(app: FastAPI) -> None:  # AUTHZ-03
    async with _client(app) as anonymous:
        response = await anonymous.get(TERMS)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


async def test_non_admin_gets_forbidden_on_every_admin_route(
    student: httpx.AsyncClient,
) -> None:  # AUTHZ-03
    term_id = uuid.uuid4()
    calls = [
        student.get(TERMS),
        student.post(TERMS, json=ODD_SEM),
        student.patch(f"{TERMS}/{term_id}", json={"notes": "x"}),
        student.delete(f"{TERMS}/{term_id}"),
        student.post(f"{TERMS}/{term_id}/holidays", json={"day": "2026-10-02", "name": "x"}),
        student.delete(f"{TERMS}/{term_id}/holidays/2026-10-02"),
    ]
    for call in calls:
        response = await call
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "FORBIDDEN"


async def test_revoking_admin_takes_effect_at_once(
    admin: httpx.AsyncClient, engine: AsyncEngine
) -> None:  # AUTHZ-03
    assert (await admin.get(TERMS)).status_code == 200
    async with engine.begin() as conn:
        await conn.execute(update(User).values(is_admin=False))
    assert (await admin.get(TERMS)).status_code == 403


async def test_term_responses_hold_no_user_data(admin: httpx.AsyncClient) -> None:  # AUTHZ-03
    await _create(admin, notes="Odd semester")
    (term,) = (await admin.get(TERMS)).json()
    assert set(term) == {
        "id",
        "semester_no",
        "starts_on",
        "ends_on",
        "notes",
        "is_current",
        "holidays",
    }


# --- OPS-05 ----------------------------------------------------------------------


async def test_admin_creates_lists_and_edits_a_term(admin: httpx.AsyncClient) -> None:  # OPS-05
    created = await _create(admin, notes="  Odd semester  ")
    assert created["notes"] == "Odd semester"
    assert created["is_current"] is True  # 2026-10-05 lies within the term
    assert created["holidays"] == []

    listed = (await admin.get(TERMS)).json()
    assert [t["id"] for t in listed] == [created["id"]]

    response = await admin.patch(f"{TERMS}/{created['id']}", json={"ends_on": "2026-12-20"})
    assert response.status_code == 200
    assert response.json()["ends_on"] == "2026-12-20"
    assert response.json()["notes"] == "Odd semester"  # untouched

    response = await admin.patch(f"{TERMS}/{created['id']}", json={"notes": None})
    assert response.json()["notes"] is None


async def test_end_before_start_is_rejected(admin: httpx.AsyncClient) -> None:  # OPS-05
    response = await admin.post(TERMS, json={**ODD_SEM, "ends_on": "2026-07-31"})
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {"ends_on": "before_starts_on"}

    term = await _create(admin)
    response = await admin.patch(f"{TERMS}/{term['id']}", json={"starts_on": "2026-12-16"})
    assert response.status_code == 422


async def test_single_day_term_is_allowed(admin: httpx.AsyncClient) -> None:  # OPS-05
    await _create(admin, starts_on="2026-08-01", ends_on="2026-08-01")


@pytest.mark.parametrize("semester_no", [0, 13])
async def test_semester_out_of_range_is_rejected(
    admin: httpx.AsyncClient, semester_no: int
) -> None:  # OPS-05
    response = await admin.post(TERMS, json={**ODD_SEM, "semester_no": semester_no})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_notes_over_500_characters_are_rejected(
    admin: httpx.AsyncClient,
) -> None:  # OPS-05
    response = await admin.post(TERMS, json={**ODD_SEM, "notes": "x" * 501})
    assert response.status_code == 422


async def test_unknown_fields_are_rejected(admin: httpx.AsyncClient) -> None:  # OPS-05
    response = await admin.post(TERMS, json={**ODD_SEM, "is_admin": True})
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("starts_on", "ends_on"),
    [
        ("2026-08-01", "2026-12-15"),  # duplicate
        ("2026-12-15", "2027-01-31"),  # shares the last day
        ("2026-07-01", "2026-08-01"),  # shares the first day
        ("2026-09-01", "2026-09-30"),  # inside
        ("2026-07-01", "2027-01-31"),  # around
    ],
)
async def test_overlapping_term_for_same_semester_conflicts(
    admin: httpx.AsyncClient, starts_on: str, ends_on: str
) -> None:  # OPS-05
    await _create(admin)
    response = await admin.post(TERMS, json={**ODD_SEM, "starts_on": starts_on, "ends_on": ends_on})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "TERM_CONFLICT"


async def test_other_semester_and_adjacent_terms_do_not_conflict(
    admin: httpx.AsyncClient,
) -> None:  # OPS-05
    await _create(admin)
    await _create(admin, semester_no=5)  # same dates, another semester
    await _create(admin, starts_on="2026-12-16", ends_on="2027-04-30")  # the next day on


async def test_editing_into_an_overlap_conflicts(admin: httpx.AsyncClient) -> None:  # OPS-05
    await _create(admin)
    later = await _create(admin, starts_on="2027-01-01", ends_on="2027-05-31")
    response = await admin.patch(f"{TERMS}/{later['id']}", json={"starts_on": "2026-12-01"})
    assert response.status_code == 409
    # Editing a term without moving it does not conflict with itself.
    response = await admin.patch(f"{TERMS}/{later['id']}", json={"notes": "Even semester"})
    assert response.status_code == 200


async def test_moving_a_term_to_another_semester_checks_that_semester(
    admin: httpx.AsyncClient,
) -> None:  # OPS-05
    await _create(admin)
    other = await _create(admin, semester_no=5)
    response = await admin.patch(f"{TERMS}/{other['id']}", json={"semester_no": 3})
    assert response.status_code == 409


async def test_concurrent_overlapping_creates_let_only_one_through(
    app: FastAPI, admin: httpx.AsyncClient
) -> None:  # OPS-05
    bodies = [
        {**ODD_SEM, "starts_on": f"2026-08-{day:02d}", "ends_on": "2026-12-15"}
        for day in range(1, 9)
    ]
    responses = await asyncio.gather(*(admin.post(TERMS, json=b) for b in bodies))
    assert sorted(r.status_code for r in responses) == [201] + [409] * 7


async def test_delete_removes_the_term_and_its_holidays(
    admin: httpx.AsyncClient, engine: AsyncEngine
) -> None:  # OPS-05, OPS-06
    term = await _create(admin)
    await admin.post(f"{TERMS}/{term['id']}/holidays", json={"day": "2026-10-02", "name": "x"})
    assert (await admin.delete(f"{TERMS}/{term['id']}")).status_code == 204
    assert (await admin.get(TERMS)).json() == []
    async with AsyncSession(engine) as db:
        assert (await db.scalars(select(TermHoliday))).all() == []
    assert (await admin.delete(f"{TERMS}/{term['id']}")).status_code == 404


async def test_unknown_term_is_not_found(admin: httpx.AsyncClient) -> None:  # OPS-05
    missing = f"{TERMS}/{uuid.uuid4()}"
    assert (await admin.patch(missing, json={"notes": "x"})).status_code == 404
    assert (await admin.delete(missing)).status_code == 404
    response = await admin.post(f"{missing}/holidays", json={"day": "2026-10-02", "name": "x"})
    assert response.status_code == 404


# --- OPS-06 ----------------------------------------------------------------------


async def test_admin_adds_renames_and_removes_term_holidays(
    admin: httpx.AsyncClient,
) -> None:  # OPS-06
    term = await _create(admin)
    holidays = f"{TERMS}/{term['id']}/holidays"

    response = await admin.post(holidays, json={"day": "2026-10-20", "name": " Mid-term exams "})
    assert response.status_code == 201
    assert response.json() == {"day": "2026-10-20", "name": "Mid-term exams"}
    await admin.post(holidays, json={"day": "2026-10-02", "name": "Gandhi Jayanti"})
    # The same day again renames it (A-51).
    await admin.post(holidays, json={"day": "2026-10-20", "name": "Internal exams"})

    (listed,) = (await admin.get(TERMS)).json()
    assert listed["holidays"] == [
        {"day": "2026-10-02", "name": "Gandhi Jayanti"},
        {"day": "2026-10-20", "name": "Internal exams"},
    ]

    assert (await admin.delete(f"{holidays}/2026-10-02")).status_code == 204
    assert (await admin.delete(f"{holidays}/2026-10-02")).status_code == 404
    (listed,) = (await admin.get(TERMS)).json()
    assert [h["day"] for h in listed["holidays"]] == ["2026-10-20"]


@pytest.mark.parametrize("day", ["2026-07-31", "2026-12-16"])
async def test_holiday_outside_the_term_is_rejected(
    admin: httpx.AsyncClient, day: str
) -> None:  # OPS-06
    term = await _create(admin)
    response = await admin.post(f"{TERMS}/{term['id']}/holidays", json={"day": day, "name": "x"})
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {"day": "outside_term"}


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
async def test_holiday_name_must_be_1_to_100_characters(
    admin: httpx.AsyncClient, name: str
) -> None:  # OPS-06
    term = await _create(admin)
    response = await admin.post(
        f"{TERMS}/{term['id']}/holidays", json={"day": "2026-10-02", "name": name}
    )
    assert response.status_code == 422


async def test_shrinking_a_term_past_its_holidays_is_rejected(
    admin: httpx.AsyncClient,
) -> None:  # OPS-06, A-51
    term = await _create(admin)
    await admin.post(f"{TERMS}/{term['id']}/holidays", json={"day": "2026-12-10", "name": "x"})
    response = await admin.patch(f"{TERMS}/{term['id']}", json={"ends_on": "2026-12-05"})
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {"holidays": "outside_term"}


# --- ACC-04 ----------------------------------------------------------------------


async def test_every_term_and_holiday_change_is_audited(
    admin: httpx.AsyncClient, engine: AsyncEngine
) -> None:  # ACC-04
    term = await _create(admin)
    await admin.patch(f"{TERMS}/{term['id']}", json={"notes": "x"})
    await admin.post(f"{TERMS}/{term['id']}/holidays", json={"day": "2026-10-02", "name": "x"})
    await admin.delete(f"{TERMS}/{term['id']}/holidays/2026-10-02")
    await admin.delete(f"{TERMS}/{term['id']}")
    assert await _audit_actions(engine) == [
        "term_change",
        "term_change",
        "term_holiday_change",
        "term_holiday_change",
        "term_change",
    ]
    async with AsyncSession(engine) as db:
        hashes = (
            await db.scalars(select(AuditEvent.ip_hash).where(AuditEvent.action == "term_change"))
        ).all()
    assert all(h and "192.0.2.1" not in h for h in hashes)


async def test_rejected_changes_are_not_audited(
    admin: httpx.AsyncClient, engine: AsyncEngine
) -> None:  # ACC-04
    await _create(admin)
    await admin.post(TERMS, json=ODD_SEM)  # 409
    await admin.post(TERMS, json={**ODD_SEM, "ends_on": "2026-01-01"})  # 422
    assert await _audit_actions(engine) == ["term_change"]


# --- OPS-07 ----------------------------------------------------------------------


async def test_current_term_matches_semester_and_today(engine: AsyncEngine) -> None:  # OPS-07
    async with AsyncSession(engine, expire_on_commit=False) as db:
        odd = AcademicTerm(semester_no=3, starts_on=date(2026, 8, 1), ends_on=date(2026, 12, 15))
        even = AcademicTerm(semester_no=3, starts_on=date(2027, 1, 4), ends_on=date(2027, 5, 31))
        db.add_all([odd, even])
        await db.flush()
        db.add(TermHoliday(term_id=odd.id, day=date(2026, 10, 2), name="x"))
        await db.commit()

        assert await terms.current_term(db, 3, date(2026, 8, 1)) == odd  # first day
        assert await terms.current_term(db, 3, date(2026, 12, 15)) == odd  # last working day
        assert await terms.current_term(db, 3, date(2027, 2, 1)) == even
        assert await terms.current_term(db, 3, date(2026, 12, 20)) is None  # between terms
        assert await terms.current_term(db, 4, date(2026, 10, 5)) is None  # other semester
        assert await terms.holiday_days(db, odd.id) == {date(2026, 10, 2)}
        assert await terms.holiday_days(db, even.id) == set()

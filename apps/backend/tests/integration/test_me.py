# Fixtures are imported from test_attendance_routes, so pytest arguments shadow them.
# ruff: noqa: F811
"""Account routes on a real Postgres and Redis.

SRS ATT-06, ACC-01, ACC-02, ACC-04, AUTH-09, BOT-19; A-50, A-55. All data is invented.
"""

import json
import uuid
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.erp_token import token_key
from app.core.sessions import COOKIE_NAME
from app.db.models import (
    AttendanceSnapshot,
    AuditEvent,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    TelegramLink,
    User,
)
from app.services import retention
from tests.integration.test_attendance_routes import (  # noqa: F401 (fixtures)
    PASSWORD,
    SUBJECTS,
    _client,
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
ME = "/api/v1/me"


async def link_telegram(sessions: Sessions, user_id: uuid.UUID) -> None:
    async with sessions.begin() as db:
        db.add(TelegramLink(user_id=user_id, chat_id=1000 + user_id.int % 1000))


# --- GET /me ----------------------------------------------------------------------


async def test_me_returns_the_profile(student: Student, sessions: Sessions) -> None:  # ACC-01
    client, user_id = student
    body = (await client.get(ME)).json()
    assert {k: body[k] for k in ("username", "email", "target_pct", "is_admin", "telegram")} == {
        "username": "student_1",
        "email": "student_1@example.test",
        "target_pct": 75,
        "is_admin": False,
        "telegram": None,
    }
    assert "password_hash" not in body

    await link_telegram(sessions, user_id)
    assert (await client.get(ME)).json()["telegram"] == {
        "active": True,
        "alerts_on": True,
        "briefing_on": False,
    }


async def test_me_needs_a_session(app: FastAPI) -> None:  # AUTHZ-01
    async with _client(app) as anonymous:
        assert (await anonymous.get(ME)).status_code == 401


# --- PATCH /me/settings ------------------------------------------------------------


async def test_target_change_is_used_by_every_calculation(
    student: Student, sessions: Sessions
) -> None:  # ATT-06
    client, user_id = student
    await seed(sessions, user_id)
    response = await client.patch(f"{ME}/settings", json={"target_pct": 80})
    assert (response.status_code, response.json()["target_pct"]) == (200, 80)
    attendance = (await client.get("/api/v1/attendance")).json()
    dbms = next(s for s in attendance["subjects"] if s["course_code"] == "CS502")
    assert (attendance["target_pct"], dbms["can_skip_now"]) == (80, 1)


@pytest.mark.parametrize("value", [49, 96, 80.5, "80", True, None])
async def test_target_must_be_an_integer_50_to_95(student: Student, value: Any) -> None:  # ATT-06
    client, _ = student
    response = await client.patch(f"{ME}/settings", json={"target_pct": value})
    if value is None:  # null leaves it unchanged
        assert response.json()["target_pct"] == 75
    else:
        assert response.status_code == 422
        assert "target_pct" in response.json()["error"]["fields"]


async def test_unknown_settings_are_rejected(student: Student) -> None:  # ATT-06
    client, _ = student
    response = await client.patch(f"{ME}/settings", json={"is_admin": True})
    assert response.status_code == 422


async def test_telegram_toggles(student: Student, sessions: Sessions) -> None:  # BOT-19
    client, user_id = student
    response = await client.patch(f"{ME}/settings", json={"briefing_on": True})
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {"briefing_on": "telegram_not_linked"}

    await link_telegram(sessions, user_id)
    response = await client.patch(f"{ME}/settings", json={"alerts_on": False, "briefing_on": True})
    assert response.json()["telegram"] == {"active": True, "alerts_on": False, "briefing_on": True}


# --- GET /me/export ----------------------------------------------------------------


async def test_export_holds_everything_but_the_secrets(
    student: Student, sessions: Sessions
) -> None:  # ACC-01, A-55
    client, user_id = student
    await seed(sessions, user_id)
    await link_telegram(sessions, user_id)
    async with sessions.begin() as db:
        await db.execute(
            update(ErpLink).where(ErpLink.user_id == user_id).values(secret_ciphertext=b"sealed")
        )
        db.add(Holiday(user_id=user_id, day=date(2026, 10, 7), name="ERP holiday"))
        db.add(
            AttendanceSnapshot(
                user_id=user_id,
                day=date(2026, 10, 5),
                totals=[{"course_code": "CS501", "present": 26, "total": 35}],
            )
        )

    response = await client.get(f"{ME}/export")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="help-me-bunk-export.json"'
    )
    assert response.headers["cache-control"] == "no-store"
    data = response.json()

    raw = json.dumps(data)
    assert "password_hash" not in raw
    assert "secret_ciphertext" not in raw
    assert data["user"]["username"] == "student_1"
    # A-55: the student's own ERP internal identifiers are exported.
    assert {"erp_username", "erp_user_id", "erp_student_id", "semester_no"} <= set(data["erp_link"])
    assert data["telegram_link"]["alerts_on"] is True
    by_code = {s["course_code"]: s for s in data["subjects"]}
    assert set(by_code) == {code for code, *_ in SUBJECTS}
    assert (by_code["CS501"]["attendance"]["present"], by_code["CS501"]["attendance"]["total"]) == (
        26,
        35,
    )
    assert len(data["calendar_entries"]) > 0
    assert data["holidays"][0]["day"] == "2026-10-07"
    assert data["attendance_snapshots"][0]["totals"][0]["course_code"] == "CS501"
    assert data["activity_days"][0]["via_web"] is True


async def test_export_is_audited(student: Student, sessions: Sessions) -> None:  # ACC-04
    client, user_id = student
    await client.get(f"{ME}/export")
    async with sessions() as db:
        actions = (
            await db.scalars(select(AuditEvent.action).where(AuditEvent.user_id == user_id))
        ).all()
    assert "export" in actions


async def test_export_holds_only_your_own_data(
    app: FastAPI, student: Student, sessions: Sessions
) -> None:  # AUTHZ-02, ACC-01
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
        data = (await other.get(f"{ME}/export")).json()
    assert data["user"]["username"] == "student_2"
    assert (data["erp_link"], data["subjects"], data["calendar_entries"]) == (None, [], [])


async def test_export_is_rate_limited(student: Student) -> None:  # ACC-01, A-55
    client, _ = student
    for _ in range(10):
        assert (await client.get(f"{ME}/export")).status_code == 200
    response = await client.get(f"{ME}/export")
    assert response.status_code == 429
    assert "retry-after" in response.headers


# --- DELETE /me --------------------------------------------------------------------


async def delete(client: httpx.AsyncClient, password: str) -> httpx.Response:
    return await client.request("DELETE", ME, json={"password": password})


async def test_wrong_password_deletes_nothing(
    student: Student, sessions: Sessions
) -> None:  # ACC-02
    client, user_id = student
    await seed(sessions, user_id)
    response = await delete(client, "not-the-password")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"
    async with sessions() as db:
        user = await db.get(User, user_id)
        assert user is not None and user.deleted_at is None
        assert await db.get(ErpLink, user_id) is not None
    assert (await client.get(ME)).status_code == 200  # still signed in


async def test_delete_account(
    app: FastAPI, student: Student, sessions: Sessions, redis: Redis
) -> None:  # ACC-02, ACC-04, AUTH-09
    client, user_id = student
    await seed(sessions, user_id)
    await link_telegram(sessions, user_id)
    await redis.set(token_key(user_id), "{}")
    # A second session, as if signed in on another device.
    async with _client(app) as phone:
        login = {"username": "student_1", "password": PASSWORD}
        assert (await phone.post("/api/v1/auth/login", json=login)).status_code == 200

        response = await delete(client, PASSWORD)
        assert response.status_code == 204
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(f"{COOKIE_NAME}=") and "Max-Age=0" in cookie
        # Logged out everywhere.
        assert (await client.get(ME)).status_code == 401
        assert (await phone.get(ME)).status_code == 401

    assert not await redis.exists(token_key(user_id))
    async with sessions() as db:
        user = await db.get(User, user_id)
        assert user is not None
        assert user.username == user.email == f"deleted-{user_id}"
        assert user.deleted_at is not None
        for model in (ErpLink, Subject, CalendarEntry, Holiday, AttendanceSnapshot, TelegramLink):
            count = await db.scalar(
                select(func.count()).select_from(model).where(model.user_id == user_id)
            )
            assert count == 0, model.__name__
        actions = (
            await db.scalars(select(AuditEvent.action).where(AuditEvent.user_id == user_id))
        ).all()
        assert "account_delete" in actions

    # The username and email can be registered again at once.
    async with _client(app) as again:
        body = {
            "username": "student_1",
            "email": "student_1@example.test",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
        }
        assert (await again.post("/api/v1/auth/register", json=body)).status_code == 201

    # The retention job hard-deletes the account at its next run (A-50).
    await retention.cleanup(sessions, redis)
    async with sessions() as db:
        assert await db.get(User, user_id) is None


async def test_delete_attempts_are_rate_limited(student: Student) -> None:  # ACC-02, A-55
    client, _ = student
    for _ in range(5):
        assert (await delete(client, "wrong")).status_code == 401
    response = await delete(client, PASSWORD)  # even the right one, until the window passes
    assert response.status_code == 429


async def test_delete_needs_the_password_field(student: Student) -> None:  # ACC-02
    client, _ = student
    response = await client.request("DELETE", ME, json={})
    assert response.status_code == 422

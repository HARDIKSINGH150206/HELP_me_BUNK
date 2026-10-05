"""Register, login, logout, sessions, lockout, per-IP limits and web activity
against real Postgres and Redis (SRS AUTH-01…09, AUTHZ-01/02, OPS-04)."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.api.deps import CurrentSession
from app.core.redis import get_redis
from app.core.security import keyed_hash
from app.core.sessions import COOKIE_NAME, create_session, delete_all_sessions, load_session
from app.db.models import AuditEvent, User, UserActivityDay
from app.db.session import get_db
from app.main import create_app
from tests.conftest import FAKE_ENV
from tests.integration.conftest import FakeClock

pytestmark = pytest.mark.integration

ORIGIN = FAKE_ENV["APP_ORIGIN"]
PASSWORD = "a-long-test-passphrase"
DAY_S = 24 * 3600
CLIENT_IP = "192.0.2.1"


def _app(engine: AsyncEngine, redis: Redis) -> FastAPI:
    app = create_app()

    async def db() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_redis] = lambda: redis

    router = APIRouter()

    @router.get("/whoami")
    async def whoami(session: CurrentSession) -> dict[str, str]:
        return {"user_id": str(session.user_id)}

    app.include_router(router, prefix="/api/v1/test")
    return app


def _client_at(app: FastAPI, ip: str) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(ip, 50000))
    return httpx.AsyncClient(
        transport=transport, base_url="https://test", headers={"Origin": ORIGIN}
    )


@pytest.fixture
async def app(engine: AsyncEngine, redis: Redis, fake_clock: FakeClock) -> FastAPI:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))
    return _app(engine, redis)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with _client_at(app, CLIENT_IP) as c:
        yield c


async def _register(
    client: httpx.AsyncClient, username: str = "student_1", email: str | None = None
) -> httpx.Response:
    body = {
        "username": username,
        "email": email or f"{username.lower()}@example.test",
        "password": PASSWORD,
        "password_confirm": PASSWORD,
    }
    return await client.post("/api/v1/auth/register", json=body)


async def _login(
    client: httpx.AsyncClient, username: str = "student_1", password: str = PASSWORD
) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )


async def _whoami(client: httpx.AsyncClient, cookie: str | None = None) -> httpx.Response:
    if cookie is None:
        return await client.get("/api/v1/test/whoami")
    client.cookies.clear()
    return await client.get("/api/v1/test/whoami", headers={"Cookie": f"{COOKIE_NAME}={cookie}"})


async def audit_rows(engine: AsyncEngine) -> list[tuple[str, uuid.UUID | None, str | None]]:
    """(action, user_id, ip_hash) of every audit event, oldest first."""
    async with AsyncSession(engine) as s:
        rows = await s.execute(
            select(AuditEvent.action, AuditEvent.user_id, AuditEvent.ip_hash).order_by(
                AuditEvent.at, AuditEvent.id
            )
        )
    return [tuple(r) for r in rows]


def ip_hash(ip: str) -> str:
    return keyed_hash(ip, FAKE_ENV["AUDIT_IP_SALT"])


async def _user(engine: AsyncEngine, username: str) -> User:
    async with AsyncSession(engine) as s:
        user = await s.scalar(select(User).where(User.username == username))
    assert user is not None
    return user


def _assert_session_cookie(resp: httpx.Response) -> None:
    header = resp.headers["set-cookie"]
    parts = [p.strip().lower() for p in header.split(";")]
    assert parts[0].startswith(f"{COOKIE_NAME}=")
    assert {"httponly", "secure", "samesite=lax", "path=/"} <= set(parts)


async def test_register_creates_account_and_session(  # AUTH-01
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    resp = await _register(client, "Student_1", "Student@Example.TEST")
    assert resp.status_code == 201
    assert resp.json() == {"username": "student_1", "email": "student@example.test"}
    _assert_session_cookie(resp)
    assert (await _whoami(client)).status_code == 200
    user = await _user(engine, "student_1")
    assert user.email == "student@example.test"


async def test_duplicate_username_and_email(client: httpx.AsyncClient) -> None:  # AUTH-01
    assert (await _register(client, "student_1", "one@example.test")).status_code == 201

    resp = await _register(client, "STUDENT_1", "two@example.test")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "USERNAME_TAKEN"

    resp = await _register(client, "student_2", "ONE@example.test")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "EMAIL_TAKEN"


async def test_password_stored_as_argon2id_and_never_logged(  # AUTH-02
    client: httpx.AsyncClient, engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    await _register(client)
    await _login(client, password="wrong-" + PASSWORD)
    await _login(client)
    user = await _user(engine, "student_1")
    assert user.password_hash.startswith("$argon2id$")
    out = capsys.readouterr()
    for secret in (PASSWORD, "student_1", "student_1@example.test", user.password_hash):
        assert secret not in out.out + out.err


async def test_login_sets_session_cookie(client: httpx.AsyncClient) -> None:  # AUTH-04
    await _register(client)
    client.cookies.clear()
    resp = await _login(client, "STUDENT_1")
    assert resp.status_code == 200
    assert resp.json() == {"username": "student_1", "email": "student_1@example.test"}
    _assert_session_cookie(resp)
    assert (await _whoami(client)).status_code == 200


async def test_login_errors_do_not_reveal_accounts(client: httpx.AsyncClient) -> None:  # AUTH-05
    await _register(client)
    unknown = await _login(client, "nobody_here")
    wrong = await _login(client, "student_1", "wrong-" + PASSWORD)
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    assert wrong.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_lockout_after_five_failures(  # AUTH-06
    client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    await _register(client)
    for _ in range(5):
        assert (await _login(client, password="wrong-" + PASSWORD)).status_code == 401

    resp = await _login(client)  # the correct password, while locked
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "RATE_LIMITED"
    assert int(resp.headers["retry-after"]) == 15 * 60
    assert resp.json()["error"]["message"] == "Too many attempts. Try again in 15 minutes."

    fake_clock.advance(15 * 60 - 1)
    assert (await _login(client)).status_code == 429
    fake_clock.advance(1)
    assert (await _login(client)).status_code == 200


async def test_failures_outside_the_window_do_not_lock(  # AUTH-06
    client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    await _register(client)
    for _ in range(4):
        await _login(client, password="wrong-" + PASSWORD)
    fake_clock.advance(15 * 60)
    assert (await _login(client, password="wrong-" + PASSWORD)).status_code == 401
    assert (await _login(client)).status_code == 200


async def test_success_resets_the_failure_count(client: httpx.AsyncClient) -> None:  # AUTH-06
    await _register(client)
    for _ in range(4):
        await _login(client, password="wrong-" + PASSWORD)
    assert (await _login(client)).status_code == 200
    for _ in range(4):
        await _login(client, password="wrong-" + PASSWORD)
    assert (await _login(client)).status_code == 200


async def test_unknown_usernames_lock_too(client: httpx.AsyncClient) -> None:  # AUTH-05, AUTH-06
    for _ in range(5):
        assert (await _login(client, "nobody_here")).status_code == 401
    assert (await _login(client, "nobody_here")).status_code == 429


async def test_lockout_is_per_ip(app: FastAPI, client: httpx.AsyncClient) -> None:  # AUTH-06
    await _register(client)
    async with _client_at(app, "192.0.2.2") as classmate:
        for _ in range(5):
            assert (await _login(classmate, password="wrong-" + PASSWORD)).status_code == 401
        assert (await _login(classmate)).status_code == 429
    assert (await _login(client)).status_code == 200  # the owner's IP is not locked


async def test_username_cap_across_ips(  # AUTH-06
    app: FastAPI, client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    await _register(client)
    for n in range(10):  # 10 IPs x 5 failures = 50 in the hour
        async with _client_at(app, f"198.51.100.{n}") as c:
            for _ in range(5):
                assert (await _login(c, password="wrong-" + PASSWORD)).status_code == 401
        fake_clock.advance(60)

    resp = await _login(client)  # the correct password from a clean IP
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "RATE_LIMITED"
    assert int(resp.headers["retry-after"]) == 3600 - 10 * 60
    assert resp.json()["error"]["message"] == "Too many attempts. Try again in 50 minutes."

    fake_clock.advance(3600 - 10 * 60 - 1)
    assert (await _login(client)).status_code == 429
    fake_clock.advance(1)  # the first IP's failures leave the hour
    assert (await _login(client)).status_code == 200


async def test_username_cap_counts_unknown_usernames(  # AUTH-05, AUTH-06
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    for n in range(10):
        async with _client_at(app, f"198.51.100.{n}") as c:
            for _ in range(5):
                await _login(c, "nobody_here")
    assert (await _login(client, "nobody_here")).status_code == 429


async def test_login_limit_per_ip(client: httpx.AsyncClient) -> None:  # AUTH-07
    for i in range(30):  # different accounts, so the lockout never trips
        assert (await _login(client, f"nobody_{i}")).status_code == 401
    resp = await _login(client, "nobody_30")
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "RATE_LIMITED"
    assert 1 <= int(resp.headers["retry-after"]) <= 60


async def test_login_limit_resets_next_window(  # AUTH-07
    client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    for i in range(31):
        await _login(client, f"nobody_{i}")
    fake_clock.advance(60)
    assert (await _login(client, "nobody_31")).status_code == 401


async def test_register_limit_per_ip(client: httpx.AsyncClient) -> None:  # AUTH-07
    for i in range(20):
        assert (await _register(client, f"student_{i}")).status_code == 201
    resp = await _register(client, "student_20")
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "RATE_LIMITED"
    assert "retry-after" in resp.headers


async def test_session_rotates_on_login(client: httpx.AsyncClient) -> None:  # AUTH-08
    before = (await _register(client)).cookies[COOKIE_NAME]
    after = (await _login(client)).cookies[COOKIE_NAME]
    assert before != after
    assert (await _whoami(client, before)).status_code == 401
    assert (await _whoami(client, after)).status_code == 200


async def test_session_expires_after_7_days_idle(  # AUTH-08
    client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    cookie = (await _register(client)).cookies[COOKIE_NAME]
    fake_clock.advance(7 * DAY_S - 1)
    assert (await _whoami(client, cookie)).status_code == 200
    fake_clock.advance(7 * DAY_S)
    resp = await _whoami(client, cookie)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "AUTH_REQUIRED"


async def test_session_expires_after_30_days_in_use(  # AUTH-08
    client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    cookie = (await _register(client)).cookies[COOKIE_NAME]
    for _ in range(4):  # used every 6 days: never idle for 7
        fake_clock.advance(6 * DAY_S)
        assert (await _whoami(client, cookie)).status_code == 200
    fake_clock.advance(6 * DAY_S - 1)
    assert (await _whoami(client, cookie)).status_code == 200  # 30 days minus 1 s
    fake_clock.advance(1)
    assert (await _whoami(client, cookie)).status_code == 401


async def test_logout_ends_the_session(client: httpx.AsyncClient, redis: Redis) -> None:  # AUTH-09
    cookie = (await _register(client)).cookies[COOKIE_NAME]
    resp = await client.post("/api/v1/auth/logout")
    assert resp.status_code == 204
    assert f"{COOKIE_NAME}=" in resp.headers["set-cookie"]
    assert (await _whoami(client, cookie)).status_code == 401
    assert await redis.keys("session:*") == []


async def test_sessions_belong_to_their_own_user(  # AUTHZ-02
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    a = (await _register(client, "student_a")).cookies[COOKIE_NAME]
    client.cookies.clear()  # a second browser; otherwise registering rotates A's session away
    b = (await _register(client, "student_b")).cookies[COOKIE_NAME]
    user_a = await _user(engine, "student_a")
    user_b = await _user(engine, "student_b")
    assert (await _whoami(client, a)).json() == {"user_id": str(user_a.id)}
    assert (await _whoami(client, b)).json() == {"user_id": str(user_b.id)}


async def test_delete_all_sessions(redis: Redis, fake_clock: FakeClock) -> None:  # AUTH-10 prep
    user_id, other = uuid.uuid4(), uuid.uuid4()
    sids = [await create_session(redis, user_id) for _ in range(3)]
    kept = await create_session(redis, other)
    await delete_all_sessions(redis, user_id)
    for sid in sids:
        assert await load_session(redis, sid) is None
    assert await load_session(redis, kept) is not None


async def _activity_rows(engine: AsyncEngine) -> list[Any]:
    async with AsyncSession(engine) as s:
        rows = await s.execute(
            select(UserActivityDay.day, UserActivityDay.via_web, UserActivityDay.via_bot)
        )
        return list(rows.all())


async def test_first_web_request_each_day_records_activity(  # OPS-04
    client: httpx.AsyncClient, engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    await _register(client)
    rows = await _activity_rows(engine)
    assert [(str(r.day), r.via_web, r.via_bot) for r in rows] == [("2026-10-05", True, False)]
    user = await _user(engine, "student_1")
    assert user.last_active_at is not None

    # Later the same day: no further write, even if the row is gone.
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM user_activity_days"))
    assert (await _whoami(client)).status_code == 200
    assert await _activity_rows(engine) == []

    # 18:30 UTC is already the next day in IST.
    fake_clock.advance(14.5 * 3600)
    assert (await _whoami(client)).status_code == 200
    rows = await _activity_rows(engine)
    assert [(str(r.day), r.via_web) for r in rows] == [("2026-10-06", True)]


async def test_activity_upsert_keeps_bot_flag(  # OPS-04
    client: httpx.AsyncClient, engine: AsyncEngine, redis: Redis
) -> None:
    await _register(client)
    user = await _user(engine, "student_1")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE user_activity_days SET via_web = false, via_bot = true WHERE user_id = :u"
            ),
            {"u": user.id},
        )
    await redis.delete(*await redis.keys("activity:*"))
    assert (await _whoami(client)).status_code == 200
    async with AsyncSession(engine) as s:
        count = await s.scalar(select(func.count()).select_from(UserActivityDay))
    rows = await _activity_rows(engine)
    assert count == 1
    assert (rows[0].via_web, rows[0].via_bot) == (True, True)


async def test_login_and_logout_are_audited(  # ACC-04
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await _register(client)
    user_id = (await _user(engine, "student_1")).id
    await _login(client, password="wrong-" + PASSWORD)
    await _login(client, "nobody_here")
    await _login(client)
    assert (await client.post("/api/v1/auth/logout")).status_code == 204

    h = ip_hash(CLIENT_IP)
    assert await audit_rows(engine) == [
        ("login_fail", user_id, h),
        ("login_fail", None, h),  # unknown username: no user, same event (AUTH-05)
        ("login_success", user_id, h),
        ("logout", user_id, h),
    ]


async def test_audit_stores_only_a_salted_ip_hash(  # ACC-04
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await _login(client, "nobody_here")
    ((_, _, stored),) = await audit_rows(engine)
    assert stored == ip_hash(CLIENT_IP)
    assert stored != keyed_hash(CLIENT_IP, "another-salt")
    async with engine.connect() as conn:
        dump = (
            await conn.execute(text("SELECT row_to_json(a)::text FROM audit_events a"))
        ).scalar()
    assert dump is not None and CLIENT_IP not in dump


async def test_locked_attempts_are_not_audited(  # ACC-04, A-42
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    for _ in range(5):
        await _login(client, "nobody_here")
    assert (await _login(client, "nobody_here")).status_code == 429
    assert [a for a, _, _ in await audit_rows(engine)] == ["login_fail"] * 5


async def test_deleting_a_user_keeps_their_audit_events(  # ACC-04, OPS-03
    client: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    await _register(client)
    await _login(client)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM users"))
    assert await audit_rows(engine) == [("login_success", None, ip_hash(CLIENT_IP))]

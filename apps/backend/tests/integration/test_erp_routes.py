"""ERP link, refresh, unlink and sync routes on a real Postgres and Redis.

SRS ERP-01/02/03/06/08/09, SYNC-01/02/03, ACC-03, AUTHZ-01; A-49. Jobs are
queued with Arq on Redis db 15 and inspected there; the end-to-end test runs
the queued `link_erp` against `tools/mock-erp` in-process (hard rule 2).
"""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.jobs import Job
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import ApiSettings, get_settings
from app.core.erp_token import has_token, token_key
from app.core.queue import ERP_QUEUE, get_queue
from app.core.redis import get_redis
from app.core.sealing import unseal
from app.db.models import (
    Attendance,
    AttendanceSnapshot,
    AuditEvent,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    SyncJob,
    User,
)
from app.db.session import get_db
from app.jobs import erp as jobs
from app.main import create_app
from tests.conftest import FAKE_ENV, TEST_SEAL_PRIVATE_KEY
from tests.integration.conftest import FakeClock
from tests.integration.erp_support import make_ctx
from tests.integration.test_erp_jobs import MOCK_PASSWORD, USERNAME

pytestmark = pytest.mark.integration

ORIGIN = FAKE_ENV["APP_ORIGIN"]
PASSWORD = "a-long-test-passphrase"
ERP_PASSWORD = "plaintext-sentinel"  # fake; must never reach Redis in the clear
HOUR_S = 3600


@pytest.fixture
async def queue(redis: Redis) -> AsyncIterator[ArqRedis]:
    # TEST_REDIS_URL is set: the `redis` fixture checked it (database 15).
    pool = await create_pool(RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"]))
    yield pool
    await pool.aclose()


@pytest.fixture
def mode() -> str:
    return "token_only"


@pytest.fixture
async def app(
    engine: AsyncEngine, redis: Redis, queue: ArqRedis, fake_clock: FakeClock, mode: str
) -> FastAPI:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))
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


def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("192.0.2.1", 50000))
    return httpx.AsyncClient(
        transport=transport, base_url="https://test", headers={"Origin": ORIGIN}
    )


async def _register(
    client: httpx.AsyncClient, engine: AsyncEngine, name: str = "student_1"
) -> uuid.UUID:
    """Register through the API (the client keeps the session cookie)."""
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
async def student(
    app: FastAPI, engine: AsyncEngine
) -> AsyncIterator[tuple[httpx.AsyncClient, uuid.UUID]]:
    async with _client(app) as client:
        yield client, await _register(client, engine)


@pytest.fixture
def db_sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def link_body(**overrides: Any) -> dict[str, Any]:
    return {"erp_username": USERNAME, "erp_password": ERP_PASSWORD, "consent": True} | overrides


async def seed_link(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, status: str = "active"
) -> None:
    async with sessions.begin() as db:
        db.add(
            ErpLink(
                user_id=user_id,
                erp_username=f"seed{user_id.hex[:6]}",
                erp_user_id=f"seed-{user_id}",
                erp_student_id="1",
                status=status,
                semester_no=5,
            )
        )


async def jobs_of(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> list[SyncJob]:
    async with sessions() as db:
        rows = await db.scalars(
            select(SyncJob).where(SyncJob.user_id == user_id).order_by(SyncJob.created_at)
        )
        return list(rows)


async def finish(sessions: async_sessionmaker[AsyncSession], job_id: str) -> None:
    async with sessions.begin() as db:
        await db.execute(
            update(SyncJob).where(SyncJob.id == uuid.UUID(job_id)).values(status="succeeded")
        )


async def queued_args(queue: ArqRedis, job_id: str) -> tuple[str, tuple[Any, ...]]:
    info = await Job(job_id, queue, _queue_name=ERP_QUEUE).info()
    assert info is not None
    return info.function, info.args


# ---- Auth -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/erp/link"),
        ("POST", "/api/v1/erp/link"),
        ("POST", "/api/v1/erp/refresh"),
        ("DELETE", "/api/v1/erp/link"),
        ("POST", "/api/v1/sync"),
        ("GET", f"/api/v1/sync/{uuid.uuid4()}"),
    ],
)
async def test_routes_need_a_session(app: FastAPI, method: str, path: str) -> None:  # AUTHZ-01
    async with _client(app) as client:
        response = await client.request(method, path, json={})
    assert response.status_code == 401


# ---- POST /erp/link -------------------------------------------------------------------


@pytest.mark.parametrize("consent", [None, False])
async def test_link_needs_consent(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    consent: bool | None,
) -> None:  # ERP-01
    client, user_id = student
    body = link_body()
    if consent is None:
        del body["consent"]
    else:
        body["consent"] = consent
    response = await client.post("/api/v1/erp/link", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CONSENT_REQUIRED"
    assert await jobs_of(db_sessions, user_id) == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"erp_username": ""},
        {"erp_username": "a b"},
        {"erp_username": "x" * 65},
        {"erp_password": ""},
        {"erp_password": "x" * 129},
        {"extra": 1},
    ],
)
async def test_link_validates_fields(
    student: tuple[httpx.AsyncClient, uuid.UUID], overrides: dict[str, Any]
) -> None:  # SRS 6.2
    client, _ = student
    response = await client.post("/api/v1/erp/link", json=link_body(**overrides))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_link_queues_a_sealed_password_and_records_consent(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    queue: ArqRedis,
    redis: Redis,
    fake_clock: FakeClock,
) -> None:  # ERP-01, ERP-02, ACC-03
    client, user_id = student
    response = await client.post("/api/v1/erp/link", json=link_body())
    assert response.status_code == 202
    job_id = response.json()["job_id"]

    [row] = await jobs_of(db_sessions, user_id)
    assert (str(row.id), row.kind, row.trigger, row.status) == (job_id, "link", "link", "queued")
    function, args = await queued_args(queue, job_id)
    assert function == "link_erp"
    assert args[:3] == (job_id, str(user_id), USERNAME)
    assert unseal(TEST_SEAL_PRIVATE_KEY, args[3]) == ERP_PASSWORD
    for key in await redis.keys("*"):
        raw = await redis.dump(key)
        assert raw is None or b"plaintext-sentinel" not in raw  # no plaintext anywhere in Redis
    async with db_sessions() as db:
        consent_at = await db.scalar(select(User.consent_at).where(User.id == user_id))
    assert consent_at == datetime.fromtimestamp(fake_clock.now(), UTC)


async def test_a_double_submit_returns_the_same_job(
    student: tuple[httpx.AsyncClient, uuid.UUID], db_sessions: async_sessionmaker[AsyncSession]
) -> None:  # A-49
    client, user_id = student
    first = (await client.post("/api/v1/erp/link", json=link_body())).json()["job_id"]
    second = await client.post("/api/v1/erp/link", json=link_body())
    assert second.status_code == 202 and second.json()["job_id"] == first
    assert len(await jobs_of(db_sessions, user_id)) == 1


async def test_link_when_linked_is_a_conflict(
    student: tuple[httpx.AsyncClient, uuid.UUID], db_sessions: async_sessionmaker[AsyncSession]
) -> None:  # A-49
    client, user_id = student
    await seed_link(db_sessions, user_id)
    response = await client.post("/api/v1/erp/link", json=link_body())
    assert (response.status_code, response.json()["error"]["code"]) == (409, "ERP_ALREADY_LINKED")


async def test_link_attempts_are_limited_to_5_an_hour(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    fake_clock: FakeClock,
) -> None:  # ERP-06
    client, _ = student
    for _ in range(5):
        response = await client.post("/api/v1/erp/link", json=link_body())
        assert response.status_code == 202
        await finish(db_sessions, response.json()["job_id"])  # a failed attempt, done
        fake_clock.advance(60)

    sixth = await client.post("/api/v1/erp/link", json=link_body())
    assert (sixth.status_code, sixth.json()["error"]["code"]) == (429, "RATE_LIMITED")
    retry_after = int(sixth.headers["Retry-After"])
    assert 0 < retry_after <= HOUR_S

    fake_clock.advance(retry_after)
    assert (await client.post("/api/v1/erp/link", json=link_body())).status_code == 202


# ---- POST /erp/refresh ----------------------------------------------------------------


async def test_refresh_without_a_link_is_a_conflict(
    student: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:  # A-49
    client, _ = student
    response = await client.post("/api/v1/erp/refresh", json={"erp_password": ERP_PASSWORD})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "ERP_NOT_LINKED")


@pytest.mark.parametrize("status", ["active", "invalid"])
async def test_refresh_queues_a_login_with_the_stored_username(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    queue: ArqRedis,
    status: str,
) -> None:  # ERP-08, ERP-10
    client, user_id = student
    await seed_link(db_sessions, user_id, status)
    response = await client.post("/api/v1/erp/refresh", json={"erp_password": ERP_PASSWORD})
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    function, args = await queued_args(queue, job_id)
    assert function == "link_erp" and args[2] == f"seed{user_id.hex[:6]}"
    [row] = await jobs_of(db_sessions, user_id)
    assert (row.kind, row.trigger) == ("refresh", "manual")


async def test_refresh_and_link_share_the_limit(
    student: tuple[httpx.AsyncClient, uuid.UUID], db_sessions: async_sessionmaker[AsyncSession]
) -> None:  # ERP-06, ERP-10
    client, user_id = student
    await seed_link(db_sessions, user_id)
    for _ in range(5):
        r = await client.post("/api/v1/erp/refresh", json={"erp_password": ERP_PASSWORD})
        await finish(db_sessions, r.json()["job_id"])
    r = await client.post("/api/v1/erp/refresh", json={"erp_password": ERP_PASSWORD})
    assert r.status_code == 429


# ---- DELETE /erp/link -----------------------------------------------------------------


async def test_unlink_deletes_every_erp_row_and_the_token(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> None:  # ERP-09, ACC-04
    client, user_id = student
    await seed_link(db_sessions, user_id)
    subject_id = uuid.uuid4()
    now = datetime(2026, 10, 5, 4, 0, tzinfo=UTC)
    async with db_sessions.begin() as db:
        await db.execute(
            insert(Subject).values(
                id=subject_id, user_id=user_id, course_code="C1", name="n", semester_no=5
            )
        )
        await db.execute(
            insert(Attendance).values(subject_id=subject_id, present=1, total=2, synced_at=now)
        )
        for sid in (subject_id, None):
            await db.execute(
                insert(CalendarEntry).values(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    day=date(2026, 10, 5),
                    subject_id=sid,
                    erp_time_table_id=str(sid),
                    label="C1",
                    starts_at=now,
                    ends_at=now.replace(hour=5),
                )
            )
        await db.execute(insert(Holiday).values(user_id=user_id, day=date(2026, 10, 2), name="h"))
        await db.execute(
            insert(AttendanceSnapshot).values(user_id=user_id, day=date(2026, 10, 5), totals=[])
        )
    await redis.set(token_key(user_id), "{}")

    response = await client.delete("/api/v1/erp/link")
    assert response.status_code == 204
    async with db_sessions() as db:
        for model in (ErpLink, Subject, CalendarEntry, Holiday, AttendanceSnapshot):
            count = await db.scalar(
                select(func.count()).select_from(model).where(model.user_id == user_id)
            )
            assert count == 0, model.__tablename__
        assert await db.scalar(select(func.count()).select_from(Attendance)) == 0
        actions = list(
            await db.scalars(select(AuditEvent.action).where(AuditEvent.user_id == user_id))
        )
    assert "erp_unlink" in actions
    assert not await has_token(redis, user_id)

    assert (await client.delete("/api/v1/erp/link")).status_code == 204  # idempotent


# ---- POST /sync -----------------------------------------------------------------------


async def test_sync_without_a_link_is_a_conflict(
    student: tuple[httpx.AsyncClient, uuid.UUID],
) -> None:  # SRS §4
    client, _ = student
    response = await client.post("/api/v1/sync")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "ERP_NOT_LINKED")


async def test_rapid_syncs_share_one_job(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
) -> None:  # SYNC-01
    client, user_id = student
    await seed_link(db_sessions, user_id)
    await redis.set(token_key(user_id), "{}")
    ids = {(await client.post("/api/v1/sync")).json()["job_id"] for _ in range(5)}
    assert len(ids) == 1
    [row] = await jobs_of(db_sessions, user_id)
    assert (row.kind, row.trigger) == ("sync", "manual")
    function, args = await queued_args(queue, ids.pop())
    assert (function, args[1:]) == ("sync_user", (str(user_id),))


async def test_sync_returns_a_running_link_job(
    student: tuple[httpx.AsyncClient, uuid.UUID], db_sessions: async_sessionmaker[AsyncSession]
) -> None:  # SYNC-01
    client, user_id = student
    await seed_link(db_sessions, user_id)
    refresh = await client.post("/api/v1/erp/refresh", json={"erp_password": ERP_PASSWORD})
    response = await client.post("/api/v1/sync")
    assert response.status_code == 202
    assert response.json()["job_id"] == refresh.json()["job_id"]


async def test_sync_cooldown_is_10_minutes(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    fake_clock: FakeClock,
) -> None:  # SYNC-02
    client, user_id = student
    await seed_link(db_sessions, user_id)
    await redis.set(token_key(user_id), "{}")
    first = (await client.post("/api/v1/sync")).json()["job_id"]
    await finish(db_sessions, first)
    fake_clock.advance(3 * 60)

    response = await client.post("/api/v1/sync")
    assert (response.status_code, response.json()["error"]["code"]) == (429, "SYNC_COOLDOWN")
    assert response.headers["Retry-After"] == str(7 * 60)
    assert response.json()["error"]["message"] == "You can sync again in 7 minutes."

    fake_clock.advance(7 * 60)
    assert (await client.post("/api/v1/sync")).status_code == 202


async def test_token_only_sync_without_a_token_is_session_expired(
    student: tuple[httpx.AsyncClient, uuid.UUID], db_sessions: async_sessionmaker[AsyncSession]
) -> None:  # ERP-08
    client, user_id = student
    await seed_link(db_sessions, user_id)
    response = await client.post("/api/v1/sync")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "ERP_SESSION_EXPIRED")
    assert await jobs_of(db_sessions, user_id) == []


@pytest.mark.parametrize("mode", ["stored"])
async def test_stored_sync_without_a_token_is_queued(
    student: tuple[httpx.AsyncClient, uuid.UUID], db_sessions: async_sessionmaker[AsyncSession]
) -> None:  # ERP-08 (token_only only), ERP-11
    client, user_id = student
    await seed_link(db_sessions, user_id)
    assert (await client.post("/api/v1/sync")).status_code == 202


@pytest.mark.parametrize("mode", ["stored", "token_only"])
async def test_sync_of_an_invalid_link_is_session_expired(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> None:  # ERP-10, A-49
    client, user_id = student
    await seed_link(db_sessions, user_id, "invalid")
    await redis.set(token_key(user_id), "{}")
    response = await client.post("/api/v1/sync")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "ERP_SESSION_EXPIRED")


# ---- GET /sync/{job_id} ---------------------------------------------------------------


async def test_job_status_is_for_its_owner_only(
    app: FastAPI,
    engine: AsyncEngine,
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
) -> None:  # SYNC-03, AUTHZ-02
    client, _ = student
    job_id = (await client.post("/api/v1/erp/link", json=link_body())).json()["job_id"]

    body = (await client.get(f"/api/v1/sync/{job_id}")).json()
    assert body["job_id"] == job_id
    assert (body["kind"], body["status"], body["error_code"]) == ("link", "queued", None)
    assert body["created_at"] and body["started_at"] is None and body["finished_at"] is None

    async with _client(app) as other:
        await _register(other, engine, "student_2")
        assert (await other.get(f"/api/v1/sync/{job_id}")).status_code == 404
    assert (await client.get(f"/api/v1/sync/{uuid.uuid4()}")).status_code == 404


# ---- GET /erp/link --------------------------------------------------------------------


async def test_link_status(
    student: tuple[httpx.AsyncClient, uuid.UUID],
    db_sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> None:  # ERP-03, ERP-08
    client, user_id = student
    body = (await client.get("/api/v1/erp/link")).json()
    assert body == {
        "linked": False,
        "status": None,
        "last_synced_at": None,
        "credential_mode": "token_only",
        "session_expired": False,
        "pending_job_id": None,
    }

    await seed_link(db_sessions, user_id)
    body = (await client.get("/api/v1/erp/link")).json()
    assert (body["linked"], body["status"], body["session_expired"]) == (True, "active", True)
    await redis.set(token_key(user_id), "{}")
    assert (await client.get("/api/v1/erp/link")).json()["session_expired"] is False
    text_ = (await client.get("/api/v1/erp/link")).text
    assert f"seed{user_id.hex[:6]}" not in text_ and "seed-" not in text_


# ---- End to end ----------------------------------------------------------------------


async def test_link_route_to_worker_to_status(
    app: FastAPI,
    engine: AsyncEngine,
    redis: Redis,
    queue: ArqRedis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # ERP-03
    async with _client(app) as client:
        await _register(client, engine)
        response = await client.post("/api/v1/erp/link", json=link_body(erp_password=MOCK_PASSWORD))
        job_id = response.json()["job_id"]
        function, args = await queued_args(queue, job_id)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        ctx = make_ctx("token_only", sessions, redis, erp_app, monkeypatch)
        await getattr(jobs, function)(ctx, *args)

        status = (await client.get(f"/api/v1/sync/{job_id}")).json()
        assert (status["status"], status["error_code"]) == ("succeeded", None)
        link = (await client.get("/api/v1/erp/link")).json()
        assert (link["linked"], link["status"], link["session_expired"]) == (True, "active", False)
        assert link["last_synced_at"] is not None

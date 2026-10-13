"""Every ERP failure mode, end to end (P4-09; the M3 gate in DEVELOPMENT-PLAN §2).

Each test links a student through the api, then runs a sync the way production
does: `POST /sync` → Arq queue → a real Arq worker running worker-erp's
functions → `tools/mock-erp`, served over real HTTP on 127.0.0.1 with a fault
injected through its admin API. It then checks what the student sees
(`GET /sync/{id}`, `GET /erp/link`), the retry count, the link status, and that
the student's stored data is unchanged (SRS SYNC-04, SYNC-05; M3: "a bad ERP
response cannot change stored data").

The crash test runs worker-erp as its own process and kills it with SIGKILL
mid-sync. Nothing here calls a real ERP (CLAUDE.md hard rule 2).
"""

import asyncio
import os
import signal
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from arq import Worker, create_pool
from arq.connections import ArqRedis, RedisSettings
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import ApiSettings, CredentialMode, get_settings, get_worker_erp_settings
from app.core.erp_token import has_token, token_key
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.core.sealing import seal
from app.db.models import (
    Attendance,
    AttendanceSnapshot,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    SyncJob,
    User,
)
from app.db.session import get_db
from app.erp import client as erp_client
from app.erp.circuit import CircuitBreaker
from app.erp.client import ErpClient, make_http_client, user_agent
from app.erp.credentials import make_credential_provider
from app.erp.errors import ErpUnavailable
from app.jobs import erp as jobs
from app.main import create_app
from tests.conftest import FAKE_ENV, TEST_SEAL_PRIVATE_KEY, TEST_SEAL_PUBLIC_KEY
from tests.integration.conftest import FakeClock

pytestmark = pytest.mark.integration

BACKEND = Path(__file__).resolve().parents[2]
USERNAME = "test0001"  # any username logs in to the mock (A-44)
MOCK_PASSWORD = "mock-password"  # the mock's fixed, fake password
PASSWORD = "a-long-test-passphrase"
COOLDOWN_S = 11 * 60  # past SYNC-02's 10 minutes
FAST_BACKOFF_S = (0.05, 0.05, 0.05)  # SYNC-06's 30 s, 2 min, 10 min, shortened
# The ERP client's 20 s read timeout, shortened so a timeout is real but quick.
# The mock answers in milliseconds on 127.0.0.1, so only a `slow` fault reaches it.
SHORT_TIMEOUT = httpx.Timeout(1.0, connect=1.0)
# Stored rows that a failed sync must leave exactly as they were.
DATA_MODELS = (Subject, CalendarEntry, Holiday, AttendanceSnapshot)


# ---- Mock ERP over real HTTP ----------------------------------------------------------


@pytest.fixture
async def erp_url(erp_app: FastAPI) -> AsyncIterator[str]:
    """The mock ERP on an ephemeral 127.0.0.1 port, so timeouts are real."""
    config = uvicorn.Config(
        erp_app,
        host="127.0.0.1",
        port=0,
        log_level="warning",
        lifespan="off",
        timeout_graceful_shutdown=1,  # don't wait out a `slow` fault's sleep
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 (uvicorn exposes a flag, not an event)
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task


async def fault(admin: httpx.AsyncClient, **spec: Any) -> None:
    (await admin.post("/__admin/config", json={"fault": spec})).raise_for_status()


async def erp_requests(admin: httpx.AsyncClient, route: str) -> int:
    """Requests the mock received on `route`. It counts a request when it answers,
    so one still sleeping in a `slow` fault (the client gave up) is in `in_flight`."""
    stats = (await admin.get("/__admin/stats")).json()
    answered = sum(int(n) for n in stats["requests"].get(route, {}).values())
    return answered + int(stats["in_flight"])


async def total_requests(admin: httpx.AsyncClient) -> int:
    stats = (await admin.get("/__admin/stats")).json()
    return sum(int(n) for by_status in stats["requests"].values() for n in by_status.values())


# ---- api and worker -------------------------------------------------------------------


@pytest.fixture
def mode() -> CredentialMode:
    return "token_only"


@pytest.fixture
async def queue(redis: Redis) -> AsyncIterator[ArqRedis]:
    # TEST_REDIS_URL is set: the `redis` fixture checked it (database 15).
    pool = await create_pool(RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"]))
    yield pool
    await pool.aclose()


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
async def api(
    engine: AsyncEngine, redis: Redis, queue: ArqRedis, fake_clock: FakeClock, mode: CredentialMode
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


@pytest.fixture
def fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """SYNC-06's retry waits shortened, so a burst worker runs every attempt now."""
    monkeypatch.setattr(jobs, "SYNC_BACKOFF_S", FAST_BACKOFF_S)


@pytest.fixture
async def worker_ctx(
    mode: CredentialMode,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_url: str,
    monkeypatch: pytest.MonkeyPatch,
    fast_retries: None,
) -> AsyncIterator[dict[str, Any]]:
    """What worker-erp's `startup` builds, pointed at the mock ERP (ARCHITECTURE §9)."""
    monkeypatch.setattr(erp_client, "TIMEOUT", SHORT_TIMEOUT)
    monkeypatch.setenv("ERP_CREDENTIAL_MODE", mode)
    get_worker_erp_settings.cache_clear()
    http = make_http_client(user_agent("https://app.example"))
    client = ErpClient(http, erp_url, erp_url)
    yield {
        "sessions": sessions,
        "app_redis": redis,
        "client": client,
        "creds": make_credential_provider(get_worker_erp_settings(), redis, client),
        "circuit": CircuitBreaker(redis),
    }
    await http.aclose()


async def run_worker(prepared: dict[str, Any]) -> Worker:
    """Run every queued ERP job to the end in a burst Arq worker with worker-erp's
    functions and limits (SYNC-06, SYNC-07)."""
    from app import worker_erp  # reads WorkerErpSettings at import, after fake_env

    async def startup(ctx: dict[Any, Any]) -> None:
        worker_erp.quiet_arq_call_log()
        ctx.update(prepared)

    settings = worker_erp.WorkerSettings
    worker = Worker(
        functions=settings.functions,
        queue_name=settings.queue_name,
        redis_settings=RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"]),
        max_jobs=settings.max_jobs,
        job_timeout=settings.job_timeout,
        keep_result=settings.keep_result,
        on_startup=startup,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
    )
    try:
        await worker.main()
    finally:
        await worker.close()
    return worker


# ---- Students -------------------------------------------------------------------------


@dataclass
class Student:
    http: httpx.AsyncClient
    user_id: uuid.UUID


@asynccontextmanager
async def api_client(app: FastAPI, ip: str = "192.0.2.1") -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=(ip, 50000))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="https://test/api/v1",
        headers={"Origin": FAKE_ENV["APP_ORIGIN"]},
    ) as client:
        yield client


async def register(
    http: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession], name: str
) -> uuid.UUID:
    body = {
        "username": name,
        "email": f"{name}@example.test",
        "password": PASSWORD,
        "password_confirm": PASSWORD,
    }
    assert (await http.post("/auth/register", json=body)).status_code == 201
    async with sessions() as db:
        user_id = await db.scalar(select(User.id).where(User.username == name))
    assert user_id is not None
    return user_id


@pytest.fixture
async def student(
    api: FastAPI, sessions: async_sessionmaker[AsyncSession], worker_ctx: dict[str, Any]
) -> AsyncIterator[Student]:
    """A student linked through `POST /erp/link`, with the `normal` scenario stored."""
    async with api_client(api) as http:
        user_id = await register(http, sessions, "student_1")
        body = {"erp_username": USERNAME, "erp_password": MOCK_PASSWORD, "consent": True}
        resp = await http.post("/erp/link", json=body)
        assert resp.status_code == 202, resp.text
        await run_worker(worker_ctx)
        assert (await http.get(f"/sync/{resp.json()['job_id']}")).json()["status"] == "succeeded"
        yield Student(http, user_id)


async def request_sync(student: Student, fake_clock: FakeClock) -> str:
    fake_clock.advance(COOLDOWN_S)
    resp = await student.http.post("/sync")
    assert resp.status_code == 202, resp.text
    job_id: str = resp.json()["job_id"]
    return job_id


async def sync_now(
    student: Student, fake_clock: FakeClock, worker_ctx: dict[str, Any]
) -> dict[str, Any]:
    """`POST /sync`, run the worker, and return what `GET /sync/{id}` shows (SYNC-03)."""
    job_id = await request_sync(student, fake_clock)
    await run_worker(worker_ctx)
    body: dict[str, Any] = (await student.http.get(f"/sync/{job_id}")).json()
    return body


async def attempts(sessions: async_sessionmaker[AsyncSession], job_id: str) -> int:
    """ERP attempts the job made: the first, plus one per SYNC-06 retry."""
    async with sessions() as db:
        row = await db.get(SyncJob, uuid.UUID(job_id))
    assert row is not None
    return row.attempt + 1


# ---- Stored data ----------------------------------------------------------------------


def _row(obj: Any) -> tuple[Any, ...]:
    return tuple(getattr(obj, column.key) for column in obj.__table__.columns)


async def stored_data(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> Any:
    """Every row the sync writes for this student, in a stable order."""
    async with sessions() as db:
        data: dict[str, Any] = {}
        for model in DATA_MODELS:
            rows = await db.scalars(select(model).where(model.user_id == user_id))
            data[model.__tablename__] = sorted(map(_row, rows), key=repr)
        attendance = await db.scalars(
            select(Attendance).join(Subject).where(Subject.user_id == user_id)
        )
        data["attendance"] = sorted(map(_row, attendance), key=repr)
    assert data["subjects"] and data["attendance"]  # the link stored something
    return data


async def link_row(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> dict[str, Any]:
    async with sessions() as db:
        link = await db.get(ErpLink, user_id)
    assert link is not None
    return {column.key: getattr(link, column.key) for column in ErpLink.__table__.columns}


# ---- ERP errors that end the job --------------------------------------------------------

STATUS_FAULTS = [
    # (fault, error code, ERP attempts: SYNC-06 retries only outages and 429)
    pytest.param({"kind": "status", "status": 403}, "ERP_FORBIDDEN", 1, id="403"),
    pytest.param({"kind": "status", "status": 429}, "ERP_RATE_LIMITED", 4, id="429"),
    pytest.param({"kind": "status", "status": 500}, "ERP_UNAVAILABLE", 4, id="500"),
    pytest.param({"kind": "status", "status": 502}, "ERP_UNAVAILABLE", 4, id="502"),
    pytest.param({"kind": "status", "status": 503}, "ERP_UNAVAILABLE", 4, id="503"),
    pytest.param({"kind": "slow", "delay_s": 3}, "ERP_UNAVAILABLE", 4, id="timeout"),
]


@pytest.mark.parametrize("mode", ["token_only", "stored"])
@pytest.mark.parametrize(("spec", "code", "tries"), STATUS_FAULTS)
async def test_erp_error_fails_the_sync_and_keeps_the_data(  # SYNC-04, SYNC-05, SYNC-06
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    redis: Redis,
    worker_ctx: dict[str, Any],
    fake_clock: FakeClock,
    spec: dict[str, Any],
    code: str,
    tries: int,
) -> None:
    before = await stored_data(sessions, student.user_id)
    link_before = await link_row(sessions, student.user_id)
    await fault(admin, **spec, target="attendance")

    job = await sync_now(student, fake_clock, worker_ctx)

    assert (job["status"], job["error_code"]) == ("failed", code)
    assert await attempts(sessions, job["job_id"]) == tries
    assert await erp_requests(admin, "attendance") >= tries
    assert await stored_data(sessions, student.user_id) == before
    assert await link_row(sessions, student.user_id) == link_before  # still `active`
    link = (await student.http.get("/erp/link")).json()
    assert (link["status"], link["pending_job_id"]) == ("active", None)


# ---- 401: token expiry and a refused password -----------------------------------------


async def test_token_only_expiry_asks_for_the_password_and_keeps_the_data(  # ERP-08, ERP-11
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    redis: Redis,
    worker_ctx: dict[str, Any],
    fake_clock: FakeClock,
) -> None:
    before = await stored_data(sessions, student.user_id)
    (await admin.post("/__admin/expire-tokens")).raise_for_status()

    job = await sync_now(student, fake_clock, worker_ctx)

    assert (job["status"], job["error_code"]) == ("failed", "ERP_SESSION_EXPIRED")
    assert await attempts(sessions, job["job_id"]) == 1
    assert not await has_token(redis, student.user_id)
    link = (await student.http.get("/erp/link")).json()
    assert (link["status"], link["session_expired"]) == ("active", True)
    assert await stored_data(sessions, student.user_id) == before
    fake_clock.advance(COOLDOWN_S)
    blocked = await student.http.post("/sync")
    assert (blocked.status_code, blocked.json()["error"]["code"]) == (409, "ERP_SESSION_EXPIRED")

    # The student re-enters the password; syncs work again.
    resp = await student.http.post("/erp/refresh", json={"erp_password": MOCK_PASSWORD})
    assert resp.status_code == 202
    await run_worker(worker_ctx)
    assert (await student.http.get(f"/sync/{resp.json()['job_id']}")).json()["status"] == (
        "succeeded"
    )
    assert (await sync_now(student, fake_clock, worker_ctx))["status"] == "succeeded"


@pytest.mark.parametrize("mode", ["stored"])
async def test_stored_expiry_logs_in_again_once(  # ERP-11, SYNC-11
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    worker_ctx: dict[str, Any],
    fake_clock: FakeClock,
) -> None:
    logins = await erp_requests(admin, "authenticate")
    (await admin.post("/__admin/expire-tokens")).raise_for_status()

    job = await sync_now(student, fake_clock, worker_ctx)

    assert job["status"] == "succeeded"
    assert await erp_requests(admin, "authenticate") == logins + 1


@pytest.mark.parametrize("mode", ["stored"])
async def test_stored_password_refused_marks_the_link_invalid(  # ERP-10, A-47
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    worker_ctx: dict[str, Any],
    fake_clock: FakeClock,
) -> None:
    before = await stored_data(sessions, student.user_id)
    (await admin.post("/__admin/expire-tokens")).raise_for_status()
    await fault(admin, kind="status", status=401, target="authenticate")

    job = await sync_now(student, fake_clock, worker_ctx)

    assert (job["status"], job["error_code"]) == ("failed", "ERP_AUTH_INVALID")
    assert await attempts(sessions, job["job_id"]) == 1
    assert (await student.http.get("/erp/link")).json()["status"] == "invalid"
    assert await stored_data(sessions, student.user_id) == before
    fake_clock.advance(COOLDOWN_S)
    blocked = await student.http.post("/sync")
    assert (blocked.status_code, blocked.json()["error"]["code"]) == (409, "ERP_SESSION_EXPIRED")


# ---- Bad shape and bad data ---------------------------------------------------------------

BAD_RESPONSES = [
    pytest.param("changed-shape", "ERP_SCHEMA_CHANGED", id="bad-shape"),
    pytest.param("invalid-data", "ERP_DATA_INVALID", id="bad-data"),
]


@pytest.mark.parametrize("mode", ["stored"])
@pytest.mark.parametrize(("scenario", "code"), BAD_RESPONSES)
async def test_bad_response_on_sync_changes_nothing(  # SYNC-05, ERP-CONTRACT §5
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    redis: Redis,
    worker_ctx: dict[str, Any],
    fake_clock: FakeClock,
    scenario: str,
    code: str,
) -> None:
    before = await stored_data(sessions, student.user_id)
    link_before = await link_row(sessions, student.user_id)
    # The mock picks the scenario at login; [stored] logs in again without a token.
    (await admin.post("/__admin/users", json={USERNAME: scenario})).raise_for_status()
    await redis.delete(token_key(student.user_id))

    job = await sync_now(student, fake_clock, worker_ctx)

    assert (job["status"], job["error_code"]) == ("failed", code)
    assert await attempts(sessions, job["job_id"]) == 1
    assert await stored_data(sessions, student.user_id) == before
    link_after = await link_row(sessions, student.user_id)
    for key in ("anomaly_hash", "anomaly_count"):  # rule-4 bookkeeping only (SRS 6.3)
        link_before.pop(key), link_after.pop(key)
    assert link_after == link_before


@pytest.mark.parametrize(("scenario", "code"), BAD_RESPONSES)
async def test_bad_response_on_refresh_changes_nothing(  # SYNC-05, ERP-08, A-21
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    worker_ctx: dict[str, Any],
    scenario: str,
    code: str,
) -> None:
    before = await stored_data(sessions, student.user_id)
    link_before = await link_row(sessions, student.user_id)
    (await admin.post("/__admin/users", json={USERNAME: scenario})).raise_for_status()

    resp = await student.http.post("/erp/refresh", json={"erp_password": MOCK_PASSWORD})
    assert resp.status_code == 202
    await run_worker(worker_ctx)

    job = (await student.http.get(f"/sync/{resp.json()['job_id']}")).json()
    assert (job["status"], job["error_code"]) == ("failed", code)
    assert await stored_data(sessions, student.user_id) == before
    assert await link_row(sessions, student.user_id) == link_before


# ---- Circuit breaker ----------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["token_only", "stored"])
async def test_open_circuit_fails_fast_then_one_probe_closes_it(  # SYNC-08
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    redis: Redis,
    worker_ctx: dict[str, Any],
    fake_clock: FakeClock,
) -> None:
    before = await stored_data(sessions, student.user_id)
    job_id = await request_sync(student, fake_clock)  # moves the clock past the cooldown
    circuit = CircuitBreaker(redis)
    for _ in range(10):
        await circuit.record(ErpUnavailable("attendance"))
    assert await circuit.state() == "open"
    calls = await total_requests(admin)

    await run_worker(worker_ctx)

    job = (await student.http.get(f"/sync/{job_id}")).json()
    assert (job["status"], job["error_code"]) == ("failed", "CIRCUIT_OPEN")
    assert await total_requests(admin) == calls  # no HTTP call while open
    assert await stored_data(sessions, student.user_id) == before

    fake_clock.advance(10 * 60)  # open for 10 minutes, then one probe
    assert (await sync_now(student, fake_clock, worker_ctx))["status"] == "succeeded"
    assert await circuit.state() == "closed"


# ---- Crash mid-sync -----------------------------------------------------------------------


def worker_env(database_url: str, erp_url: str) -> dict[str, str]:
    """worker-erp's environment, pointed at the test database, Redis db 15 and the mock."""
    return {
        **{k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "UV_CACHE_DIR")},
        **FAKE_ENV,
        "DATABASE_URL": database_url,
        "REDIS_URL": os.environ["TEST_REDIS_URL"],
        "ERP_SEAL_PRIVATE_KEY": TEST_SEAL_PRIVATE_KEY,
        "ERP_AUTH_URL": erp_url,
        "ERP_API_URL": erp_url,
        "ERP_CREDENTIAL_MODE": "token_only",
    }


async def wait_for(condition: Any, timeout_s: float = 20.0) -> None:
    async with asyncio.timeout(timeout_s):
        while not await condition():  # noqa: ASYNC110 (polling the mock's stats over HTTP)
            await asyncio.sleep(0.05)


@pytest.fixture
def no_worker_left() -> Iterator[list[asyncio.subprocess.Process]]:
    procs: list[asyncio.subprocess.Process] = []
    yield procs
    for proc in procs:
        if proc.returncode is None:
            proc.kill()


async def test_worker_killed_mid_sync_keeps_the_data_and_the_job_reruns(  # REL-04, SYNC-04
    student: Student,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    redis: Redis,
    worker_ctx: dict[str, Any],
    fake_clock: FakeClock,
    migrated: str,
    erp_url: str,
    no_worker_left: list[asyncio.subprocess.Process],
) -> None:
    before = await stored_data(sessions, student.user_id)
    # The attendance call answers; the calendar call hangs, so the kill lands mid-sync.
    await fault(admin, kind="slow", delay_s=60, target="calendar_month")
    job_id = await request_sync(student, fake_clock)

    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "arq",
        "app.worker_erp.WorkerSettings",
        cwd=BACKEND,
        env=worker_env(migrated, erp_url),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    no_worker_left.append(proc)

    async def hanging_on_calendar() -> bool:
        stats = (await admin.get("/__admin/stats")).json()
        return bool(stats["in_flight"]) and "attendance" in stats["requests"]

    await wait_for(hanging_on_calendar)
    proc.send_signal(signal.SIGKILL)
    output, _ = await proc.communicate()

    # What the crash left: the row `running`, the lock held, the Arq job queued.
    async with sessions() as db:
        row = await db.get(SyncJob, uuid.UUID(job_id))
    assert row is not None and row.status == "running"
    assert await redis.get(jobs.lock_key(student.user_id)) == job_id
    assert await stored_data(sessions, student.user_id) == before
    for secret in (MOCK_PASSWORD, USERNAME.upper(), USERNAME, PASSWORD):
        assert secret not in output.decode(errors="replace")  # rule 6

    # Arq's in-progress marker expires after the job timeout; then the job runs again,
    # takes over its own lock (REL-04) and finishes.
    await redis.delete(f"arq:in-progress:{job_id}")
    await fault(admin, kind="slow", delay_s=0, target="calendar_month")
    await run_worker(worker_ctx)

    job = (await student.http.get(f"/sync/{job_id}")).json()
    assert job["status"] == "succeeded"
    assert not await redis.exists(jobs.lock_key(student.user_id))


# ---- At most 5 ERP jobs at once ---------------------------------------------------------


@pytest.mark.parametrize("mode", ["stored"])
async def test_twelve_students_syncing_never_exceed_five_erp_jobs(  # SYNC-07, PERF-04
    api: FastAPI,
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    worker_ctx: dict[str, Any],
) -> None:
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, MOCK_PASSWORD)
    job_ids: list[tuple[httpx.AsyncClient, str]] = []
    async with AsyncExitStack() as stack:
        for n in range(12):
            http = await stack.enter_async_context(api_client(api, ip=f"192.0.2.{n + 10}"))
            user_id = await register(http, sessions, f"student_{n}")
            async with sessions.begin() as db:
                # Seeded: the mock gives every login the same ERP user id (A-44).
                db.add(
                    ErpLink(
                        user_id=user_id,
                        erp_username=f"test{n:04d}",
                        erp_user_id=f"9{n:04d}",
                        erp_student_id="0",
                        secret_ciphertext=ciphertext,
                        status="active",
                    )
                )
            resp = await http.post("/sync")
            assert resp.status_code == 202, resp.text
            job_ids.append((http, resp.json()["job_id"]))
        await fault(admin, kind="slow", delay_s=0.2, target="data")

        worker = await run_worker(worker_ctx)

        assert worker.jobs_complete == 12
        for http, job_id in job_ids:
            assert (await http.get(f"/sync/{job_id}")).json()["status"] == "succeeded"
    stats = (await admin.get("/__admin/stats")).json()
    assert 2 <= stats["max_concurrent"] <= 5

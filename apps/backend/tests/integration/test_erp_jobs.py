"""worker-erp jobs on a real Postgres and Redis (SRS ERP-03/04/05, ERP-10, SYNC-06/07/08, REL-04).

The ERP is `tools/mock-erp` served in-process over `httpx.ASGITransport`, with
its admin API injecting faults. Nothing here calls a real ERP or the network
(CLAUDE.md hard rule 2).
"""

import importlib.util
import json
import logging
import logging.config
import os
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from arq import Retry, create_pool
from arq.connections import RedisSettings
from arq.logs import default_log_config
from arq.worker import Worker
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import CredentialMode, get_worker_erp_settings
from app.core.logging import configure_logging
from app.core.queue import ERP_QUEUE
from app.core.sealing import seal
from app.db.models import AuditEvent, ErpLink, SyncJob, User
from app.erp.circuit import FAILURE_THRESHOLD, CircuitBreaker
from app.erp.client import ErpClient, make_http_client, user_agent
from app.erp.credentials import TokenCache, make_credential_provider
from app.erp.errors import ErpUnavailable
from app.jobs import erp as jobs
from app.services import sync
from tests.conftest import TEST_SEAL_PUBLIC_KEY

pytestmark = pytest.mark.integration

MOCK_ERP = Path(__file__).resolve().parents[4] / "tools" / "mock-erp" / "main.py"
MOCK_PASSWORD = "mock-password"  # the mock's fixed, fake password (A-44)
USERNAME = "test0001"  # also the auid (ERP-CONTRACT §2)
ERP_USER_ID = "101"  # the mock's synthetic login fixture
TTL_S = 3300


def _load_mock_erp() -> Any:
    spec = importlib.util.spec_from_file_location("mock_erp_main", MOCK_ERP)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mock_erp = _load_mock_erp()


@pytest.fixture
def erp_app() -> FastAPI:
    app: FastAPI = mock_erp.create_app()
    return app


@pytest.fixture
async def admin(erp_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=erp_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://mock-erp") as client:
        yield client


@pytest.fixture
async def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # erp_user_id is unique and the mock gives every login the same one.
    async with engine.begin() as conn:
        await conn.execute(delete(ErpLink))
    return async_sessionmaker(engine, expire_on_commit=False)


def make_ctx(
    mode: CredentialMode,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    monkeypatch.setenv("ERP_CREDENTIAL_MODE", mode)
    get_worker_erp_settings.cache_clear()
    http = make_http_client(
        user_agent("https://app.example"), transport=httpx.ASGITransport(app=erp_app)
    )
    client = ErpClient(http, "http://mock-erp", "http://mock-erp")
    return {
        "sessions": sessions,
        "app_redis": redis,
        "client": client,
        "creds": make_credential_provider(get_worker_erp_settings(), redis, client),
        "circuit": CircuitBreaker(redis),
        "job_try": 1,
    }


@pytest.fixture
def ctx(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    return make_ctx("token_only", sessions, redis, erp_app, monkeypatch)


async def new_user(sessions: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    user_id = uuid.uuid4()
    async with sessions.begin() as db:
        await db.execute(
            insert(User).values(
                id=user_id,
                username=f"student-{user_id.hex[:8]}",
                email=f"{user_id.hex}@example.test",
                password_hash="not-a-real-hash",
            )
        )
    return user_id


async def new_job(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, kind: str = "link"
) -> uuid.UUID:
    job_id = uuid.uuid4()
    trigger = "link" if kind == "link" else "manual"
    async with sessions.begin() as db:
        db.add(SyncJob(id=job_id, user_id=user_id, kind=kind, trigger=trigger, status="queued"))
    return job_id


async def job(sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID) -> SyncJob:
    async with sessions() as db:
        row = await db.get(SyncJob, job_id)
    assert row is not None
    return row


async def erp_link(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> ErpLink | None:
    async with sessions() as db:
        return await db.get(ErpLink, user_id)


async def run_link(
    ctx: dict[str, Any],
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    username: str = USERNAME,
    password: str = MOCK_PASSWORD,
) -> None:
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, password)
    await jobs.link_erp(ctx, str(job_id), str(user_id), username, ciphertext)


async def linked_user(ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    user_id = await new_user(sessions)
    await run_link(ctx, user_id, await new_job(sessions, user_id))
    return user_id


async def fault(admin: httpx.AsyncClient, **spec: Any) -> None:
    (await admin.post("/__admin/config", json={"fault": spec})).raise_for_status()


async def stats(admin: httpx.AsyncClient) -> dict[str, Any]:
    body: dict[str, Any] = (await admin.get("/__admin/stats")).json()
    return body


def ok_calls(stats: dict[str, Any]) -> Counter[str]:
    """2xx requests per mock ERP route."""
    return Counter(
        {route: by_status.get("200", 0) for route, by_status in stats["requests"].items()}
    )


def defer_s(info: pytest.ExceptionInfo[Retry]) -> float:
    return (info.value.defer_score or 0) / 1000


# ---- link_erp ---------------------------------------------------------------


@pytest.mark.parametrize("mode", ["token_only", "stored"])
async def test_link_stores_the_link_and_caches_the_token(
    mode: CredentialMode,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # ERP-03, ERP-07
    ctx = make_ctx(mode, sessions, redis, erp_app, monkeypatch)
    user_id = await new_user(sessions)
    job_id = await new_job(sessions, user_id)
    await run_link(ctx, user_id, job_id)

    row = await job(sessions, job_id)
    assert (row.status, row.error_code, row.attempt) == ("succeeded", None, 0)
    assert row.started_at is not None and row.finished_at is not None

    link = await erp_link(sessions, user_id)
    assert link is not None
    assert (link.erp_username, link.erp_user_id, link.status) == (USERNAME, ERP_USER_ID, "active")
    assert link.erp_student_id and link.semester_no and link.last_ok_at
    assert (link.secret_ciphertext is not None) == (mode == "stored")
    assert await TokenCache(redis, TTL_S).exists(user_id)
    assert not await redis.exists(jobs.lock_key(user_id))  # released

    async with sessions() as db:
        actions = (
            await db.scalars(select(AuditEvent.action).where(AuditEvent.user_id == user_id))
        ).all()
    assert actions == ["erp_link"]  # A-42


async def test_refresh_updates_the_link_and_audits_a_refresh(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ERP-08
    user_id = await linked_user(ctx, sessions)
    job_id = await new_job(sessions, user_id, kind="refresh")
    await run_link(ctx, user_id, job_id)

    assert (await job(sessions, job_id)).status == "succeeded"
    async with sessions() as db:
        actions = (
            await db.scalars(
                select(AuditEvent.action)
                .where(AuditEvent.user_id == user_id)
                .order_by(AuditEvent.id)
            )
        ).all()
    assert sorted(actions) == ["erp_link", "erp_refresh"]


async def test_wrong_password_stores_nothing(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:  # ERP-04
    user_id = await new_user(sessions)
    job_id = await new_job(sessions, user_id)
    await run_link(ctx, user_id, job_id, password="wrong-password")

    row = await job(sessions, job_id)
    assert (row.status, row.error_code) == ("failed", "ERP_AUTH_INVALID")
    assert await erp_link(sessions, user_id) is None
    assert not await TokenCache(redis, TTL_S).exists(user_id)


async def audit_actions(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> list[str]:
    async with sessions() as db:
        rows = await db.scalars(select(AuditEvent.action).where(AuditEvent.user_id == user_id))
        return sorted(rows.all())


@pytest.mark.parametrize("mode", ["token_only", "stored"])
@pytest.mark.parametrize("kind", ["refresh", "link"])
async def test_wrong_password_on_refresh_or_relink_leaves_the_link_alone(
    kind: str,
    mode: CredentialMode,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # ERP-10, ERP-04, A-47
    ctx = make_ctx(mode, sessions, redis, erp_app, monkeypatch)
    user_id = await linked_user(ctx, sessions)
    before = await erp_link(sessions, user_id)
    token = await TokenCache(redis, TTL_S).get(user_id)
    assert before is not None and token is not None

    job_id = await new_job(sessions, user_id, kind=kind)
    await run_link(ctx, user_id, job_id, password="wrong-password")

    row = await job(sessions, job_id)
    assert (row.status, row.error_code, row.attempt) == ("failed", "ERP_AUTH_INVALID", 0)
    after = await erp_link(sessions, user_id)
    assert after is not None and after.status == "active"
    fields = ("erp_student_id", "semester_no", "secret_ciphertext", "last_ok_at")
    assert [getattr(after, f) for f in fields] == [getattr(before, f) for f in fields]
    assert await TokenCache(redis, TTL_S).get(user_id) == token  # a typo doesn't log them out
    assert await audit_actions(sessions, user_id) == ["erp_link"]

    # The student can simply try again (ERP-06 rate-limits guessing, in the route).
    retry = await new_job(sessions, user_id, kind=kind)
    await run_link(ctx, user_id, retry)
    assert (await job(sessions, retry)).status == "succeeded"


async def test_wrong_password_relink_keeps_an_invalid_link_invalid(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ERP-10, A-47
    user_id = await linked_user(ctx, sessions)
    await sync.mark_invalid(sessions, user_id)

    job_id = await new_job(sessions, user_id)
    await run_link(ctx, user_id, job_id, password="wrong-password")
    assert (await job(sessions, job_id)).error_code == "ERP_AUTH_INVALID"
    link = await erp_link(sessions, user_id)
    assert link is not None and link.status == "invalid"

    await run_link(ctx, user_id, await new_job(sessions, user_id))  # right password
    link = await erp_link(sessions, user_id)
    assert link is not None and link.status == "active"


async def test_failed_first_sync_after_login_drops_the_new_token(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    admin: httpx.AsyncClient,
) -> None:  # A-21
    user_id = await new_user(sessions)
    await fault(admin, kind="status", status=403, target="attendance")
    job_id = await new_job(sessions, user_id)
    await run_link(ctx, user_id, job_id)

    assert (await job(sessions, job_id)).error_code == "ERP_FORBIDDEN"
    assert await erp_link(sessions, user_id) is None
    assert not await TokenCache(redis, TTL_S).exists(user_id)


async def test_erp_account_linked_once(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:  # ERP-05
    await linked_user(ctx, sessions)
    second = await new_user(sessions)
    job_id = await new_job(sessions, second)
    # Another username, but the mock gives every login the same ERP user id.
    await run_link(ctx, second, job_id, username="test0002")

    row = await job(sessions, job_id)
    assert (row.status, row.error_code) == ("failed", "ERP_ACCOUNT_IN_USE")
    assert await erp_link(sessions, second) is None
    assert not await TokenCache(redis, TTL_S).exists(second)


async def test_link_retries_an_outage_once_then_stores_nothing(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    admin: httpx.AsyncClient,
) -> None:  # SYNC-06, A-21
    await fault(admin, kind="status", status=503, target="data")
    user_id = await new_user(sessions)
    job_id = await new_job(sessions, user_id)

    with pytest.raises(Retry) as info:
        await run_link(ctx, user_id, job_id)
    assert 24 <= defer_s(info) <= 36  # 30 s ± 20%
    row = await job(sessions, job_id)
    assert (row.status, row.attempt) == ("queued", 1)
    assert not await TokenCache(redis, TTL_S).exists(user_id)

    ctx["job_try"] = 2
    await run_link(ctx, user_id, job_id)  # no second retry
    row = await job(sessions, job_id)
    assert (row.status, row.error_code) == ("failed", "ERP_UNAVAILABLE")
    assert await erp_link(sessions, user_id) is None


# ---- sync_user --------------------------------------------------------------


async def test_sync_uses_the_cached_token_and_stored_reference(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
) -> None:  # SYNC-11, A-33
    user_id = await linked_user(ctx, sessions)
    before = await stats(admin)
    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))

    assert (await job(sessions, job_id)).status == "succeeded"
    after = await stats(admin)
    assert ok_calls(after) - ok_calls(before) == {"attendance": 1}


async def test_sync_retries_outages_at_30s_2min_10min(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
) -> None:  # SYNC-06
    user_id = await linked_user(ctx, sessions)
    job_id = await new_job(sessions, user_id, kind="sync")
    await fault(admin, kind="status", status=503, target="attendance", times=3)

    for attempt, base in enumerate((30, 120, 600), start=1):
        with pytest.raises(Retry) as info:
            await jobs.sync_user(ctx, str(job_id), str(user_id))
        assert base * 0.8 <= defer_s(info) <= base * 1.2
        row = await job(sessions, job_id)
        assert (row.status, row.attempt) == ("queued", attempt)
        ctx["job_try"] += 1

    await jobs.sync_user(ctx, str(job_id), str(user_id))
    assert (await job(sessions, job_id)).status == "succeeded"


async def test_sync_gives_up_after_three_retries(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
) -> None:  # SYNC-06
    user_id = await linked_user(ctx, sessions)
    job_id = await new_job(sessions, user_id, kind="sync")
    await fault(admin, kind="status", status=429, target="attendance")

    for _ in range(3):
        with pytest.raises(Retry):
            await jobs.sync_user(ctx, str(job_id), str(user_id))
        ctx["job_try"] += 1
    await jobs.sync_user(ctx, str(job_id), str(user_id))
    row = await job(sessions, job_id)
    assert (row.status, row.error_code, row.attempt) == ("failed", "ERP_RATE_LIMITED", 3)


@pytest.mark.parametrize(
    ("scenario", "status", "code"),
    [("normal", 403, "ERP_FORBIDDEN"), ("changed-shape", None, "ERP_SCHEMA_CHANGED")],
)
async def test_errors_that_never_retry(
    scenario: str,
    status: int | None,
    code: str,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # SYNC-06
    # Stored mode, so the sync logs in again and picks up the user's new scenario.
    ctx = make_ctx("stored", sessions, redis, erp_app, monkeypatch)
    user_id = await linked_user(ctx, sessions)
    await ctx["creds"].drop_token(user_id)
    await admin.post("/__admin/users", json={USERNAME: scenario})
    if status is not None:
        await fault(admin, kind="status", status=status, target="attendance")

    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))
    row = await job(sessions, job_id)
    assert (row.status, row.error_code, row.attempt) == ("failed", code, 0)


async def test_token_only_expired_token_ends_session_expired(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
) -> None:  # ERP-11, SYNC-06
    user_id = await linked_user(ctx, sessions)
    await admin.post("/__admin/expire-tokens")
    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))

    row = await job(sessions, job_id)
    assert (row.status, row.error_code, row.attempt) == ("failed", "ERP_SESSION_EXPIRED", 0)
    link = await erp_link(sessions, user_id)
    assert link is not None and link.status == "active"


async def test_background_relogin_401_marks_the_link_invalid(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # ERP-10
    ctx = make_ctx("stored", sessions, redis, erp_app, monkeypatch)
    user_id = await linked_user(ctx, sessions)
    await admin.post("/__admin/expire-tokens")
    await fault(admin, kind="status", status=401, target="authenticate")  # password changed

    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))

    row = await job(sessions, job_id)
    assert (row.status, row.error_code) == ("failed", "ERP_AUTH_INVALID")
    link = await erp_link(sessions, user_id)
    assert link is not None and link.status == "invalid"


async def test_sync_without_a_link_ends_session_expired(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # ERP-09 (unlinked after queueing)
    user_id = await new_user(sessions)
    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))
    assert (await job(sessions, job_id)).error_code == "ERP_SESSION_EXPIRED"


async def test_open_circuit_fails_fast(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    admin: httpx.AsyncClient,
) -> None:  # SYNC-08
    user_id = await linked_user(ctx, sessions)
    breaker = CircuitBreaker(redis)
    for _ in range(FAILURE_THRESHOLD):
        await breaker.record(ErpUnavailable("attendance_summary", 503))
    before = await stats(admin)

    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))
    row = await job(sessions, job_id)
    assert (row.status, row.error_code, row.attempt) == ("failed", "CIRCUIT_OPEN", 0)
    assert (await stats(admin))["requests"] == before["requests"]


async def test_outages_are_recorded_in_the_circuit(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    admin: httpx.AsyncClient,
) -> None:  # SYNC-08
    user_id = await linked_user(ctx, sessions)
    await fault(admin, kind="status", status=503, target="attendance")
    job_id = await new_job(sessions, user_id, kind="sync")
    with pytest.raises(Retry):
        await jobs.sync_user(ctx, str(job_id), str(user_id))
    assert await redis.zcard("circuit:erp:failures") == 1


# ---- lock (REL-04) ----------------------------------------------------------


async def test_lock_held_by_another_job_defers_without_spending_a_retry(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:  # REL-04
    user_id = await linked_user(ctx, sessions)
    await redis.set(jobs.lock_key(user_id), "other-job", ex=40)
    job_id = await new_job(sessions, user_id, kind="sync")

    with pytest.raises(Retry) as info:
        await jobs.sync_user(ctx, str(job_id), str(user_id))
    assert 30 <= defer_s(info) <= 40
    row = await job(sessions, job_id)
    assert (row.status, row.attempt) == ("queued", 0)
    assert await redis.get(jobs.lock_key(user_id)) == "other-job"  # not ours to delete


async def test_lock_wait_ends_in_job_timeout_on_the_last_try(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:  # REL-04
    user_id = await linked_user(ctx, sessions)
    await redis.set(jobs.lock_key(user_id), "other-job", ex=120)
    job_id = await new_job(sessions, user_id, kind="sync")
    ctx["job_try"] = jobs.MAX_TRIES

    await jobs.sync_user(ctx, str(job_id), str(user_id))
    row = await job(sessions, job_id)
    assert (row.status, row.error_code) == ("failed", "JOB_TIMEOUT")
    assert await redis.get(jobs.lock_key(user_id)) == "other-job"


async def test_rerun_after_a_crash_takes_over_its_own_lock(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], redis: Redis
) -> None:  # REL-04
    user_id = await linked_user(ctx, sessions)
    job_id = await new_job(sessions, user_id, kind="sync")
    await redis.set(jobs.lock_key(user_id), str(job_id), ex=120)  # left by the crashed try
    ctx["job_try"] = 2

    await jobs.sync_user(ctx, str(job_id), str(user_id))
    assert (await job(sessions, job_id)).status == "succeeded"
    assert not await redis.exists(jobs.lock_key(user_id))


async def test_unexpected_error_fails_the_job_without_logging_its_message(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # REL-04, rule 6
    configure_logging()
    user_id = await linked_user(ctx, sessions)

    async def broken(*_args: object) -> None:
        raise RuntimeError("detail-sentinel-3141")

    monkeypatch.setattr(sync, "sync", broken)
    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))

    row = await job(sessions, job_id)
    assert (row.status, row.error_code) == ("failed", "INTERNAL_ERROR")
    assert not await redis.exists(jobs.lock_key(user_id))
    out = capsys.readouterr().out
    assert "detail-sentinel-3141" not in out
    crash = [json.loads(line) for line in out.splitlines() if "erp_job_crashed" in line]
    assert crash and crash[0]["error"] == "RuntimeError" and crash[0]["job_id"] == str(job_id)


async def test_job_logs_carry_no_credentials_or_ids(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # rule 6
    configure_logging()
    ctx = make_ctx("stored", sessions, redis, erp_app, monkeypatch)
    user_id = await linked_user(ctx, sessions)
    await admin.post("/__admin/expire-tokens")
    await jobs.sync_user(ctx, str(await new_job(sessions, user_id, kind="sync")), str(user_id))

    out = capsys.readouterr().out
    assert "erp_relogin" in out
    for secret in (USERNAME, MOCK_PASSWORD, f'"{ERP_USER_ID}"', str(user_id)):
        assert secret not in out


# ---- worker (SYNC-07) ---------------------------------------------------------


@pytest.fixture
def worker_settings() -> Any:
    # Imported here: the module reads WorkerErpSettings at import, after fake_env.
    from app import worker_erp

    return worker_erp.WorkerSettings


def test_worker_settings(worker_settings: Any) -> None:  # SYNC-07, rule 6
    assert worker_settings.queue_name == ERP_QUEUE
    assert worker_settings.max_jobs == 5
    assert worker_settings.keep_result == 0
    assert worker_settings.job_timeout < jobs.LOCK_TTL_S
    assert {f.name for f in worker_settings.functions} == {"link_erp", "sync_user"}
    assert all(f.max_tries == jobs.MAX_TRIES for f in worker_settings.functions)


@pytest.fixture
def arq_cli_logging() -> Iterator[None]:
    """Logging as the `arq` CLI sets it up before the worker starts."""
    logging.config.dictConfig(default_log_config(verbose=False))
    yield
    logging.getLogger("arq").handlers.clear()


async def test_startup_hides_arq_call_log_after_cli_logging(
    worker_settings: Any, arq_cli_logging: None
) -> None:  # rule 6
    assert logging.getLogger("arq.worker").getEffectiveLevel() == logging.INFO
    ctx: dict[str, Any] = {}
    await worker_settings.on_startup(ctx)
    try:
        assert logging.getLogger("arq.worker").getEffectiveLevel() >= logging.WARNING
    finally:
        await worker_settings.on_shutdown(ctx)


async def test_worker_runs_at_most_five_erp_jobs_at_once(
    worker_settings: Any,
    arq_cli_logging: None,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:  # SYNC-07, rule 6
    from app import worker_erp

    prepared = make_ctx("stored", sessions, redis, erp_app, monkeypatch)
    users = [await new_user(sessions) for _ in range(12)]
    ciphertext = seal(TEST_SEAL_PUBLIC_KEY, MOCK_PASSWORD)
    async with sessions.begin() as db:
        for n, user_id in enumerate(users):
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
    job_ids = [await new_job(sessions, user_id, kind="sync") for user_id in users]
    await fault(admin, kind="slow", delay_s=0.2, target="data")

    settings = RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"])  # set: `redis` ran
    pool = await create_pool(settings, default_queue_name=ERP_QUEUE)
    for job_id, user_id in zip(job_ids, users, strict=True):
        await pool.enqueue_job("sync_user", str(job_id), str(user_id), _job_id=str(job_id))

    async def startup(ctx: dict[Any, Any]) -> None:
        worker_erp.quiet_arq_call_log()
        ctx.update({k: v for k, v in prepared.items() if k != "job_try"})

    worker = Worker(
        functions=worker_settings.functions,
        queue_name=worker_settings.queue_name,
        redis_settings=settings,
        max_jobs=worker_settings.max_jobs,
        job_timeout=worker_settings.job_timeout,
        keep_result=worker_settings.keep_result,
        on_startup=startup,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
    )
    caplog.set_level(logging.INFO)
    try:
        await worker.main()
    finally:
        await worker.close()
        await pool.aclose()

    assert worker.jobs_complete == 12
    for job_id in job_ids:
        assert (await job(sessions, job_id)).status == "succeeded"
    assert 2 <= (await stats(admin))["max_concurrent"] <= 5
    assert not await redis.keys("arq:result:*")  # keep_result = 0
    assert "sync_user(" not in caplog.text  # arq's call log, with job args, is off

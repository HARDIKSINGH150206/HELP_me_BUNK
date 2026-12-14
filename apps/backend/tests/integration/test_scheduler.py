"""Scheduled syncs, the stuck-job sweep and the [token_only] auto-sync rule (P4-08; A-50).

Against Postgres and Redis db 15, with a fake clock (A-38). Jobs are queued
with Arq and inspected there; nothing runs them and nothing calls an ERP.
"""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import ModuleType
from typing import Any

import pytest
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.jobs import Job
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import IST
from app.core.config import CredentialMode
from app.core.erp_token import token_key
from app.core.errors import AppError
from app.core.queue import DEFAULT_QUEUE, ERP_QUEUE
from app.db.models import ErpLink, SyncJob, User
from app.services import schedule, sync_jobs
from tests.integration.conftest import FakeClock

pytestmark = pytest.mark.integration

# Monday 2026-10-05; the 09:00 slot's window [09:20, 09:25) holds jitter 20-24.
RUN = datetime(2026, 10, 5, 9, 25, 0, 123_456, tzinfo=IST)
DUE_JITTER = 22
OTHER_JITTER = 40


@pytest.fixture
def scheduler() -> ModuleType:
    # Imported here: the module reads SchedulerSettings at import, after fake_env.
    from app import scheduler

    return scheduler


@pytest.fixture
async def queue(redis: Redis) -> AsyncIterator[ArqRedis]:
    # TEST_REDIS_URL is set: the `redis` fixture checked it (database 15).
    pool = await create_pool(RedisSettings.from_dsn(os.environ["TEST_REDIS_URL"]))
    yield pool
    await pool.aclose()


def at(**delta: float) -> datetime:
    """The fake clock's start time, moved by `delta`."""
    return datetime(2026, 10, 5, 4, 0, tzinfo=UTC) + timedelta(**delta)


def user_id_with_jitter(minutes: int) -> uuid.UUID:
    while True:
        user_id = uuid.uuid4()
        if schedule.jitter_minutes(user_id) == minutes:
            return user_id


async def new_user(
    sessions: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID | None = None,
    *,
    last_active: datetime | None = None,
    deleted: bool = False,
) -> uuid.UUID:
    user_id = user_id or uuid.uuid4()
    created = last_active or datetime(2026, 9, 1, tzinfo=UTC)
    async with sessions.begin() as db:
        await db.execute(
            insert(User).values(
                id=user_id,
                username=f"student-{user_id.hex[:8]}",
                email=f"{user_id.hex}@example.test",
                password_hash="not-a-real-hash",
                created_at=created,
                last_active_at=last_active,
                deleted_at=created if deleted else None,
            )
        )
    return user_id


async def link(
    sessions: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    *,
    status: str = "active",
    last_ok_at: datetime | None = None,
) -> None:
    async with sessions.begin() as db:
        db.add(
            ErpLink(
                user_id=user_id,
                erp_username="test0001",
                erp_user_id=f"fake-{user_id.hex}",
                erp_student_id="fake-student",
                status=status,
                last_ok_at=last_ok_at,
            )
        )


async def add_job(
    sessions: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    *,
    status: str,
    created_at: datetime,
    started_at: datetime | None = None,
    kind: str = "sync",
    trigger: str = "manual",
) -> uuid.UUID:
    job_id = uuid.uuid4()
    async with sessions.begin() as db:
        db.add(
            SyncJob(
                id=job_id,
                user_id=user_id,
                kind=kind,
                trigger=trigger,
                status=status,
                created_at=created_at,
                started_at=started_at,
            )
        )
    return job_id


async def jobs_of(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> list[SyncJob]:
    async with sessions() as db:
        rows = await db.scalars(
            select(SyncJob).where(SyncJob.user_id == user_id).order_by(SyncJob.created_at)
        )
        return list(rows)


async def queued(queue: ArqRedis, job_id: uuid.UUID, queue_name: str = ERP_QUEUE) -> Any:
    return await Job(str(job_id), queue, _queue_name=queue_name).info()


def broken_enqueue(monkeypatch: pytest.MonkeyPatch, queue: ArqRedis) -> None:
    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise RedisError("down")

    monkeypatch.setattr(queue, "enqueue_job", refuse)


# ---- Scheduled syncs (SYNC-09) --------------------------------------------------------


async def test_scheduled_run_queues_exactly_the_users_due(  # SYNC-09
    sessions: async_sessionmaker[AsyncSession], queue: ArqRedis, fake_clock: FakeClock
) -> None:
    fake_clock.t = RUN.timestamp()
    now = RUN.astimezone(UTC)
    due = await new_user(sessions, user_id_with_jitter(DUE_JITTER), last_active=now)
    other_slot = await new_user(sessions, user_id_with_jitter(OTHER_JITTER), last_active=now)
    quiet = await new_user(
        sessions, user_id_with_jitter(DUE_JITTER), last_active=now - timedelta(days=8)
    )
    never_seen = await new_user(sessions, user_id_with_jitter(DUE_JITTER))  # created 1 Sep
    for user_id in (due, other_slot, quiet, never_seen):
        await link(sessions, user_id)

    assert await sync_jobs.enqueue_scheduled(sessions, queue, fake_clock.now()) == 1

    [row] = await jobs_of(sessions, due)
    assert (row.kind, row.trigger, row.status) == ("sync", "scheduled", "queued")
    info = await queued(queue, row.id)
    assert (info.function, info.args) == ("sync_user", (str(row.id), str(due)))
    for user_id in (other_slot, quiet, never_seen):
        assert await jobs_of(sessions, user_id) == []


async def test_quiet_user_is_queued_at_the_19_slot(  # SYNC-09
    sessions: async_sessionmaker[AsyncSession], queue: ArqRedis, fake_clock: FakeClock
) -> None:
    fake_clock.t = RUN.replace(hour=19).timestamp()
    user_id = await new_user(
        sessions,
        user_id_with_jitter(DUE_JITTER),
        last_active=RUN.astimezone(UTC) - timedelta(days=8),
    )
    await link(sessions, user_id)

    assert await sync_jobs.enqueue_scheduled(sessions, queue, fake_clock.now()) == 1


async def test_scheduler_skips_invalid_deleted_and_busy_users(  # SYNC-09, ERP-10
    sessions: async_sessionmaker[AsyncSession], queue: ArqRedis, fake_clock: FakeClock
) -> None:
    fake_clock.t = RUN.timestamp()
    now = RUN.astimezone(UTC)
    invalid = await new_user(sessions, user_id_with_jitter(DUE_JITTER), last_active=now)
    deleted = await new_user(
        sessions, user_id_with_jitter(DUE_JITTER), last_active=now, deleted=True
    )
    busy = await new_user(sessions, user_id_with_jitter(DUE_JITTER), last_active=now)
    await link(sessions, invalid, status="invalid")
    await link(sessions, deleted)
    await link(sessions, busy)
    running = await add_job(
        sessions, busy, status="running", created_at=now, started_at=now, kind="refresh"
    )

    assert await sync_jobs.enqueue_scheduled(sessions, queue, fake_clock.now()) == 0
    assert await jobs_of(sessions, invalid) == []
    assert await jobs_of(sessions, deleted) == []
    assert [row.id for row in await jobs_of(sessions, busy)] == [running]


async def test_enqueue_failure_fails_the_row_and_moves_on(  # SYNC-09
    sessions: async_sessionmaker[AsyncSession],
    queue: ArqRedis,
    fake_clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_clock.t = RUN.timestamp()
    now = RUN.astimezone(UTC)
    users = [await new_user(sessions, user_id_with_jitter(DUE_JITTER), last_active=now)]
    users.append(await new_user(sessions, user_id_with_jitter(DUE_JITTER), last_active=now))
    for user_id in users:
        await link(sessions, user_id)
    broken_enqueue(monkeypatch, queue)

    assert await sync_jobs.enqueue_scheduled(sessions, queue, fake_clock.now()) == 0
    for user_id in users:
        [row] = await jobs_of(sessions, user_id)
        assert (row.status, row.error_code) == ("failed", "INTERNAL_ERROR")


async def test_token_only_scheduler_queues_nothing(  # SYNC-10
    sessions: async_sessionmaker[AsyncSession],
    queue: ArqRedis,
    fake_clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    scheduler: ModuleType,
) -> None:
    fake_clock.t = RUN.timestamp()
    user_id = await new_user(
        sessions, user_id_with_jitter(DUE_JITTER), last_active=RUN.astimezone(UTC)
    )
    await link(sessions, user_id)
    monkeypatch.setattr(scheduler.settings, "ERP_CREDENTIAL_MODE", "token_only")

    await scheduler.enqueue_scheduled_syncs({"sessions": sessions, "redis": queue})

    assert await jobs_of(sessions, user_id) == []


async def test_stored_scheduler_cron_queues_due_users(  # SYNC-09
    sessions: async_sessionmaker[AsyncSession],
    queue: ArqRedis,
    fake_clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    scheduler: ModuleType,
) -> None:
    fake_clock.t = RUN.timestamp()
    user_id = await new_user(
        sessions, user_id_with_jitter(DUE_JITTER), last_active=RUN.astimezone(UTC)
    )
    await link(sessions, user_id)
    monkeypatch.setattr(scheduler.settings, "ERP_CREDENTIAL_MODE", "stored")

    await scheduler.enqueue_scheduled_syncs({"sessions": sessions, "redis": queue})

    assert [row.trigger for row in await jobs_of(sessions, user_id)] == ["scheduled"]


async def test_maintenance_crons_enqueue_once_per_run(  # OPS-03, ARCH §8.4
    queue: ArqRedis, fake_clock: FakeClock, scheduler: ModuleType
) -> None:
    ctx = {"redis": queue}
    await scheduler.enqueue_expire_stuck_jobs(ctx)
    await scheduler.enqueue_expire_stuck_jobs(ctx)  # same minute: no second job
    await scheduler.enqueue_retention_cleanup(ctx)

    jobs = await queue.queued_jobs(queue_name=DEFAULT_QUEUE)
    assert sorted(job.function for job in jobs) == ["expire_stuck_jobs", "retention_cleanup"]


def test_scheduler_settings(scheduler: ModuleType) -> None:  # ARCH §8.4
    settings = scheduler.WorkerSettings
    assert settings.functions == []
    assert settings.timezone is IST
    assert settings.queue_name == "arq:cron"
    names = {job.name for job in settings.cron_jobs}
    assert names == {
        "cron:enqueue_scheduled_syncs",
        "cron:enqueue_expire_stuck_jobs",
        "cron:enqueue_retention_cleanup",
        "cron:enqueue_briefings",
        "cron:enqueue_admin_alerts",
    }
    briefing = next(j for j in settings.cron_jobs if j.name == "cron:enqueue_briefings")
    assert (briefing.hour, briefing.minute) == (7, 30)  # BOT-16: 07:30 IST


async def test_briefings_are_queued_once_a_day(  # BOT-16
    queue: ArqRedis, fake_clock: FakeClock, scheduler: ModuleType
) -> None:
    await scheduler.enqueue_briefings({"redis": queue})
    await scheduler.enqueue_briefings({"redis": queue})
    jobs = await queue.queued_jobs(queue_name=DEFAULT_QUEUE)
    assert [job.function for job in jobs] == ["send_briefings"]


# ---- Stuck jobs (ARCH §8.4; A-50) -----------------------------------------------------


async def test_expire_stuck_fails_old_running_and_queued_jobs(  # ARCH §8.4, REL-04
    sessions: async_sessionmaker[AsyncSession], fake_clock: FakeClock
) -> None:
    user_id = await new_user(sessions)
    old_running = await add_job(
        sessions, user_id, status="running", created_at=at(minutes=-6), started_at=at(minutes=-6)
    )
    new_running = await add_job(
        sessions, user_id, status="running", created_at=at(minutes=-4), started_at=at(minutes=-4)
    )
    old_queued = await add_job(sessions, user_id, status="queued", created_at=at(minutes=-31))
    new_queued = await add_job(sessions, user_id, status="queued", created_at=at(minutes=-20))

    assert await sync_jobs.expire_stuck(sessions) >= 2

    rows = {row.id: row for row in await jobs_of(sessions, user_id)}
    for job_id in (old_running, old_queued):
        assert (rows[job_id].status, rows[job_id].error_code) == ("failed", "JOB_TIMEOUT")
        assert rows[job_id].finished_at == at()
    assert rows[new_running].status == "running"
    assert rows[new_queued].status == "queued"


async def test_late_rerun_of_an_expired_job_does_nothing(  # REL-04; A-50
    sessions: async_sessionmaker[AsyncSession], fake_clock: FakeClock
) -> None:
    user_id = await new_user(sessions)
    job_id = await add_job(sessions, user_id, status="queued", created_at=at(minutes=-31))
    await sync_jobs.expire_stuck(sessions)

    assert await sync_jobs.start(sessions, job_id) is None
    [row] = await jobs_of(sessions, user_id)
    assert (row.status, row.error_code) == ("failed", "JOB_TIMEOUT")


# ---- [token_only] auto-sync (SYNC-10) --------------------------------------------------


@pytest.fixture
async def stale_user(
    sessions: async_sessionmaker[AsyncSession], redis: Redis, fake_clock: FakeClock
) -> uuid.UUID:
    """Linked, token cached, last synced 3 hours ago."""
    user_id = await new_user(sessions)
    await link(sessions, user_id, last_ok_at=at(hours=-3))
    await redis.set(token_key(user_id), "{}")
    return user_id


async def auto_sync(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    user_id: uuid.UUID,
    *,
    mode: CredentialMode = "token_only",
    trigger: str = "web_open",
) -> uuid.UUID | None:
    async with sessions() as db:
        return await sync_jobs.request_auto_sync(db, redis, queue, mode, user_id, trigger)


@pytest.mark.parametrize("trigger", ["web_open", "bot_open"])
async def test_stale_data_with_a_token_queues_a_sync(  # SYNC-10
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    stale_user: uuid.UUID,
    trigger: str,
) -> None:
    job_id = await auto_sync(sessions, redis, queue, stale_user, trigger=trigger)

    [row] = await jobs_of(sessions, stale_user)
    assert (row.id, row.kind, row.trigger, row.status) == (job_id, "sync", trigger, "queued")
    info = await queued(queue, row.id)
    assert (info.function, info.args) == ("sync_user", (str(row.id), str(stale_user)))


async def test_never_synced_link_queues_a_sync(  # SYNC-10
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    fake_clock: FakeClock,
) -> None:
    user_id = await new_user(sessions)
    await link(sessions, user_id)
    await redis.set(token_key(user_id), "{}")

    assert await auto_sync(sessions, redis, queue, user_id) is not None


async def test_fresh_data_queues_nothing(  # SYNC-10
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    fake_clock: FakeClock,
) -> None:
    user_id = await new_user(sessions)
    await link(sessions, user_id, last_ok_at=at(minutes=-119))
    await redis.set(token_key(user_id), "{}")

    assert await auto_sync(sessions, redis, queue, user_id) is None
    assert await jobs_of(sessions, user_id) == []


async def test_no_auto_sync_in_stored_mode_without_token_or_active_link(  # SYNC-10, ERP-08
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    stale_user: uuid.UUID,
) -> None:
    assert await auto_sync(sessions, redis, queue, stale_user, mode="stored") is None

    await redis.delete(token_key(stale_user))
    assert await auto_sync(sessions, redis, queue, stale_user) is None

    unlinked = await new_user(sessions)
    assert await auto_sync(sessions, redis, queue, unlinked) is None

    invalid = await new_user(sessions)
    await link(sessions, invalid, status="invalid", last_ok_at=at(hours=-3))
    await redis.set(token_key(invalid), "{}")
    assert await auto_sync(sessions, redis, queue, invalid) is None

    for user_id in (stale_user, unlinked, invalid):
        assert await jobs_of(sessions, user_id) == []


async def test_job_in_progress_is_returned(  # SYNC-10, SYNC-01
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    stale_user: uuid.UUID,
) -> None:
    running = await add_job(
        sessions, stale_user, status="running", created_at=at(), started_at=at(), kind="refresh"
    )

    assert await auto_sync(sessions, redis, queue, stale_user) == running
    assert len(await jobs_of(sessions, stale_user)) == 1


async def test_waits_ten_minutes_after_any_sync(  # SYNC-10; A-50
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    stale_user: uuid.UUID,
    fake_clock: FakeClock,
) -> None:
    failed = await add_job(
        sessions, stale_user, status="failed", created_at=at(minutes=-5), trigger="web_open"
    )
    assert await auto_sync(sessions, redis, queue, stale_user) is None

    fake_clock.advance(6 * 60)
    job_id = await auto_sync(sessions, redis, queue, stale_user)
    assert job_id not in (None, failed)


async def test_auto_sync_does_not_start_the_cooldown(  # SYNC-02, SYNC-10
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    stale_user: uuid.UUID,
) -> None:
    job_id = await auto_sync(sessions, redis, queue, stale_user, trigger="bot_open")
    assert job_id is not None
    await sync_jobs.finish(sessions, job_id, None)

    async with sessions() as db:
        manual = await sync_jobs.request_sync(db, redis, queue, "token_only", stale_user, "manual")
    assert manual != job_id


async def test_manual_sync_still_has_its_cooldown(  # SYNC-02
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    stale_user: uuid.UUID,
) -> None:
    async with sessions() as db:
        job_id = await sync_jobs.request_sync(db, redis, queue, "token_only", stale_user, "bot")
    await sync_jobs.finish(sessions, job_id, None)

    async with sessions() as db:
        with pytest.raises(AppError) as error:
            await sync_jobs.request_sync(db, redis, queue, "token_only", stale_user, "manual")
    assert error.value.code == "SYNC_COOLDOWN"


async def test_auto_sync_enqueue_failure_returns_none(  # SYNC-10
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    queue: ArqRedis,
    stale_user: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken_enqueue(monkeypatch, queue)

    assert await auto_sync(sessions, redis, queue, stale_user) is None
    [row] = await jobs_of(sessions, stale_user)
    assert (row.status, row.error_code) == ("failed", "INTERNAL_ERROR")

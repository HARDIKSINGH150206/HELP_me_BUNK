"""Daily retention cleanup (SRS OPS-03, 6.4, ACC-02; A-50), against Postgres and Redis db 15."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.erp_token import token_key
from app.db.models import (
    AttendanceSnapshot,
    AuditEvent,
    ErpLink,
    Subject,
    SyncJob,
    User,
    UserActivityDay,
)
from app.jobs.maintenance import expire_stuck_jobs, retention_cleanup
from tests.integration.conftest import FakeClock

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 5, 4, 0, tzinfo=UTC)  # the fake clock's start
TODAY = date(2026, 10, 5)  # IST


async def new_user(
    sessions: async_sessionmaker[AsyncSession], *, deleted: bool = False
) -> uuid.UUID:
    user_id = uuid.uuid4()
    async with sessions.begin() as db:
        await db.execute(
            insert(User).values(
                id=user_id,
                username=f"student-{user_id.hex[:8]}",
                email=f"{user_id.hex}@example.test",
                password_hash="not-a-real-hash",
                deleted_at=NOW - timedelta(hours=1) if deleted else None,
            )
        )
    return user_id


async def fill(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> dict[str, Any]:
    """Rows on both sides of each cutoff; returns the ids to look for."""
    ids: dict[str, Any] = {name: uuid.uuid4() for name in ("old_job", "new_job", "old_busy")}
    ids.update(old_audit=uuid.uuid4(), new_audit=uuid.uuid4())
    async with sessions.begin() as db:
        for key, status, age in (
            ("old_job", "succeeded", timedelta(days=31)),
            ("new_job", "failed", timedelta(days=29)),
            ("old_busy", "queued", timedelta(days=31)),
        ):
            db.add(
                SyncJob(
                    id=ids[key],
                    user_id=user_id,
                    kind="sync",
                    trigger="manual",
                    status=status,
                    created_at=NOW - age,
                )
            )
        for day in (TODAY - timedelta(days=366), TODAY - timedelta(days=365)):
            db.add(AttendanceSnapshot(user_id=user_id, day=day, totals=[]))
            db.add(UserActivityDay(user_id=user_id, day=day, via_web=True))
        db.add(
            AuditEvent(
                id=ids["old_audit"],
                user_id=user_id,
                action="login_success",
                at=NOW - timedelta(days=366),
            )
        )
        db.add(
            AuditEvent(
                id=ids["new_audit"],
                user_id=user_id,
                action="login_success",
                at=NOW - timedelta(days=364),
            )
        )
    return ids


async def count(db: AsyncSession, model: Any, *where: Any) -> int:
    return int(await db.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def test_retention_deletes_only_rows_past_their_cutoff(  # OPS-03, SRS 6.4
    sessions: async_sessionmaker[AsyncSession], redis: Redis, fake_clock: FakeClock
) -> None:
    user_id = await new_user(sessions)
    ids = await fill(sessions, user_id)

    await retention_cleanup({"sessions": sessions, "app_redis": redis})

    async with sessions() as db:
        jobs = set(await db.scalars(select(SyncJob.id).where(SyncJob.user_id == user_id)))
        assert jobs == {ids["new_job"], ids["old_busy"]}  # a queued job is the sweep's to fail
        snapshot_days = set(
            await db.scalars(
                select(AttendanceSnapshot.day).where(AttendanceSnapshot.user_id == user_id)
            )
        )
        assert snapshot_days == {TODAY - timedelta(days=365)}
        activity_days = set(
            await db.scalars(select(UserActivityDay.day).where(UserActivityDay.user_id == user_id))
        )
        assert activity_days == {TODAY - timedelta(days=365)}
        audits = set(await db.scalars(select(AuditEvent.id).where(AuditEvent.user_id == user_id)))
        assert audits == {ids["new_audit"]}
        assert await db.get(User, user_id) is not None


async def test_retention_finishes_pending_account_deletions(  # OPS-03, ACC-02
    sessions: async_sessionmaker[AsyncSession], redis: Redis, fake_clock: FakeClock
) -> None:
    gone = await new_user(sessions, deleted=True)
    kept = await new_user(sessions)
    ids = await fill(sessions, gone)
    async with sessions.begin() as db:
        db.add(
            ErpLink(
                user_id=gone,
                erp_username="test0001",
                erp_user_id=f"fake-{gone.hex}",
                erp_student_id="fake-student",
                status="active",
            )
        )
        db.add(Subject(user_id=gone, course_code="CS101", name="Fake subject", semester_no=1))
    await redis.set(token_key(gone), "{}")
    await redis.set(token_key(kept), "{}")

    await retention_cleanup({"sessions": sessions, "app_redis": redis})

    async with sessions() as db:
        assert await db.get(User, gone) is None
        assert await db.get(User, kept) is not None
        for model in (ErpLink, Subject, SyncJob, AttendanceSnapshot, UserActivityDay):
            assert await count(db, model, model.user_id == gone) == 0
        # The audit trail outlives the account, without the user id, until it ages out.
        new_audit = await db.get(AuditEvent, ids["new_audit"])
        assert new_audit is not None and new_audit.user_id is None
    assert not await redis.exists(token_key(gone))
    assert await redis.exists(token_key(kept))


async def test_expire_stuck_jobs_job_fails_a_stuck_run(  # ARCH §8.4
    sessions: async_sessionmaker[AsyncSession], fake_clock: FakeClock
) -> None:
    user_id = await new_user(sessions)
    job_id = uuid.uuid4()
    async with sessions.begin() as db:
        db.add(
            SyncJob(
                id=job_id,
                user_id=user_id,
                kind="sync",
                trigger="scheduled",
                status="running",
                created_at=NOW - timedelta(minutes=10),
                started_at=NOW - timedelta(minutes=10),
            )
        )

    await expire_stuck_jobs({"sessions": sessions})

    async with sessions() as db:
        row = await db.get(SyncJob, job_id)
    assert row is not None and (row.status, row.error_code) == ("failed", "JOB_TIMEOUT")


def test_worker_bot_runs_the_maintenance_jobs(monkeypatch: pytest.MonkeyPatch) -> None:  # ARCH §8.4
    monkeypatch.setenv("SMTP_URL", "smtp://mailpit:1025")
    monkeypatch.setenv("MAIL_FROM", "bunk@example.test")
    # Imported here: the module reads WorkerBotSettings at import, after fake_env.
    from app import worker_bot

    names = {getattr(f, "__name__", "") for f in worker_bot.WorkerSettings.functions}
    assert {"expire_stuck_jobs", "retention_cleanup"} <= names

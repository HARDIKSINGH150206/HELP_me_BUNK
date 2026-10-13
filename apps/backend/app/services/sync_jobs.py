"""`sync_jobs`: created by the api (P4-07), moved along by worker-erp (P4-05).

SRS SYNC-01…SYNC-03, SYNC-06, ERP-08; ARCHITECTURE §8.1, §8.2; A-49.

The api creates a row `queued`, with the same id as its Arq job, after
checking dedup, link state, the [token_only] token and the cooldown; the
scheduler does the same for [stored] scheduled syncs (P4-08), and so do the
dashboard and the bot for [token_only] data older than 2 hours (SYNC-10).
Requests for one user are serialized by a lock on their `users` row, so two
quick requests can't both pass the dedup check. The worker moves a row to
`running`, back to `queued` while it waits to retry (so the 5-minute stuck
`running` sweep leaves it alone), and finally to `succeeded` or `failed`.
`expire_stuck` fails rows the worker lost track of (A-50).
"""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from arq.connections import ArqRedis
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from uuid_utils.compat import uuid7

from app.core import clock
from app.core.config import CredentialMode
from app.core.erp_token import has_token
from app.core.errors import AppError
from app.core.queue import ERP_QUEUE
from app.db.models import ErpLink, SyncJob, User
from app.services import schedule

log = structlog.get_logger()

# Not an ERP outcome: a bug in our code. The cause goes to logs and Sentry (A-47).
INTERNAL_ERROR = "INTERNAL_ERROR"
JOB_TIMEOUT = "JOB_TIMEOUT"

IN_PROGRESS = ("queued", "running")
ERP_KINDS = ("link", "refresh", "sync")
LINK_KINDS = ("link", "refresh")
COOLDOWN_S = 10 * 60  # SYNC-02
COOLDOWN_TRIGGERS = ("manual", "bot")  # syncs a student asked for (SYNC-02, BOT-10)
AUTO_TRIGGERS = ("web_open", "bot_open")  # [token_only] syncs started for the student (SYNC-10)
AUTO_SYNC_AFTER = timedelta(hours=2)  # SYNC-10
# Past the worst SYNC-06 retry chain (about 22 minutes); see `expire_stuck` (A-50).
STUCK_RUNNING = timedelta(minutes=5)
STUCK_QUEUED = timedelta(minutes=30)
FINISHED = ("succeeded", "failed")


@dataclass(frozen=True)
class JobRow:
    kind: str
    attempt: int


def _now() -> datetime:
    return datetime.fromtimestamp(clock.now(), UTC)


async def start(sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID) -> JobRow | None:
    """Mark the job `running`. None if its row is gone (the user was deleted) or
    already finished (`expire_stuck` failed it before Arq ran it again)."""
    async with sessions.begin() as db:
        row = await db.get(SyncJob, job_id, with_for_update=True)
        if row is None or row.status in FINISHED:
            return None
        row.status = "running"
        row.started_at = _now()
        row.error_code = None
        return JobRow(kind=row.kind, attempt=row.attempt)


async def requeue(sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID) -> None:
    """Back to `queued` with one more retry spent (SYNC-06)."""
    async with sessions.begin() as db:
        await db.execute(
            update(SyncJob)
            .where(SyncJob.id == job_id)
            .values(status="queued", attempt=SyncJob.attempt + 1)
        )


async def finish(
    sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID, error_code: str | None
) -> None:
    async with sessions.begin() as db:
        await db.execute(
            update(SyncJob)
            .where(SyncJob.id == job_id)
            .values(
                status="failed" if error_code else "succeeded",
                error_code=error_code,
                finished_at=_now(),
            )
        )


async def expire_stuck(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Fail jobs the worker lost track of, with `JOB_TIMEOUT` (ARCHITECTURE §8.4; A-50).

    `running` for over 5 minutes is past the 110 s job timeout, so the worker
    died. `queued` for over 30 minutes is past every retry wait, so its Arq job
    is gone (Redis lost it); without this, dedup would return that id forever.
    """
    now = _now()
    async with sessions.begin() as db:
        result = await db.execute(
            update(SyncJob)
            .where(
                ((SyncJob.status == "running") & (SyncJob.started_at < now - STUCK_RUNNING))
                | ((SyncJob.status == "queued") & (SyncJob.created_at < now - STUCK_QUEUED))
            )
            .values(status="failed", error_code=JOB_TIMEOUT, finished_at=now)
            .returning(SyncJob.id)
        )
        return len(result.all())


# ---- api side ------------------------------------------------------------------------


@dataclass(frozen=True)
class JobStatus:
    """What `GET /sync/{job_id}` shows (SYNC-03)."""

    job_id: uuid.UUID
    kind: str
    status: str
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def not_linked() -> AppError:
    return AppError("ERP_NOT_LINKED", 409, "Link your ERP account first.")


def session_expired() -> AppError:
    return AppError("ERP_SESSION_EXPIRED", 409, "Enter your ERP password to refresh.")


def cooldown(retry_after_s: int) -> AppError:
    """429 whose message names the same wait as `Retry-After` (UI-UX §8)."""
    minutes = math.ceil(retry_after_s / 60)
    unit = "minute" if minutes == 1 else "minutes"
    return AppError(
        "SYNC_COOLDOWN",
        429,
        f"You can sync again in {minutes} {unit}.",
        headers={"Retry-After": str(retry_after_s)},
    )


async def lock_user(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Serialize one user's ERP requests until the caller commits or rolls back."""
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())


async def in_progress(
    db: AsyncSession, user_id: uuid.UUID, kinds: Sequence[str]
) -> uuid.UUID | None:
    """The newest queued or running job of these kinds."""
    job_id: uuid.UUID | None = await db.scalar(
        select(SyncJob.id)
        .where(
            SyncJob.user_id == user_id,
            SyncJob.kind.in_(kinds),
            SyncJob.status.in_(IN_PROGRESS),
        )
        .order_by(SyncJob.created_at.desc())
        .limit(1)
    )
    return job_id


def add_job(db: AsyncSession, user_id: uuid.UUID, kind: str, trigger: str) -> uuid.UUID:
    """A `queued` row; `created_at` from `clock.now()` so the cooldown can be tested (A-38)."""
    job_id = uuid7()
    db.add(
        SyncJob(
            id=job_id,
            user_id=user_id,
            kind=kind,
            trigger=trigger,
            status="queued",
            created_at=_now(),
        )
    )
    return job_id


async def try_enqueue(
    db: AsyncSession, queue: ArqRedis, job_id: uuid.UUID, function: str, *args: Any
) -> bool:
    """Enqueue on `erp` after the row is committed, so the worker always finds it.

    If Redis refuses, the row is failed at once (no row stays `queued` with no
    job) and this returns False. Job args are never logged (rule 6).
    """
    failed = False
    try:
        await queue.enqueue_job(
            function, str(job_id), *args, _job_id=str(job_id), _queue_name=ERP_QUEUE
        )
    except (RedisError, OSError):
        failed = True
    if failed:
        await db.execute(
            update(SyncJob)
            .where(SyncJob.id == job_id)
            .values(status="failed", error_code=INTERNAL_ERROR, finished_at=_now())
        )
        await db.commit()
        log.error("erp_job_enqueue_failed")
        return False
    log.info("erp_job_queued", function=function)
    return True


async def enqueue(
    db: AsyncSession, queue: ArqRedis, job_id: uuid.UUID, function: str, *args: Any
) -> None:
    """`try_enqueue` for a request: a refusal ends it 503."""
    if not await try_enqueue(db, queue, job_id, function, *args):
        raise AppError("SERVICE_UNAVAILABLE", 503, "Something went wrong. Please try again.")


async def request_sync(
    db: AsyncSession,
    redis: Redis,
    queue: ArqRedis,
    mode: CredentialMode,
    user_id: uuid.UUID,
    trigger: str,
) -> uuid.UUID:
    """`POST /sync` (and the bot's `/sync`, P6-03): the job id to poll (SYNC-01/02, ERP-08)."""
    await lock_user(db, user_id)
    link = await db.get(ErpLink, user_id)
    if link is None:
        raise not_linked()
    pending = await in_progress(db, user_id, ERP_KINDS)
    if pending is not None:
        await db.rollback()  # release the lock
        return pending
    if link.status == "invalid":
        # The ERP refused the stored password; only a refresh can fix it (A-49).
        raise session_expired()
    if mode == "token_only" and not await has_token(redis, user_id):
        raise session_expired()
    last: datetime | None = await db.scalar(
        select(func.max(SyncJob.created_at)).where(
            SyncJob.user_id == user_id,
            SyncJob.kind == "sync",
            SyncJob.trigger.in_(COOLDOWN_TRIGGERS),
        )
    )
    if last is not None:
        wait = last.timestamp() + COOLDOWN_S - clock.now()
        if wait > 0:
            raise cooldown(math.ceil(wait))

    job_id = add_job(db, user_id, "sync", trigger)
    await db.commit()
    await enqueue(db, queue, job_id, "sync_user", str(user_id))
    return job_id


async def request_auto_sync(
    db: AsyncSession,
    redis: Redis,
    queue: ArqRedis,
    mode: CredentialMode,
    user_id: uuid.UUID,
    trigger: str,
) -> uuid.UUID | None:
    """[token_only] Sync when the student opens the dashboard (`web_open`, P5-01) or
    uses the bot (`bot_open`, P6-03) and the data is over 2 hours old (SYNC-10; A-50).

    Returns the job to show as "Syncing…" (a new one, or one already queued or
    running), or None. Never raises an `AppError`: the caller is a read that
    must not fail. [stored] has scheduled syncs instead. Doesn't start the
    SYNC-02 cooldown, but waits 10 minutes after any sync, whatever its outcome,
    so an ERP that keeps failing doesn't get a job on every page load. Ends the
    session's transaction (commit or rollback), so call it before other writes.
    """
    if mode != "token_only":
        return None
    await lock_user(db, user_id)
    job_id = await _auto_sync(db, redis, queue, user_id, trigger)
    if db.in_transaction():
        await db.rollback()  # release the lock when nothing was queued
    return job_id


async def _auto_sync(
    db: AsyncSession, redis: Redis, queue: ArqRedis, user_id: uuid.UUID, trigger: str
) -> uuid.UUID | None:
    link = await db.get(ErpLink, user_id)
    if link is None or link.status != "active":
        return None
    pending = await in_progress(db, user_id, ERP_KINDS)
    if pending is not None:
        return pending
    now = _now()
    if link.last_ok_at is not None and link.last_ok_at > now - AUTO_SYNC_AFTER:
        return None
    if not await has_token(redis, user_id):
        return None
    last: datetime | None = await db.scalar(
        select(func.max(SyncJob.created_at)).where(
            SyncJob.user_id == user_id, SyncJob.kind == "sync"
        )
    )
    if last is not None and last > now - timedelta(seconds=COOLDOWN_S):
        return None

    job_id = add_job(db, user_id, "sync", trigger)
    await db.commit()
    if not await try_enqueue(db, queue, job_id, "sync_user", str(user_id)):
        return None
    return job_id


# ---- scheduler side ------------------------------------------------------------------


async def enqueue_scheduled(
    sessions: async_sessionmaker[AsyncSession], queue: ArqRedis, now: float
) -> int:
    """[stored] Queue a `scheduled` sync for each user due in the window ending
    at `now` (SYNC-09). Users with an `invalid` link, deleted users and users
    with an ERP job in progress are skipped. Returns how many were queued."""
    start, end = schedule.window(now)
    async with sessions() as db:
        last_active = func.coalesce(User.last_active_at, User.created_at)
        rows = (
            await db.execute(
                select(User.id, last_active)
                .join(ErpLink, ErpLink.user_id == User.id)
                .where(
                    ErpLink.status == "active",
                    User.deleted_at.is_(None),
                    last_active > end - schedule.DORMANT_AFTER,
                )
            )
        ).all()
    due = [user_id for user_id, active in rows if schedule.due(user_id, active, start, end)]

    queued = 0
    for user_id in due:
        async with sessions() as db:
            await lock_user(db, user_id)
            link = await db.get(ErpLink, user_id)
            if link is None or link.status != "active":
                continue
            if await in_progress(db, user_id, ERP_KINDS) is not None:
                continue
            job_id = add_job(db, user_id, "sync", "scheduled")
            await db.commit()
            if await try_enqueue(db, queue, job_id, "sync_user", str(user_id)):
                queued += 1
    return queued


async def get_job(db: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID) -> JobStatus | None:
    """The job if it is this user's; None otherwise, so others' jobs are a 404 (SYNC-03)."""
    row = await db.scalar(select(SyncJob).where(SyncJob.id == job_id, SyncJob.user_id == user_id))
    if row is None:
        return None
    return JobStatus(
        job_id=row.id,
        kind=row.kind,
        status=row.status,
        error_code=row.error_code,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )

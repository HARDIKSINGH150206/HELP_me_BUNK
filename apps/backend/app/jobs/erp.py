"""ERP jobs, run by worker-erp on the `erp` queue (ARCHITECTURE §8.1, §8.2).

SRS ERP-03/04/05, SYNC-06 and REL-04.

Each job:
1. takes the per-user lock `lock:sync:{user_id}` (120 s, value = job id). A
   lock holding our own job id is Arq re-running a crashed attempt, so the job
   takes it over (REL-04). If another job holds it, this job is re-queued after
   the lock's remaining TTL without spending a retry, until its last Arq try,
   when it fails with JOB_TIMEOUT (A-47).
2. marks its `sync_jobs` row `running`, checks the circuit, runs, and records
   the outcome in the breaker (not for CIRCUIT_OPEN, which isn't an ERP answer).
3. retries ERP_UNAVAILABLE and ERP_RATE_LIMITED with jitter (SYNC-06): sync
   jobs at 30 s, 2 min and 10 min, link jobs once at 30 s. Anything else ends
   the job `failed` with the error's code.
4. on ERP_AUTH_INVALID, marks the link `invalid` only for a background login
   (`sync_user` in [stored] mode). A 401 on a link or refresh the student
   started fails that job only, so they can retry (ERP-10, A-47).

Job args are the job id, the user id and, for links, the ERP username and the
sealed password. worker-erp keeps Arq from logging or storing them (rule 6).
"""

import random
import traceback
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import sentry_sdk
import structlog
from arq import Retry
from redis.asyncio import Redis

from app.bot.quiet import release_at
from app.core import clock
from app.core.queue import DEFAULT_QUEUE
from app.core.redis import reply
from app.erp.errors import (
    CircuitOpen,
    ErpAuthInvalid,
    ErpError,
    ErpRateLimited,
    ErpUnavailable,
)
from app.services import sync, sync_jobs, sync_notify

LOCK_TTL_S = 120
SYNC_BACKOFF_S = (30, 120, 600)
LINK_BACKOFF_S = (30,)
JITTER = 0.2
# Arq tries per job: 4 sync attempts (SYNC-06), up to 5 waits for another
# job's lock, and one re-run after a worker crash.
MAX_TRIES = 10
# ERP answers the sync refused to store (SYNC-05).
REJECTED_CODES = frozenset({"ERP_SCHEMA_CHANGED", "ERP_DATA_INVALID"})

# Take the lock if it is free or already ours (a crashed attempt of this job).
_ACQUIRE = """
local holder = redis.call('GET', KEYS[1])
if holder and holder ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1
"""
# Delete the lock only if we still hold it.
_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""

log = structlog.get_logger()

_rng = random.Random()  # noqa: S311 (jitter, not security)


def jittered(seconds: float, rng: random.Random = _rng) -> float:
    """`seconds` ± 20% (SYNC-06)."""
    return seconds * rng.uniform(1 - JITTER, 1 + JITTER)


def _raised_at(exc: BaseException) -> str:
    """`file:line` of the innermost frame, without the message or any locals."""
    frames = traceback.extract_tb(exc.__traceback__)
    return f"{frames[-1].filename.rsplit('/', 1)[-1]}:{frames[-1].lineno}" if frames else "?"


def lock_key(user_id: uuid.UUID) -> str:
    return f"lock:sync:{user_id}"


def retryable(error: ErpError) -> bool:
    return isinstance(error, ErpUnavailable | ErpRateLimited)


async def link_erp(
    ctx: dict[str, Any], job_id: str, user_id: str, erp_username: str, ciphertext: bytes
) -> None:
    """Log in with the sealed password and run the first sync (ERP-02, ERP-03).

    Also runs `/erp/refresh` (kind `refresh`, ERP-08). If the first sync fails
    after the login, the token this job cached is dropped, so nothing is stored
    (A-21). A failed login caches nothing, so it leaves an existing link's
    status and cached token alone and the student can retry (ERP-04, ERP-10, A-47).
    """
    uid = uuid.UUID(user_id)

    async def body(kind: str) -> None:
        result = await ctx["creds"].link(uid, erp_username, ciphertext)
        try:
            new = sync.NewLink(
                erp_username=erp_username,
                erp_user_id=result.login.user_id,
                ciphertext=result.ciphertext_to_store,
                refresh=kind == "refresh",
            )
            await sync.link(ctx["sessions"], ctx["creds"], ctx["client"], uid, new)
        except BaseException:
            await ctx["creds"].drop_token(uid)
            raise

    await _run(ctx, uuid.UUID(job_id), uid, LINK_BACKOFF_S, body, invalidate_on_401=False)


async def sync_user(ctx: dict[str, Any], job_id: str, user_id: str) -> None:
    """Sync a linked user (SYNC-04, SYNC-05).

    A 401 here can only come from a [stored] background login, so it marks the
    link `invalid` (ERP-10). Subjects that entered BELOW or EDGE are alerted
    through worker-bot (BOT-15, P6-05).
    """
    uid = uuid.UUID(user_id)

    async def body(_kind: str) -> None:
        result = await sync.sync(ctx["sessions"], ctx["creds"], ctx["client"], uid)
        await queue_alerts(ctx.get("redis"), uid, result)

    await _run(ctx, uuid.UUID(job_id), uid, SYNC_BACKOFF_S, body, invalidate_on_401=True)


async def queue_alerts(queue: Any, user_id: uuid.UUID, result: sync.SyncResult) -> None:
    """Queue the BOT-15 alerts for worker-bot (`send_alerts`), held until 07:00 IST
    during quiet hours (BOT-20). Never raises: the sync is already stored."""
    if queue is None or not result.alerts:
        return
    try:
        await queue.enqueue_job(
            "send_alerts",
            str(user_id),
            [[str(a.subject_id), a.status.value] for a in result.alerts],
            _job_id=f"alerts:{user_id}:{int(result.synced_at.timestamp())}",
            _queue_name=DEFAULT_QUEUE,
            _defer_until=release_at(clock.now_ist()),
        )
    except Exception as exc:
        log.warning("alerts_enqueue_failed", error_type=type(exc).__name__)


async def _run(
    ctx: dict[str, Any],
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    backoff: tuple[int, ...],
    body: Callable[[str], Awaitable[None]],
    *,
    invalidate_on_401: bool,
) -> None:
    structlog.contextvars.bind_contextvars(job_id=str(job_id))
    try:
        await _locked(ctx, job_id, user_id, backoff, body, invalidate_on_401)
    finally:
        structlog.contextvars.unbind_contextvars("job_id")


async def _locked(
    ctx: dict[str, Any],
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    backoff: tuple[int, ...],
    body: Callable[[str], Awaitable[None]],
    invalidate_on_401: bool,
) -> None:
    redis: Redis = ctx["app_redis"]
    sessions = ctx["sessions"]
    key = lock_key(user_id)

    if not int(await reply(redis.eval(_ACQUIRE, 1, key, str(job_id), str(LOCK_TTL_S)))):
        if ctx["job_try"] >= MAX_TRIES:
            log.warning("erp_job_lock_wait_exhausted")
            await _finish(ctx, job_id, sync_jobs.JOB_TIMEOUT)
            return
        wait_ms = int(await reply(redis.pttl(key)))
        log.info("erp_job_lock_busy")
        raise Retry(defer=max(wait_ms, 1000) / 1000)

    try:
        job = await sync_jobs.start(sessions, job_id)
        if job is None:
            log.info("erp_job_row_missing")
            return
        await _attempt(ctx, job_id, user_id, job, backoff, body, invalidate_on_401)
    finally:
        await reply(redis.eval(_RELEASE, 1, key, str(job_id)))


async def _finish(ctx: dict[str, Any], job_id: uuid.UUID, error_code: str | None) -> None:
    """Record the outcome, then queue the bot's follow-up if a chat watches the job (A-62)."""
    await sync_jobs.finish(ctx["sessions"], job_id, error_code)
    await sync_notify.job_finished(ctx["app_redis"], ctx.get("redis"), job_id)


async def _attempt(
    ctx: dict[str, Any],
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    job: sync_jobs.JobRow,
    backoff: tuple[int, ...],
    body: Callable[[str], Awaitable[None]],
    invalidate_on_401: bool,
) -> None:
    sessions = ctx["sessions"]
    breaker = ctx["circuit"]
    error: ErpError | None = None
    try:
        await breaker.check()
        try:
            await body(job.kind)
        except ErpError as exc:
            error = exc
        await breaker.record(error)
    except CircuitOpen as exc:
        error = exc
    except Exception as exc:
        # Not re-raised: Arq would log the message, which may hold data (rule 6).
        # The type and the line it was raised on are enough to find the bug.
        log.error("erp_job_crashed", error=type(exc).__name__, at=_raised_at(exc))
        sentry_sdk.capture_exception(exc)  # message and locals scrubbed (A-78)
        await _finish(ctx, job_id, sync_jobs.INTERNAL_ERROR)
        return

    if error is None:
        await _finish(ctx, job_id, None)
        log.info("erp_job_succeeded", kind=job.kind)
        return
    if retryable(error) and job.attempt < len(backoff):
        delay = jittered(backoff[job.attempt])
        await sync_jobs.requeue(sessions, job_id)
        log.info("erp_job_retry", kind=job.kind, code=error.code, attempt=job.attempt + 1)
        raise Retry(defer=delay)
    if isinstance(error, ErpAuthInvalid) and invalidate_on_401:
        await sync.mark_invalid(sessions, user_id)  # ERP-10: background login only
    await _finish(ctx, job_id, error.code)
    log.info("erp_job_failed", kind=job.kind, code=error.code)
    if error.code in REJECTED_CODES:
        # SYNC-05: the admin is alerted on this event once P8-03 wires alerts.
        log.warning("erp_data_rejected", kind=job.kind, code=error.code)

"""scheduler entrypoint: `arq app.scheduler.WorkerSettings` (ARCHITECTURE §2, §8.4).

Exactly one instance. Cron only, with times in IST: each cron picks work and
enqueues it, and never runs it (ARCHITECTURE §3; A-50).

- Every 5 minutes: [stored] scheduled syncs due in the last 5 minutes go to
  `erp` with a `sync_jobs` row (SRS SYNC-09). [token_only] nothing (SYNC-10).
- Every minute: `expire_stuck_jobs` goes to `default`.
- 03:00 daily: `retention_cleanup` goes to `default` (OPS-03).
- 07:30 daily: `send_briefings` goes to `default`; worker-bot fans it out (BOT-16).
- Every minute: `check_admin_alerts` goes to `default` (ARCHITECTURE §15; A-79).

The maintenance jobs get one Arq job id per run, so a restart can't queue a
run twice. No keys and no ERP URLs. Settings are read at import, so a missing
or placeholder value stops the scheduler at startup (SRS SEC-01).
"""

from datetime import datetime
from typing import Any, ClassVar

import structlog
from arq import cron
from arq.connections import ArqRedis, RedisSettings
from arq.cron import CronJob
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core import clock
from app.core.clock import IST
from app.core.config import SchedulerSettings
from app.core.logging import configure_logging
from app.core.monitoring import init_sentry
from app.core.queue import CRON_QUEUE, DEFAULT_QUEUE
from app.services import sync_jobs

settings = SchedulerSettings()
log = structlog.get_logger()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging()
    init_sentry(settings.SENTRY_DSN_API, settings.APP_ENV, "scheduler")
    ctx["engine"] = engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    ctx["sessions"] = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["engine"].dispose()


async def enqueue_scheduled_syncs(ctx: dict[str, Any]) -> None:
    if settings.ERP_CREDENTIAL_MODE != "stored":
        return  # SYNC-10
    queued = await sync_jobs.enqueue_scheduled(ctx["sessions"], ctx["redis"], clock.now())
    log.info("scheduled_syncs_queued", count=queued)


async def _enqueue_default(redis: ArqRedis, function: str, run: str) -> None:
    await redis.enqueue_job(function, _job_id=f"{function}:{run}", _queue_name=DEFAULT_QUEUE)


async def enqueue_expire_stuck_jobs(ctx: dict[str, Any]) -> None:
    run = datetime.fromtimestamp(clock.now(), IST).strftime("%Y%m%dT%H%M")
    await _enqueue_default(ctx["redis"], "expire_stuck_jobs", run)


async def enqueue_retention_cleanup(ctx: dict[str, Any]) -> None:
    await _enqueue_default(ctx["redis"], "retention_cleanup", clock.today_ist().isoformat())


async def enqueue_admin_alerts(ctx: dict[str, Any]) -> None:
    run = datetime.fromtimestamp(clock.now(), IST).strftime("%Y%m%dT%H%M")
    await _enqueue_default(ctx["redis"], "check_admin_alerts", run)


async def enqueue_briefings(ctx: dict[str, Any]) -> None:
    await _enqueue_default(ctx["redis"], "send_briefings", clock.today_ist().isoformat())


class WorkerSettings:
    functions: ClassVar[list[Any]] = []
    cron_jobs: ClassVar[list[CronJob]] = [
        cron(enqueue_scheduled_syncs, minute=set(range(0, 60, 5))),
        cron(enqueue_expire_stuck_jobs),  # every minute
        cron(enqueue_retention_cleanup, hour=3, minute=0),
        cron(enqueue_briefings, hour=7, minute=30),  # BOT-16
        cron(enqueue_admin_alerts),  # every minute (A-79)
    ]
    queue_name = CRON_QUEUE
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    timezone = IST
    keep_result = 0
    on_startup = startup
    on_shutdown = shutdown

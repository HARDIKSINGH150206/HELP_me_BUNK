"""worker-erp entrypoint: `arq app.worker_erp.WorkerSettings` (ARCHITECTURE §2, §9).

The only process with `ERP_SEAL_PRIVATE_KEY` and the ERP URLs (CLAUDE.md hard
rule 4). Consumes the `erp` queue with at most `ERP_MAX_CONCURRENCY` (5) jobs
at once, from one replica (SRS SYNC-07). Settings are read at import, so a
missing or placeholder value stops the worker at startup (SRS SEC-01).

Job args include the ERP username (a roll number) and the sealed password.
Arq logs every call with its args at INFO and keeps results for an hour by
default, so `startup` holds its call log at WARNING and `keep_result` is 0
(rule 6).
"""

import logging
from typing import Any, ClassVar

from arq.connections import RedisSettings
from arq.worker import func
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import WorkerErpSettings
from app.core.logging import configure_logging
from app.core.monitoring import init_sentry
from app.core.queue import ERP_QUEUE
from app.erp.circuit import CircuitBreaker
from app.erp.client import ErpClient, make_http_client, user_agent
from app.erp.credentials import make_credential_provider
from app.jobs.erp import LOCK_TTL_S, MAX_TRIES, link_erp, sync_user

settings = WorkerErpSettings()

# Under the lock TTL, so a job never outlives its per-user lock.
JOB_TIMEOUT_S = LOCK_TTL_S - 10


def quiet_arq_call_log() -> None:
    """Hide Arq's `→ job(args…)` lines. Must run after the `arq` CLI's
    `dictConfig`, which resets child loggers, so it runs in `startup`."""
    logging.getLogger("arq.worker").setLevel(logging.WARNING)


async def startup(ctx: dict[str, Any]) -> None:
    quiet_arq_call_log()
    configure_logging()
    init_sentry(settings.SENTRY_DSN_API, settings.APP_ENV, "worker-erp")
    ctx["engine"] = engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    ctx["sessions"] = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    # arq keeps ctx["redis"] for itself; app code gets a decoding client.
    ctx["app_redis"] = redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    ctx["http"] = http = make_http_client(user_agent(settings.APP_ORIGIN))
    ctx["client"] = client = ErpClient(http, settings.ERP_AUTH_URL, settings.ERP_API_URL)
    ctx["creds"] = make_credential_provider(settings, redis, client)
    ctx["circuit"] = CircuitBreaker(redis)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["http"].aclose()
    await ctx["engine"].dispose()
    await ctx["app_redis"].aclose()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        func(link_erp, max_tries=MAX_TRIES),
        func(sync_user, max_tries=MAX_TRIES),
    ]
    queue_name = ERP_QUEUE
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    max_jobs = settings.ERP_MAX_CONCURRENCY
    job_timeout = JOB_TIMEOUT_S
    keep_result = 0
    on_startup = startup
    on_shutdown = shutdown

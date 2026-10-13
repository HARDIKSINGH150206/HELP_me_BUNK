"""worker-bot entrypoint: `arq app.worker_bot.WorkerSettings` (ARCHITECTURE §2).

Consumes the `default` queue: email (P3-04) and the maintenance jobs the
scheduler enqueues, `expire_stuck_jobs` and `retention_cleanup` (P4-08); bot
replies, alerts and briefings arrive with P6-01. Settings are read at import, so a
missing or placeholder value stops the worker at startup (SRS SEC-01).
"""

from typing import Any, ClassVar

from arq.connections import RedisSettings
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import WorkerBotSettings
from app.core.logging import configure_logging
from app.core.mail import SmtpMailer, parse_smtp_url
from app.core.queue import DEFAULT_QUEUE
from app.jobs.email import send_password_reset
from app.jobs.maintenance import expire_stuck_jobs, retention_cleanup

settings = WorkerBotSettings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging()
    ctx["engine"] = engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    ctx["sessions"] = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    # arq keeps ctx["redis"] for itself; app code gets a decoding client.
    ctx["app_redis"] = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    ctx["mailer"] = SmtpMailer(parse_smtp_url(settings.SMTP_URL), settings.MAIL_FROM)
    ctx["app_origin"] = settings.APP_ORIGIN


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["engine"].dispose()
    await ctx["app_redis"].aclose()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [send_password_reset, expire_stuck_jobs, retention_cleanup]
    queue_name = DEFAULT_QUEUE
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    on_startup = startup
    on_shutdown = shutdown

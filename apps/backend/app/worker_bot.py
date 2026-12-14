"""worker-bot entrypoint: `arq app.worker_bot.WorkerSettings` (ARCHITECTURE §2).

Consumes the `default` queue: email (P3-04), the maintenance jobs the scheduler
enqueues, `expire_stuck_jobs` and `retention_cleanup` (P4-08), and Telegram
updates the api queues from the webhook, `handle_update` (P6-01), and the
follow-up for syncs the bot started, `notify_sync_done` (P6-03), and the
alerts and morning briefings, `send_alerts`, `send_briefings`, `send_briefing`
(P6-05). Settings are read at import, so a
missing or placeholder value stops the worker at startup (SRS SEC-01).
"""

from typing import Any, ClassVar

from arq.connections import RedisSettings
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.bot.client import TelegramClient, make_http_client
from app.core.config import WorkerBotSettings
from app.core.logging import configure_logging
from app.core.mail import SmtpMailer, parse_smtp_url
from app.core.monitoring import init_sentry
from app.core.queue import DEFAULT_QUEUE
from app.jobs.bot import (
    check_admin_alerts,
    handle_update,
    notify_sync_done,
    send_alerts,
    send_briefing,
    send_briefings,
)
from app.jobs.email import send_password_reset
from app.jobs.maintenance import expire_stuck_jobs, retention_cleanup

settings = WorkerBotSettings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging()
    init_sentry(settings.SENTRY_DSN_API, settings.APP_ENV, "worker-bot")
    ctx["engine"] = engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    ctx["sessions"] = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    # arq keeps ctx["redis"] for itself; app code gets a decoding client.
    ctx["app_redis"] = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    ctx["mailer"] = SmtpMailer(parse_smtp_url(settings.SMTP_URL), settings.MAIL_FROM)
    ctx["app_origin"] = settings.APP_ORIGIN
    ctx["tz"] = settings.TZ_DISPLAY
    ctx["mode"] = settings.ERP_CREDENTIAL_MODE
    ctx["admin_chat_id"] = (
        int(settings.ADMIN_TELEGRAM_CHAT_ID) if settings.ADMIN_TELEGRAM_CHAT_ID else None
    )
    ctx["telegram_http"] = http = make_http_client()
    ctx["telegram"] = TelegramClient(http, settings.TELEGRAM_BOT_TOKEN)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["engine"].dispose()
    await ctx["app_redis"].aclose()
    await ctx["telegram_http"].aclose()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        send_password_reset,
        expire_stuck_jobs,
        retention_cleanup,
        handle_update,
        notify_sync_done,
        send_alerts,
        send_briefings,
        send_briefing,
        check_admin_alerts,
    ]
    queue_name = DEFAULT_QUEUE
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    on_startup = startup
    on_shutdown = shutdown

"""Telegram update handling, run by worker-bot (SRS BOT-03, BOT-04; ARCHITECTURE §8.3).

The api has already checked the secret, kept only private chats and deduplicated
by update_id; it queues `handle_update` with the parsed update. P6-01 lays the
pipeline: the update is parsed again and non-private chats are dropped a second
time (defence in depth). `services/bot.py` decides the reply. `notify_sync_done`
sends the follow-up for a sync the bot started (BOT-10, P6-03).

Message text is never logged (CLAUDE.md hard rule 6): logs carry the update id
and kind only.
"""

import uuid
from typing import Any

import structlog
from arq import Retry
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.client import (
    TelegramBlocked,
    TelegramError,
    TelegramRateLimited,
    TelegramUnavailable,
)
from app.bot.models import Update
from app.core import clock
from app.services import admin_alerts, bot, bot_push, bot_sync, telegram_link
from app.services.bot_context import BotContext

log = structlog.get_logger()

UNAVAILABLE_RETRY_S = 5


async def handle_update(
    ctx: dict[str, Any], raw: dict[str, Any], received_at: float | None = None
) -> None:
    try:
        update = Update.model_validate(raw)
    except ValidationError:
        log.warning("bot_update_unreadable")
        return
    if not update.is_private:  # BOT-03
        log.info("bot_update_ignored", update_id=update.update_id, reason="not_private")
        return

    try:
        async with AsyncSession(ctx["engine"], expire_on_commit=False) as db:
            await bot.handle(_context(ctx, db), update)
    except TelegramRateLimited as exc:
        raise Retry(defer=exc.retry_after) from None
    except TelegramUnavailable:
        raise Retry(defer=UNAVAILABLE_RETRY_S) from None
    except TelegramBlocked:
        # The student blocked the bot: no more alerts or briefings until they're back.
        chat = update.chat
        if chat is not None:
            async with AsyncSession(ctx["engine"], expire_on_commit=False) as db:
                await telegram_link.set_active(db, chat.id, False)
        log.info("bot_chat_blocked", update_id=update.update_id)
    # PERF-02: webhook to replies sent, in ms (p95 < 3 s); no text, only the timing.
    reply_ms = None if received_at is None else round((clock.now() - received_at) * 1000)
    log.info("bot_update_handled", update_id=update.update_id, kind=update.kind, reply_ms=reply_ms)


def _context(ctx: dict[str, Any], db: AsyncSession) -> BotContext:
    return BotContext(
        db=db,
        redis=ctx["app_redis"],
        telegram=ctx["telegram"],
        web_url=ctx["app_origin"],
        tz=ctx["tz"],
        queue=ctx.get("redis"),  # arq's pool: enqueues /sync and the bot_open auto-sync
        mode=ctx.get("mode", "token_only"),
    )


async def notify_sync_done(ctx: dict[str, Any], job_id: str) -> None:
    """Queued by worker-erp when a sync the bot watches ends (BOT-10; A-62)."""
    try:
        async with AsyncSession(ctx["engine"], expire_on_commit=False) as db:
            await bot_sync.notify(_context(ctx, db), uuid.UUID(job_id))
    except TelegramRateLimited as exc:
        raise Retry(defer=exc.retry_after) from None
    except TelegramUnavailable:
        raise Retry(defer=UNAVAILABLE_RETRY_S) from None
    except TelegramBlocked:
        log.info("bot_chat_blocked")


async def _push(ctx: dict[str, Any], job: Any) -> None:
    """Run an alert or briefing job; Telegram limits and outages defer it."""
    try:
        async with AsyncSession(ctx["engine"], expire_on_commit=False) as db:
            await job(_context(ctx, db))
    except TelegramRateLimited as exc:
        raise Retry(defer=exc.retry_after) from None
    except TelegramUnavailable:
        raise Retry(defer=UNAVAILABLE_RETRY_S) from None


async def send_alerts(ctx: dict[str, Any], user_id: str, alerts: list[list[str]]) -> None:
    """Queued by worker-erp after a sync, held through quiet hours (BOT-15, BOT-20)."""
    pairs = [(uuid.UUID(sid), status) for sid, status in alerts]
    await _push(ctx, lambda c: bot_push.send_alerts(c, uuid.UUID(user_id), pairs))


async def send_briefings(ctx: dict[str, Any]) -> None:
    """Queued by the scheduler at 07:30 IST: one `send_briefing` per student (BOT-16)."""
    async with AsyncSession(ctx["engine"], expire_on_commit=False) as db:
        count = await bot_push.queue_briefings(_context(ctx, db), ctx["redis"], clock.today_ist())
    log.info("briefings_queued", count=count)


async def send_briefing(ctx: dict[str, Any], user_id: str) -> None:
    await _push(ctx, lambda c: bot_push.send_briefing(c, uuid.UUID(user_id)))


async def check_admin_alerts(ctx: dict[str, Any]) -> None:
    """Queued every minute by the scheduler (ARCHITECTURE §15; A-79). Off without
    ADMIN_TELEGRAM_CHAT_ID. Telegram failures are logged, never retried: the next
    minute checks again."""
    chat_id: int | None = ctx.get("admin_chat_id")
    if chat_id is None:
        return
    redis = ctx["app_redis"]
    async with AsyncSession(ctx["engine"], expire_on_commit=False) as db:
        alerts = await admin_alerts.due(db, redis)
    for alert in alerts:
        if not await admin_alerts.claim(redis, alert):
            continue
        try:
            await ctx["telegram"].send_message(chat_id, alert.text)
            log.warning("admin_alert_sent", kind=alert.kind)
        except TelegramError:
            log.error("admin_alert_failed", kind=alert.kind)

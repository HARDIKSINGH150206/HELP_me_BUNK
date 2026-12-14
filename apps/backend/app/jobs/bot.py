"""Telegram update handling, run by worker-bot (SRS BOT-03, BOT-04; ARCHITECTURE §8.3).

The api has already checked the secret, kept only private chats and deduplicated
by update_id; it queues `handle_update` with the parsed update. P6-01 lays the
pipeline: the update is parsed again and non-private chats are dropped a second
time (defence in depth). `services/bot.py` decides the reply: linking and
unlinked-chat replies (P6-02); commands arrive with P6-03.

Message text is never logged (CLAUDE.md hard rule 6): logs carry the update id
and kind only.
"""

from typing import Any

import structlog
from arq import Retry
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.client import TelegramBlocked, TelegramRateLimited, TelegramUnavailable
from app.bot.models import Update
from app.services import bot

log = structlog.get_logger()

UNAVAILABLE_RETRY_S = 5


async def handle_update(ctx: dict[str, Any], raw: dict[str, Any]) -> None:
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
            await bot.handle(
                bot.BotContext(
                    db=db,
                    redis=ctx["app_redis"],
                    telegram=ctx["telegram"],
                    web_url=ctx["app_origin"],
                    tz=ctx["tz"],
                ),
                update,
            )
    except TelegramRateLimited as exc:
        raise Retry(defer=exc.retry_after) from None
    except TelegramUnavailable:
        raise Retry(defer=UNAVAILABLE_RETRY_S) from None
    except TelegramBlocked:
        # The user blocked the bot; P6-05 marks the link inactive (BOT-20).
        log.info("bot_chat_blocked", update_id=update.update_id)
    log.info("bot_update_handled", update_id=update.update_id, kind=update.kind)

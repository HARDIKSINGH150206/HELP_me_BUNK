"""Telegram webhook intake (SRS BOT-03, BOT-04; ARCHITECTURE §8.3; A-16, A-38).

The api only checks and queues; worker-bot does the work (`jobs/bot.py`), so the
route answers in well under a second. Telegram retries any non-2xx, so every
update that is authentic but not for us (a group, a duplicate, a shape we don't
read) still gets 200. `POST /telegram/link` and `DELETE /telegram/link` arrive
with P6-02.
"""

import hmac
from typing import Any

import structlog
from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, ValidationError

from app.api.deps import QueueDep, RedisDep, SettingsDep
from app.bot.models import Update
from app.core.errors import AppError
from app.core.redis import reply

router = APIRouter(prefix="/telegram", tags=["telegram"])
log = structlog.get_logger()

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"  # noqa: S105 (a header name, not a secret)
DEDUP_TTL_S = 24 * 3600  # BOT-04: an update_id is handled at most once in 24 hours
HANDLE_UPDATE = "handle_update"  # arq function name in jobs/bot.py (worker-bot)


def dedup_key(update_id: int) -> str:
    return f"tg:update:{update_id}"


class WebhookOut(BaseModel):
    ok: bool = True


@router.post("/webhook", include_in_schema=False)
async def webhook(
    request: Request,
    redis: RedisDep,
    queue: QueueDep,
    settings: SettingsDep,
    secret: str | None = Header(default=None, alias=SECRET_HEADER),
) -> WebhookOut:
    expected = settings.TELEGRAM_WEBHOOK_SECRET.encode()
    if secret is None or not hmac.compare_digest(secret.encode(), expected):
        log.warning("telegram_webhook_bad_secret")
        raise AppError("FORBIDDEN", 403, "Forbidden.")

    try:
        raw: Any = await request.json()
        update = Update.model_validate(raw)
    except (ValueError, ValidationError):
        # Authentic but unreadable: a 4xx would make Telegram retry it for a day.
        log.warning("telegram_update_unreadable")
        return WebhookOut()

    if not update.is_private:  # BOT-03
        log.info("telegram_update_ignored", update_id=update.update_id, reason="not_private")
        return WebhookOut()

    key = dedup_key(update.update_id)
    if not await reply(redis.set(key, "1", nx=True, ex=DEDUP_TTL_S)):  # BOT-04
        log.info("telegram_update_ignored", update_id=update.update_id, reason="duplicate")
        return WebhookOut()

    try:
        await queue.enqueue_job(
            HANDLE_UPDATE,
            update.model_dump(mode="json", by_alias=True, exclude_none=True),
            _job_id=f"tg-update:{update.update_id}",
        )
    except Exception:
        enqueue_failed = True
    else:
        enqueue_failed = False
    if enqueue_failed:
        # Free the id so Telegram's retry of this 503 is handled, not dropped as a duplicate.
        await reply(redis.delete(key))
        log.error("telegram_update_enqueue_failed", update_id=update.update_id)
        raise AppError("SERVICE_UNAVAILABLE", 503, "Try again shortly.")

    log.info("telegram_update_queued", update_id=update.update_id, kind=update.kind)
    return WebhookOut()

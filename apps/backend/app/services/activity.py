"""Daily activity for PRD metrics (SRS OPS-04, A-24).

The first authenticated web request of each IST day upserts
`user_activity_days (user_id, day, via_web = true)` and sets
`users.last_active_at`; the first bot message from a linked chat does the same
with `via_bot` (P6-02). The Redis key `activity:{user_id}:{day}:{web|bot}` skips
the write for the rest of the day. The database is written first, so a failed
write is retried on the next request; a race only repeats an idempotent upsert.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

import structlog
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.db.models import User, UserActivityDay

log = structlog.get_logger()

KEY_TTL_S = 26 * 3600


def local_day(tz: str) -> date:
    return datetime.fromtimestamp(clock.now(), ZoneInfo(tz)).date()


Channel = Literal["web", "bot"]


async def record_web_activity(db: AsyncSession, redis: Redis, user_id: uuid.UUID, tz: str) -> None:
    await record_activity(db, redis, user_id, tz, "web")


async def record_bot_activity(db: AsyncSession, redis: Redis, user_id: uuid.UUID, tz: str) -> None:
    await record_activity(db, redis, user_id, tz, "bot")


async def record_activity(
    db: AsyncSession, redis: Redis, user_id: uuid.UUID, tz: str, via: Channel
) -> None:
    day = local_day(tz)
    key = f"activity:{user_id}:{day.isoformat()}:{via}"
    if await redis.exists(key):
        return
    flag = {"via_web": True} if via == "web" else {"via_bot": True}
    try:
        upsert = insert(UserActivityDay).values(user_id=user_id, day=day, **flag)
        await db.execute(
            upsert.on_conflict_do_update(
                index_elements=[UserActivityDay.user_id, UserActivityDay.day], set_=flag
            )
        )
        await db.execute(
            update(User)
            .where(User.id == user_id)
            .values(last_active_at=datetime.fromtimestamp(clock.now(), UTC))
        )
        await db.commit()
    except Exception as exc:
        # A metrics write must not fail the user's request; it is retried next time.
        await db.rollback()
        log.warning("activity_write_failed", via=via, error_type=type(exc).__name__)
        return
    await redis.set(key, 1, ex=KEY_TTL_S)

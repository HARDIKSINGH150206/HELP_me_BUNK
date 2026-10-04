"""Daily activity for PRD metrics (SRS OPS-04, A-24).

The first authenticated web request of each IST day upserts
`user_activity_days (user_id, day, via_web = true)` and sets
`users.last_active_at`. The Redis key `activity:{user_id}:{day}:web` skips the
write for the rest of the day. The database is written first, so a failed
write is retried on the next request; a race only repeats an idempotent upsert.
"""

import uuid
from datetime import UTC, date, datetime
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


async def record_web_activity(db: AsyncSession, redis: Redis, user_id: uuid.UUID, tz: str) -> None:
    day = local_day(tz)
    key = f"activity:{user_id}:{day.isoformat()}:web"
    if await redis.exists(key):
        return
    try:
        upsert = insert(UserActivityDay).values(user_id=user_id, day=day, via_web=True)
        await db.execute(
            upsert.on_conflict_do_update(
                index_elements=[UserActivityDay.user_id, UserActivityDay.day],
                set_={"via_web": True},
            )
        )
        await db.execute(
            update(User)
            .where(User.id == user_id)
            .values(last_active_at=datetime.fromtimestamp(clock.now(), UTC))
        )
        await db.commit()
    except Exception as exc:
        # A metrics write must not fail the user's request; it is retried next request.
        await db.rollback()
        log.warning("activity_write_failed", error_type=type(exc).__name__)
        return
    await redis.set(key, 1, ex=KEY_TTL_S)

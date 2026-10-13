"""When a [stored] user is due a scheduled sync (SRS SYNC-09; A-50). Pure functions.

Slots are 09:00, 11:00, 13:00, 15:00, 17:00 and 19:00 IST, Monday to Saturday.
Each user's syncs run a fixed 0-59 minutes after the slot. The offset is a hash
of their id, because a UUIDv7 starts with its creation time. A user last active
7 or more days ago keeps only the 19:00 slot; 30 or more days, none until they
return.

The scheduler runs every 5 minutes and takes the window that ends at the
current time floored to 5 minutes, so a late run still covers its own window
and each slot falls in exactly one window.
"""

import hashlib
import uuid
from datetime import UTC, date, datetime, time, timedelta

from app.core.clock import IST

SLOT_HOURS = (9, 11, 13, 15, 17, 19)
EVENING_ONLY = (19,)
QUIET_AFTER = timedelta(days=7)
DORMANT_AFTER = timedelta(days=30)
WINDOW = timedelta(minutes=5)
SUNDAY = 6


def jitter_minutes(user_id: uuid.UUID) -> int:
    """The user's fixed offset after each slot, 0-59."""
    return int.from_bytes(hashlib.sha256(user_id.bytes).digest()[:4], "big") % 60


def slot_hours(last_active: datetime, now: datetime) -> tuple[int, ...]:
    """The slots this user syncs at, by how long ago they were last active."""
    idle = now - last_active
    if idle >= DORMANT_AFTER:
        return ()
    if idle >= QUIET_AFTER:
        return EVENING_ONLY
    return SLOT_HOURS


def window(now: float) -> tuple[datetime, datetime]:
    """The 5-minute window `[start, end)` a run at `now` (epoch seconds) covers."""
    step = int(WINDOW.total_seconds())
    end = datetime.fromtimestamp(int(now) // step * step, UTC)
    return end - WINDOW, end


def due(user_id: uuid.UUID, last_active: datetime, start: datetime, end: datetime) -> bool:
    """True if one of the user's slot times falls in `[start, end)`."""
    hours = slot_hours(last_active, end)
    offset = timedelta(minutes=jitter_minutes(user_id))
    days: set[date] = {start.astimezone(IST).date(), end.astimezone(IST).date()}
    for day in days:
        if day.weekday() == SUNDAY:
            continue
        for hour in hours:
            at = datetime.combine(day, time(hour), IST) + offset
            if start <= at < end:
                return True
    return False

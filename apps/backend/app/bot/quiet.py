"""Quiet hours, 22:00 to 07:00 IST (SRS BOT-20; UI-UX §6.3).

Alerts and briefings wait until 07:00; direct replies and the results of syncs
the student asked for are sent at once.
"""

from datetime import datetime, time, timedelta
from typing import Final

QUIET_FROM: Final = time(22, 0)
QUIET_UNTIL: Final = time(7, 0)


def release_at(now: datetime) -> datetime | None:
    """When a message held for quiet hours may go (07:00 IST), or None if `now`
    (timezone-aware, IST) is outside quiet hours."""
    t = now.timetz().replace(tzinfo=None)
    if QUIET_UNTIL <= t < QUIET_FROM:
        return None
    day = now.date() if t < QUIET_UNTIL else now.date() + timedelta(days=1)
    return datetime.combine(day, QUIET_UNTIL, now.tzinfo)

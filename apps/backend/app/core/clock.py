"""The current time, in one place, so tests can move it (A-38).

Sessions, lockouts and rate limits compare stored timestamps with `now()`;
Redis TTLs only clean up afterwards. Days (snapshots, calendar, terms) are
dates in IST (ARCHITECTURE §6).
"""

import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def now() -> float:
    """Seconds since the epoch (UTC)."""
    return time.time()


def today_ist(at: float | None = None) -> date:
    """The IST date at `at` (seconds since the epoch), or now."""
    return datetime.fromtimestamp(now() if at is None else at, IST).date()


def now_ist() -> datetime:
    """The current time in IST, timezone-aware."""
    return datetime.fromtimestamp(now(), IST)

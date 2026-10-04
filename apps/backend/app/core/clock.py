"""The current time, in one place, so tests can move it (A-38).

Sessions, lockouts and rate limits compare stored timestamps with `now()`;
Redis TTLs only clean up afterwards.
"""

import time


def now() -> float:
    """Seconds since the epoch (UTC)."""
    return time.time()

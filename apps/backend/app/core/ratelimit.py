"""Per-IP rate limits and per-account login lockout (SRS AUTH-06, AUTH-07; A-17, A-19).

Per-IP: fixed-window counters `rl:{scope}:{key}:{window}` (ARCHITECTURE §5),
sized for many students behind one campus IP.

Lockout: failure times in the sorted set `login_fail:{key}` (a sliding
15-minute window); the 5th failure sets `login_lock:{key}` to the time the
lock ends. Both are compared with `clock.now()`; TTLs only clean up (A-38).

Keys are HMACs of the IP or username, never the raw value.
"""

import math
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis

from app.core import clock
from app.core.errors import AppError
from app.core.redis import as_str

LOCKOUT_FAILURES = 5
LOCKOUT_WINDOW_S = 15 * 60
LOCKOUT_S = 15 * 60


@dataclass(frozen=True)
class Limit:
    scope: str
    limit: int
    window_s: int


LOGIN = Limit("login", 30, 60)
REGISTER = Limit("register", 20, 3600)
RESET_REQUEST = Limit("reset", 10, 3600)  # used by P3-04


def rate_limited(retry_after_s: int) -> AppError:
    return AppError(
        "RATE_LIMITED",
        429,
        "Too many attempts. Try again later.",
        headers={"Retry-After": str(max(1, retry_after_s))},
    )


async def hit(redis: Redis, limit: Limit, key: str) -> None:
    """Count one request; raise 429 RATE_LIMITED once the window's limit is passed."""
    now = clock.now()
    window = int(now // limit.window_s)
    rkey = f"rl:{limit.scope}:{key}:{window}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(rkey)
        pipe.expire(rkey, limit.window_s)
        count, _ = await pipe.execute()
    if int(count) > limit.limit:
        raise rate_limited(math.ceil((window + 1) * limit.window_s - now))


async def lock_remaining(redis: Redis, key: str) -> int | None:
    """Seconds left on this account's login lock, or None if it isn't locked."""
    until = await redis.get(f"login_lock:{key}")
    if until is None:
        return None
    left = float(as_str(until)) - clock.now()
    return math.ceil(left) if left > 0 else None


async def record_failure(redis: Redis, key: str) -> bool:
    """Record a failed login. True if this failure locked the account."""
    now = clock.now()
    fails = f"login_fail:{key}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zadd(fails, {uuid.uuid4().hex: now})
        pipe.zremrangebyscore(fails, "-inf", now - LOCKOUT_WINDOW_S)
        pipe.zcard(fails)
        pipe.expire(fails, LOCKOUT_WINDOW_S)
        _, _, count, _ = await pipe.execute()
    if int(count) < LOCKOUT_FAILURES:
        return False
    async with redis.pipeline(transaction=True) as pipe:
        pipe.set(f"login_lock:{key}", now + LOCKOUT_S, ex=LOCKOUT_S)
        pipe.delete(fails)  # a fresh count after the lock ends
        await pipe.execute()
    return True


async def clear_failures(redis: Redis, key: str) -> None:
    await redis.delete(f"login_fail:{key}")

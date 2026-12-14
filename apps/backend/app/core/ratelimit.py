"""Per-IP rate limits and per-account login lockout (SRS AUTH-06, AUTH-07; A-17, A-19).

Per-IP: fixed-window counters `rl:{scope}:{key}:{window}` (ARCHITECTURE §5),
sized for many students behind one campus IP.

Lockout (A-39): per (username, IP) pair, failure times in the sorted set
`login_fail:{user}:{ip}` (a sliding 15-minute window); the 5th failure sets
`login_lock:{user}:{ip}` to the time the lock ends. A classmate guessing from
another IP can't lock you out. Across all IPs, `login_fail_user:{user}` caps a
username at 50 failures in a sliding hour. Times are compared with
`clock.now()`; TTLs only clean up (A-38).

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
USER_CAP_FAILURES = 50
USER_CAP_WINDOW_S = 60 * 60


@dataclass(frozen=True)
class Limit:
    scope: str
    limit: int
    window_s: int


LOGIN = Limit("login", 30, 60)
REGISTER = Limit("register", 20, 3600)
RESET_REQUEST = Limit("reset", 10, 3600)  # used by P3-04
# Per account, sliding, shared by POST /erp/link and /erp/refresh (ERP-06, A-49).
ERP_LINK = Limit("erp_link", 5, 3600)
# Messages and button taps per student (or per chat before linking) an hour (BOT-14).
BOT = Limit("bot", 30, 3600)


def rate_limited(retry_after_s: int) -> AppError:
    """429 whose message names the same wait as `Retry-After`, in whole minutes (UI-UX §8)."""
    retry_after_s = max(1, retry_after_s)
    minutes = math.ceil(retry_after_s / 60)
    unit = "minute" if minutes == 1 else "minutes"
    return AppError(
        "RATE_LIMITED",
        429,
        f"Too many attempts. Try again in {minutes} {unit}.",
        headers={"Retry-After": str(retry_after_s)},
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


async def hit_sliding(redis: Redis, limit: Limit, key: str) -> None:
    """Count one attempt in a sliding window; raise 429 RATE_LIMITED past the limit.

    Attempt times live in the sorted set `rl:{scope}:{key}`. A refused attempt
    is not counted, so the wait is until the oldest counted one leaves the window.
    """
    now = clock.now()
    rkey = f"rl:{limit.scope}:{key}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(rkey, "-inf", now - limit.window_s)
        pipe.zrange(rkey, 0, 0, withscores=True)
        pipe.zcard(rkey)
        _, oldest, count = await pipe.execute()
    if int(count) >= limit.limit:
        raise rate_limited(math.ceil(float(oldest[0][1]) + limit.window_s - now))
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zadd(rkey, {uuid.uuid4().hex: now})
        pipe.expire(rkey, limit.window_s)
        await pipe.execute()


def pair_key(user_key: str, ip_key: str) -> str:
    return f"{user_key}:{ip_key}"


async def lock_remaining(redis: Redis, key: str) -> int | None:
    """Seconds left on this (username, IP) pair's login lock, or None if it isn't locked."""
    until = await redis.get(f"login_lock:{key}")
    if until is None:
        return None
    left = float(as_str(until)) - clock.now()
    return math.ceil(left) if left > 0 else None


async def user_cap_remaining(redis: Redis, user_key: str) -> int | None:
    """Seconds until this username is under its all-IP failure cap, or None if it is."""
    now = clock.now()
    fails = f"login_fail_user:{user_key}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(fails, "-inf", now - USER_CAP_WINDOW_S)
        pipe.zrange(fails, 0, -1, withscores=True)
        _, entries = await pipe.execute()
    if len(entries) < USER_CAP_FAILURES:
        return None
    # The cap frees up when enough of the oldest failures leave the window.
    frees_at = float(entries[len(entries) - USER_CAP_FAILURES][1]) + USER_CAP_WINDOW_S
    return max(1, math.ceil(frees_at - now))


async def record_failure(redis: Redis, user_key: str, ip_key: str) -> bool:
    """Record a failed login. True if this failure locked the (username, IP) pair."""
    now = clock.now()
    key = pair_key(user_key, ip_key)
    fails = f"login_fail:{key}"
    user_fails = f"login_fail_user:{user_key}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zadd(user_fails, {uuid.uuid4().hex: now})
        pipe.expire(user_fails, USER_CAP_WINDOW_S)
        pipe.zadd(fails, {uuid.uuid4().hex: now})
        pipe.zremrangebyscore(fails, "-inf", now - LOCKOUT_WINDOW_S)
        pipe.zcard(fails)
        pipe.expire(fails, LOCKOUT_WINDOW_S)
        *_, count, _ = await pipe.execute()
    if int(count) < LOCKOUT_FAILURES:
        return False
    async with redis.pipeline(transaction=True) as pipe:
        pipe.set(f"login_lock:{key}", now + LOCKOUT_S, ex=LOCKOUT_S)
        pipe.delete(fails)  # a fresh count after the lock ends
        await pipe.execute()
    return True


async def clear_failures(redis: Redis, user_key: str, ip_key: str) -> None:
    """Forget this pair's failures. The all-IP count is kept: it only ages out."""
    await redis.delete(f"login_fail:{pair_key(user_key, ip_key)}")

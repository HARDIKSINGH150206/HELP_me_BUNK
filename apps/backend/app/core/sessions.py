"""Redis-backed sessions (SRS AUTH-04, AUTH-08, AUTH-09; ARCHITECTURE §5, §7, §11).

`session:{sid}` holds `{user_id, created_at, last_seen}`. A session ends after
7 days idle or 30 days from creation, whichever comes first. Both limits are
checked against `clock.now()`; the Redis TTL only cleans up (A-38).
`user_sessions:{user_id}` lists a user's sids so all can be deleted at once
(password reset, account deletion).

The cookie carries `sid.signature` (HMAC-SHA256 with SESSION_SECRET).
"""

import secrets
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis

from app.core import clock
from app.core.redis import as_str, reply
from app.core.security import sign, unsign

COOKIE_NAME = "hmb_session"
IDLE_S = 7 * 24 * 3600
ABSOLUTE_S = 30 * 24 * 3600


@dataclass(frozen=True)
class Session:
    sid: str
    user_id: uuid.UUID


def _key(sid: str) -> str:
    return f"session:{sid}"


def _user_key(user_id: uuid.UUID) -> str:
    return f"user_sessions:{user_id}"


def cookie_value(sid: str, secret: str) -> str:
    return sign(sid, secret)


def sid_from_cookie(value: str | None, secret: str) -> str | None:
    return unsign(value, secret) if value else None


async def create_session(redis: Redis, user_id: uuid.UUID) -> str:
    sid = secrets.token_urlsafe(32)  # 256 bits
    now = int(clock.now())
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(_key(sid), mapping={"user_id": str(user_id), "created_at": now, "last_seen": now})
        pipe.expire(_key(sid), IDLE_S)
        pipe.sadd(_user_key(user_id), sid)
        pipe.expire(_user_key(user_id), ABSOLUTE_S)
        await pipe.execute()
    return sid


async def load_session(redis: Redis, sid: str) -> Session | None:
    """The live session for `sid`, refreshing its idle timer; None if missing or expired."""
    data = {as_str(k): as_str(v) for k, v in (await reply(redis.hgetall(_key(sid)))).items()}
    if not data:
        return None
    try:
        user_id = uuid.UUID(data["user_id"])
        created_at = int(data["created_at"])
        last_seen = int(data["last_seen"])
    except (KeyError, ValueError):
        await redis.delete(_key(sid))
        return None

    now = int(clock.now())
    age = now - created_at
    if age >= ABSOLUTE_S or now - last_seen >= IDLE_S:
        await delete_session(redis, sid)
        return None

    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(_key(sid), "last_seen", str(now))
        pipe.expire(_key(sid), min(IDLE_S, ABSOLUTE_S - age))
        await pipe.execute()
    return Session(sid=sid, user_id=user_id)


async def delete_session(redis: Redis, sid: str) -> None:
    user_id = await reply(redis.hget(_key(sid), "user_id"))
    async with redis.pipeline(transaction=True) as pipe:
        pipe.delete(_key(sid))
        if user_id:
            pipe.srem(f"user_sessions:{as_str(user_id)}", sid)
        await pipe.execute()


async def delete_all_sessions(redis: Redis, user_id: uuid.UUID) -> None:
    """End every session of a user (password reset AUTH-10, account deletion ACC-02)."""
    sids = await reply(redis.smembers(_user_key(user_id)))
    async with redis.pipeline(transaction=True) as pipe:
        for sid in sids:
            pipe.delete(_key(as_str(sid)))
        pipe.delete(_user_key(user_id))
        await pipe.execute()

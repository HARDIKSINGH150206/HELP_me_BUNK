"""Where the cached ERP token lives in Redis (SYNC-11; ARCHITECTURE §7).

worker-erp writes it through `erp.credentials.TokenCache`. The api only checks
whether it exists ([token_only] 409 on `POST /sync`, ERP-08) and drops it on
unlink (ERP-09). Both use this key, so the api never imports `erp/` (CLAUDE.md
hard rule 4). The token itself is never read here.
"""

import uuid

from redis.asyncio import Redis

from app.core.redis import reply


def token_key(user_id: uuid.UUID) -> str:
    return f"erp:token:{user_id}"


async def has_token(redis: Redis, user_id: uuid.UUID) -> bool:
    return bool(await reply(redis.exists(token_key(user_id))))


async def drop_token(redis: Redis, user_id: uuid.UUID) -> None:
    await reply(redis.delete(token_key(user_id)))

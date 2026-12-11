"""Shared route dependencies: the current session (SRS AUTHZ-01, AUTHZ-02, OPS-04).

Every protected route depends on `require_session`. The user ID a route acts on
comes only from here, never from the request (AUTHZ-02).
"""

from typing import Annotated

from arq.connections import ArqRedis
from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ApiSettings, get_settings
from app.core.errors import AppError
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.core.sessions import COOKIE_NAME, Session, load_session, sid_from_cookie
from app.db.session import get_db
from app.services import users
from app.services.activity import record_web_activity

Db = Annotated[AsyncSession, Depends(get_db)]
RedisDep = Annotated[Redis, Depends(get_redis)]
QueueDep = Annotated[ArqRedis, Depends(get_queue)]
SettingsDep = Annotated[ApiSettings, Depends(get_settings)]


def client_ip(request: Request) -> str:
    # Behind Nginx this is the forwarded client address (uvicorn proxy headers, P8-01).
    return request.client.host if request.client else "unknown"


async def require_session(
    request: Request, db: Db, redis: RedisDep, settings: SettingsDep
) -> Session:
    sid = sid_from_cookie(request.cookies.get(COOKIE_NAME), settings.SESSION_SECRET)
    session = await load_session(redis, sid) if sid else None
    if session is None:
        raise AppError("AUTH_REQUIRED", 401, "Please log in.")
    await record_web_activity(db, redis, session.user_id, settings.TZ_DISPLAY)
    return session


CurrentSession = Annotated[Session, Depends(require_session)]


async def require_admin(session: CurrentSession, db: Db) -> Session:
    """`/admin/*` needs `users.is_admin` (AUTHZ-03).

    Read from the database on every request, so revoking admin takes effect at once.
    """
    if not await users.is_admin(db, session.user_id):
        raise AppError("FORBIDDEN", 403, "You can't do that.")
    return session

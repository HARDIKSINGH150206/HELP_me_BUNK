"""Password reset (SRS AUTH-10; DECISIONS A-40).

worker-bot makes the token when it sends the email, so the raw token and the
email address never sit in the job queue. Redis holds only the token's SHA-256:

- `pwreset:{sha256(token)}` = `user_id|expires_at`; expiry is checked against
  `clock.now()`, the TTL only cleans up (A-38).
- `pwreset_user:{user_id}` = the current token's key, so a new request makes
  the previous link stop working.
- `pwreset_sent:{user_id}`: send times in a sliding hour; at most 3 emails.

Logs carry no email address, token or password (CLAUDE.md hard rule 6).
"""

import hashlib
import secrets
import uuid
from urllib.parse import urlencode

import structlog
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import AppError
from app.core.mail import Mailer
from app.core.redis import as_str
from app.core.security import hash_password
from app.core.sessions import delete_all_sessions
from app.db.models import User
from app.services import audit

log = structlog.get_logger()

TOKEN_TTL_S = 30 * 60
EMAILS_PER_HOUR = 3
EMAIL_WINDOW_S = 60 * 60

SUBJECT = "Reset your HELP-me-BUNK password"
BODY = """Someone asked to reset the password for your HELP-me-BUNK account.

To choose a new password, open this link within 30 minutes:
{link}

If you didn't ask for this, ignore this email. Your password stays the same.
"""


def _token_key(token: str) -> str:
    return f"pwreset:{hashlib.sha256(token.encode()).hexdigest()}"


def _invalid_token() -> AppError:
    return AppError("RESET_TOKEN_INVALID", 400, "This reset link is invalid or has expired.")


async def find_user_id(db: AsyncSession, email: str) -> uuid.UUID | None:
    """The active account with this (lowercased) email, if any."""
    user_id: uuid.UUID | None = await db.scalar(
        select(User.id).where(User.email == email, User.deleted_at.is_(None))
    )
    return user_id


async def issue_token(redis: Redis, user_id: uuid.UUID) -> str | None:
    """A new reset token for the user, or None if 3 were sent in the last hour."""
    now = clock.now()
    sent = f"pwreset_sent:{user_id}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(sent, "-inf", now - EMAIL_WINDOW_S)
        pipe.zcard(sent)
        pipe.get(f"pwreset_user:{user_id}")
        _, count, previous = await pipe.execute()
    if int(count) >= EMAILS_PER_HOUR:
        return None

    token = secrets.token_urlsafe(32)
    key = _token_key(token)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zadd(sent, {uuid.uuid4().hex: now})
        pipe.expire(sent, EMAIL_WINDOW_S)
        if previous:
            pipe.delete(as_str(previous))
        pipe.set(key, f"{user_id}|{now + TOKEN_TTL_S}", ex=TOKEN_TTL_S)
        pipe.set(f"pwreset_user:{user_id}", key, ex=TOKEN_TTL_S)
        await pipe.execute()
    return token


async def send_reset_email(
    db: AsyncSession, redis: Redis, mailer: Mailer, user_id: uuid.UUID, app_origin: str
) -> bool:
    """Email a reset link to the user. False if the account is gone or capped."""
    user = await db.scalar(select(User).where(User.id == user_id, User.deleted_at.is_(None)))
    if user is None:
        log.info("reset_email_skipped")
        return False
    token = await issue_token(redis, user_id)
    if token is None:
        log.warning("reset_email_capped")
        return False
    link = f"{app_origin.rstrip('/')}/reset?{urlencode({'token': token})}"
    await mailer.send(user.email, SUBJECT, BODY.format(link=link))
    log.info("reset_email_sent")
    return True


async def reset_password(
    db: AsyncSession, redis: Redis, token: str, password: str, ip_hash: str
) -> None:
    """Set a new password with a reset token, then end all of the user's sessions.

    The token is used up only once the new password is accepted, so a
    rejected password leaves the link working.
    """
    key = _token_key(token)
    raw = await redis.get(key)
    if raw is None:
        raise _invalid_token()
    user_id_s, _, expires_s = as_str(raw).partition("|")
    try:
        user_id = uuid.UUID(user_id_s)
        expired = clock.now() >= float(expires_s)
    except ValueError:
        raise _invalid_token() from None
    if expired:
        raise _invalid_token()
    user = await db.scalar(select(User).where(User.id == user_id, User.deleted_at.is_(None)))
    if user is None:
        raise _invalid_token()
    if password.lower() == user.username:  # AUTH-03
        raise AppError(
            "VALIDATION_ERROR", 422, "Some fields are invalid.", {"password": "same_as_username"}
        )

    if await redis.getdel(key) is None:  # another request used it first
        raise _invalid_token()
    new_hash = await hash_password(password)
    await db.execute(update(User).where(User.id == user_id).values(password_hash=new_hash))
    audit.add(db, audit.Action.PASSWORD_RESET, user_id, ip_hash)
    await db.commit()
    await delete_all_sessions(redis, user_id)
    await redis.delete(f"pwreset_user:{user_id}")
    log.info("password_reset")

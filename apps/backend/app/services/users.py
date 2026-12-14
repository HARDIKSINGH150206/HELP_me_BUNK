"""Registration and login (SRS AUTH-01…AUTH-06).

Owns writes to `users`. Logs carry no username, email, password or IP
(CLAUDE.md hard rule 6).
"""

import uuid

import structlog
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import ratelimit
from app.core.errors import AppError
from app.core.security import hash_password, keyed_hash, needs_rehash, verify_password
from app.db.models import User
from app.services import audit

log = structlog.get_logger()


def _invalid_credentials() -> AppError:
    return AppError("INVALID_CREDENTIALS", 401, "Wrong username or password.")


async def register_user(db: AsyncSession, username: str, email: str, password: str) -> User:
    """Create an account. Username and email arrive already lowercased and validated."""
    user = User(username=username, email=email, password_hash=await hash_password(password))
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        detail = str(exc.orig)
        if "uq_users_username" in detail:
            raise AppError(
                "USERNAME_TAKEN", 409, "That username is taken.", {"username": "taken"}
            ) from None
        if "uq_users_email" in detail:
            raise AppError(
                "EMAIL_TAKEN", 409, "That email is already registered.", {"email": "taken"}
            ) from None
        raise
    log.info("registered")
    return user


async def log_in(
    db: AsyncSession, redis: Redis, username: str, password: str, key_salt: str, ip_key: str
) -> User:
    """Check credentials under the login lockout (AUTH-06, A-39).

    A (username, IP) pair locks after 5 failures; a username is also capped at
    50 failures an hour across all IPs. Unknown usernames and wrong passwords
    fail the same way and count the same, so neither reveals whether an
    account exists (AUTH-05). Checked attempts are audited (ACC-04); attempts
    refused by a lock are not (A-42).
    """
    username = username.lower()
    user_key = keyed_hash(username, key_salt)
    if (
        left := await ratelimit.lock_remaining(redis, ratelimit.pair_key(user_key, ip_key))
    ) is not None:
        log.info("login_locked")
        raise ratelimit.rate_limited(left)
    if (left := await ratelimit.user_cap_remaining(redis, user_key)) is not None:
        log.warning("login_user_cap")
        raise ratelimit.rate_limited(left)

    user = await db.scalar(select(User).where(User.username == username, User.deleted_at.is_(None)))
    ok = await verify_password(user.password_hash if user else None, password)
    if user is None or not ok:
        if await ratelimit.record_failure(redis, user_key, ip_key):
            log.warning("login_pair_locked")
        else:
            log.info("login_failed")
        audit.add(db, audit.Action.LOGIN_FAIL, user.id if user else None, ip_key)
        await db.commit()
        raise _invalid_credentials()

    await ratelimit.clear_failures(redis, user_key, ip_key)
    if needs_rehash(user.password_hash):
        new_hash = await hash_password(password)
        await db.execute(update(User).where(User.id == user.id).values(password_hash=new_hash))
    audit.add(db, audit.Action.LOGIN_SUCCESS, user.id, ip_key)
    await db.commit()
    return user


async def is_admin(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Whether the account may use `/admin/*` (AUTHZ-03)."""
    return bool(await db.scalar(select(User.is_admin).where(User.id == user_id)))


async def set_admin(db: AsyncSession, username: str, admin: bool) -> bool:
    """Grant or revoke `/admin/*` (AUTHZ-03) for a live account, by username (case-
    insensitive). False if there is no such account. `require_admin` reads the flag on
    every request, so the change applies at once (A-73)."""
    result = await db.execute(
        update(User)
        .where(User.username == username.strip().lower(), User.deleted_at.is_(None))
        .values(is_admin=admin)
        .returning(User.id)
    )
    found = result.scalar_one_or_none() is not None
    await db.commit()
    return found

"""Linking a Telegram chat to an account (SRS BOT-01, BOT-02; ARCHITECTURE §7 `tg:link:{code}`).

The web asks for a one-time code (`create_code`) and shows the deep link
`https://t.me/<bot>?start=<code>`. Telegram sends `/start <code>` from the
chat; worker-bot calls `consume_code`, which reads and deletes the code in one
Redis command (single use) and links the chat. A chat links to one user and a
user to one chat: linking again moves the user to the new chat, and a chat
already linked to someone else is taken over by the new user.

Codes are secrets for their 10 minutes: they are never logged.
"""

import secrets
import uuid
from datetime import UTC, datetime
from typing import Final

import structlog
from redis.asyncio import Redis
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock, ratelimit
from app.core.redis import as_str, reply
from app.db.models import TelegramLink, User
from app.services import audit

log = structlog.get_logger()

CODE_TTL_S: Final = 600  # BOT-01: valid 10 minutes
CODE_BYTES: Final = 24  # token_urlsafe(24) is 32 URL-safe characters (BOT-01)
CREATE_LIMIT: Final = ratelimit.Limit("telegram_link", 20, 3600)


def code_key(code: str) -> str:
    return f"tg:link:{code}"


def deep_link(bot_username: str, code: str) -> str:
    return f"https://t.me/{bot_username}?start={code}"


async def create_code(redis: Redis, user_id: uuid.UUID) -> str:
    """A new single-use link code for `user_id`, valid CODE_TTL_S seconds (BOT-01)."""
    await ratelimit.hit(redis, CREATE_LIMIT, str(user_id))
    code = secrets.token_urlsafe(CODE_BYTES)
    await reply(redis.set(code_key(code), str(user_id), ex=CODE_TTL_S))
    return code


def looks_like_code(code: str) -> bool:
    return len(code) == 32 and all(c.isalnum() or c in "-_" for c in code)


async def consume_code(db: AsyncSession, redis: Redis, code: str, chat_id: int) -> uuid.UUID | None:
    """Link `chat_id` to the code's user and return the user id, or None if the code is
    unknown, expired, already used, or its account is gone (BOT-02)."""
    if not looks_like_code(code):
        return None
    raw = await reply(redis.getdel(code_key(code)))  # single use: read and delete at once
    if raw is None:
        return None
    user_id = uuid.UUID(as_str(raw))
    alive = await db.scalar(select(User.id).where(User.id == user_id, User.deleted_at.is_(None)))
    if alive is None:
        return None

    now = datetime.fromtimestamp(clock.now(), UTC)
    # A chat belongs to one user: a different account linked to this chat loses it.
    await db.execute(
        delete(TelegramLink).where(TelegramLink.chat_id == chat_id, TelegramLink.user_id != user_id)
    )
    # A user has one chat: linking again moves the link here; the settings stay.
    upsert = insert(TelegramLink).values(
        user_id=user_id, chat_id=chat_id, active=True, linked_at=now
    )
    await db.execute(
        upsert.on_conflict_do_update(
            index_elements=[TelegramLink.user_id],
            set_={"chat_id": chat_id, "active": True, "linked_at": now},
        )
    )
    audit.add(db, audit.Action.TELEGRAM_LINK, user_id, None)
    await db.commit()
    log.info("telegram_linked")
    return user_id


async def unlink(db: AsyncSession, user_id: uuid.UUID, ip_hash: str | None) -> bool:
    """Remove the user's Telegram link. True if there was one."""
    result = await db.execute(
        delete(TelegramLink).where(TelegramLink.user_id == user_id).returning(TelegramLink.user_id)
    )
    removed = result.scalar_one_or_none() is not None
    if removed:
        audit.add(db, audit.Action.TELEGRAM_UNLINK, user_id, ip_hash)
    await db.commit()
    return removed


async def user_for_chat(db: AsyncSession, chat_id: int) -> uuid.UUID | None:
    """The live account linked to `chat_id`, or None (BOT-12)."""
    user_id: uuid.UUID | None = await db.scalar(
        select(TelegramLink.user_id)
        .join(User, User.id == TelegramLink.user_id)
        .where(TelegramLink.chat_id == chat_id, User.deleted_at.is_(None))
    )
    return user_id


async def set_active(db: AsyncSession, chat_id: int, active: bool) -> None:
    """`active = false` when the student blocks the bot, true again when they unblock it
    or message it (P6-05). Inactive chats get no alerts or briefings."""
    await db.execute(
        update(TelegramLink)
        .where(TelegramLink.chat_id == chat_id, TelegramLink.active.is_not(active))
        .values(active=active)
    )
    await db.commit()

"""The student's own account: profile, settings, export and deletion
(SRS ATT-06, ACC-01, ACC-02, ACC-04, BOT-19; A-50, A-55).

Logs carry no username, email or password (CLAUDE.md hard rule 6).
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final

import structlog
from redis.asyncio import Redis
from sqlalchemy import delete, inspect, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock, ratelimit
from app.core.erp_token import drop_token
from app.core.errors import AppError
from app.core.security import verify_password
from app.core.sessions import delete_all_sessions
from app.db.models import (
    Attendance,
    AttendanceSnapshot,
    AuditEvent,
    Base,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    SyncJob,
    TelegramLink,
    User,
    UserActivityDay,
)
from app.services import audit, sync_jobs

log = structlog.get_logger()

# Per account. Deleting needs the password, so guesses from a stolen session are capped.
DELETE_LIMIT: Final = ratelimit.Limit("account_delete", 5, 3600)
EXPORT_LIMIT: Final = ratelimit.Limit("account_export", 10, 3600)
# ACC-01: everything stored except these.
NEVER_EXPORTED: Final = frozenset({"password_hash", "secret_ciphertext"})


@dataclass(frozen=True)
class TelegramPrefs:
    active: bool  # false once the student blocked the bot (BOT-20)
    alerts_on: bool
    briefing_on: bool


@dataclass(frozen=True)
class Profile:
    username: str
    email: str
    target_pct: int
    is_admin: bool
    created_at: datetime
    telegram: TelegramPrefs | None  # None when Telegram isn't linked


async def _user(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None:
        raise AppError("AUTH_REQUIRED", 401, "Please log in.")
    return user


async def profile(db: AsyncSession, user_id: uuid.UUID) -> Profile:
    """`GET /me`."""
    user = await _user(db, user_id)
    link = await db.get(TelegramLink, user_id)
    return Profile(
        username=user.username,
        email=user.email,
        target_pct=user.target_pct,
        is_admin=user.is_admin,
        created_at=user.created_at,
        telegram=(
            None if link is None else TelegramPrefs(link.active, link.alerts_on, link.briefing_on)
        ),
    )


async def update_settings(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    target_pct: int | None = None,
    alerts_on: bool | None = None,
    briefing_on: bool | None = None,
) -> Profile:
    """`PATCH /me/settings` (ATT-06; BOT-19 for the Telegram toggles). None leaves a value."""
    await _user(db, user_id)
    if target_pct is not None:
        await db.execute(update(User).where(User.id == user_id).values(target_pct=target_pct))
    prefs = {
        k: v
        for k, v in {"alerts_on": alerts_on, "briefing_on": briefing_on}.items()
        if v is not None
    }
    if prefs:
        result = await db.execute(
            update(TelegramLink).where(TelegramLink.user_id == user_id).values(**prefs)
        )
        if result.rowcount == 0:  # type: ignore[attr-defined]
            await db.rollback()
            field = next(iter(prefs))
            raise AppError(
                "VALIDATION_ERROR", 422, "Connect Telegram first.", {field: "telegram_not_linked"}
            )
    await db.commit()
    log.info("settings_updated")
    return await profile(db, user_id)


# --- Export (ACC-01) ----------------------------------------------------------------


def _json(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def _row(obj: Base) -> dict[str, Any]:
    return {
        attr.key: _json(getattr(obj, attr.key))
        for attr in inspect(obj).mapper.column_attrs
        if attr.key not in NEVER_EXPORTED
    }


async def export(
    db: AsyncSession, redis: Redis, user_id: uuid.UUID, ip_hash: str
) -> dict[str, Any]:
    """`GET /me/export`: every row stored about the student except the password hash and
    the sealed ERP password (ACC-01). ERP internal identifiers are included (A-55)."""
    await ratelimit.hit(redis, EXPORT_LIMIT, str(user_id))
    user = await _user(db, user_id)

    async def rows(model: type[Base], *order: Any) -> list[dict[str, Any]]:
        column = model.user_id  # type: ignore[attr-defined]
        result = await db.scalars(select(model).where(column == user_id).order_by(*order))
        return [_row(r) for r in result]

    subjects = (
        await db.scalars(
            select(Subject).where(Subject.user_id == user_id).order_by(Subject.course_code)
        )
    ).all()
    attendance = {
        a.subject_id: a
        for a in (
            await db.scalars(
                select(Attendance).where(Attendance.subject_id.in_([s.id for s in subjects]))
            )
        )
    }
    link = await db.get(ErpLink, user_id)
    telegram = await db.get(TelegramLink, user_id)
    data = {
        "exported_at": datetime.fromtimestamp(clock.now(), UTC).isoformat(),
        "user": _row(user),
        "erp_link": None if link is None else _row(link),
        "telegram_link": None if telegram is None else _row(telegram),
        "subjects": [
            {
                **_row(s),
                "attendance": None if s.id not in attendance else _row(attendance[s.id]),
            }
            for s in subjects
        ],
        "attendance_snapshots": await rows(AttendanceSnapshot, AttendanceSnapshot.day),
        "calendar_entries": await rows(CalendarEntry, CalendarEntry.starts_at),
        "holidays": await rows(Holiday, Holiday.day),
        "sync_jobs": await rows(SyncJob, SyncJob.created_at),
        "audit_events": await rows(AuditEvent, AuditEvent.at),
        "activity_days": await rows(UserActivityDay, UserActivityDay.day),
    }
    audit.add(db, audit.Action.EXPORT, user_id, ip_hash)
    await db.commit()
    log.info("account_exported")
    return data


# --- Delete (ACC-02) ----------------------------------------------------------------


async def delete_account(
    db: AsyncSession, redis: Redis, user_id: uuid.UUID, password: str, ip_hash: str
) -> None:
    """`DELETE /me` (ACC-02).

    At once: the username and email become `deleted-<id>`, the ERP data and the
    Telegram link are deleted, and every session ends. The retention job
    hard-deletes the rest at its next run (A-50).
    """
    await ratelimit.hit(redis, DELETE_LIMIT, str(user_id))
    user = await _user(db, user_id)
    if not await verify_password(user.password_hash, password):
        raise AppError(
            "INVALID_CREDENTIALS", 401, "That password isn't right.", {"password": "incorrect"}
        )

    await sync_jobs.lock_user(db, user_id)  # no ERP job writes for this user meanwhile
    await db.execute(delete(ErpLink).where(ErpLink.user_id == user_id))
    await db.execute(delete(Subject).where(Subject.user_id == user_id))  # cascades attendance
    await db.execute(delete(CalendarEntry).where(CalendarEntry.user_id == user_id))
    await db.execute(delete(Holiday).where(Holiday.user_id == user_id))
    await db.execute(delete(AttendanceSnapshot).where(AttendanceSnapshot.user_id == user_id))
    await db.execute(delete(TelegramLink).where(TelegramLink.user_id == user_id))
    tombstone = f"deleted-{user_id}"
    await db.execute(
        update(User)
        .where(User.id == user_id)
        .values(
            username=tombstone,
            email=tombstone,
            deleted_at=datetime.fromtimestamp(clock.now(), UTC),
        )
    )
    audit.add(db, audit.Action.ACCOUNT_DELETE, user_id, ip_hash)
    await db.commit()
    await drop_token(redis, user_id)
    await delete_all_sessions(redis, user_id)
    log.info("account_deleted")

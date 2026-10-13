"""Daily retention cleanup (SRS OPS-03, 6.4; A-50). Run by worker-bot at 03:00 IST.

Deletes `sync_jobs` older than 30 days (unless still queued or running),
snapshots, audit events and activity days older than 365 days, and finishes
pending account deletions (ACC-02): every user with `deleted_at` set is
hard-deleted, and the foreign keys cascade to their rows. Their audit events
stay, with `user_id` set to NULL, until they age out. One transaction; the
cached ERP tokens of deleted users are dropped after it commits.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import Delete, delete, literal_column
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.core.erp_token import drop_token
from app.db.models import AttendanceSnapshot, AuditEvent, SyncJob, User, UserActivityDay
from app.services.sync_jobs import IN_PROGRESS

SYNC_JOBS_KEPT = timedelta(days=30)
HISTORY_KEPT = timedelta(days=365)


@dataclass(frozen=True)
class Removed:
    """Rows deleted per table, for the log (counts only, rule 6)."""

    sync_jobs: int
    snapshots: int
    audit_events: int
    activity_days: int
    users: int


async def cleanup(sessions: async_sessionmaker[AsyncSession], redis: Redis) -> Removed:
    now = datetime.fromtimestamp(clock.now(), UTC)
    today = clock.today_ist()
    async with sessions.begin() as db:
        users: list[uuid.UUID] = list(
            await db.scalars(delete(User).where(User.deleted_at.is_not(None)).returning(User.id))
        )
        removed = Removed(
            sync_jobs=await _count(
                db,
                delete(SyncJob).where(
                    SyncJob.created_at < now - SYNC_JOBS_KEPT,
                    SyncJob.status.not_in(IN_PROGRESS),
                ),
            ),
            snapshots=await _count(
                db, delete(AttendanceSnapshot).where(AttendanceSnapshot.day < today - HISTORY_KEPT)
            ),
            audit_events=await _count(
                db, delete(AuditEvent).where(AuditEvent.at < now - HISTORY_KEPT)
            ),
            activity_days=await _count(
                db, delete(UserActivityDay).where(UserActivityDay.day < today - HISTORY_KEPT)
            ),
            users=len(users),
        )
    for user_id in users:
        await drop_token(redis, user_id)
    return removed


async def _count(db: AsyncSession, statement: Delete) -> int:
    rows: Sequence[Any] = (await db.execute(statement.returning(literal_column("1")))).all()
    return len(rows)

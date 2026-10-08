"""Linking, refreshing and unlinking the ERP from the api (SRS ERP-01, ERP-02, ERP-06,
ERP-08, ERP-09, ACC-03; ARCHITECTURE §8.1; A-49).

The api never talks to the ERP and never holds the private key (CLAUDE.md hard
rule 4): it seals the password with the worker's public key and queues a
`link_erp` job (worker-erp logs in, runs the first sync and audits the
link or refresh). Requests for one user are serialized by `sync_jobs.lock_user`.
Nothing here logs an ERP username, password or ciphertext (rule 6).
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock, ratelimit
from app.core.config import ApiSettings, CredentialMode
from app.core.erp_token import drop_token, has_token
from app.core.errors import AppError
from app.core.sealing import seal
from app.db.models import AttendanceSnapshot, CalendarEntry, ErpLink, Holiday, Subject, User
from app.services import audit, sync_jobs

log = structlog.get_logger()


@dataclass(frozen=True)
class LinkStatus:
    """`GET /erp/link`. No ERP username, ERP ids or semester (A-33, A-49)."""

    linked: bool
    status: str | None  # 'active' or 'invalid' (ERP-10)
    last_synced_at: datetime | None
    credential_mode: CredentialMode
    session_expired: bool  # [token_only] linked with no cached token (ERP-08)
    pending_job_id: uuid.UUID | None  # a queued or running ERP job to poll


async def request_link(
    db: AsyncSession,
    redis: Redis,
    queue: ArqRedis,
    settings: ApiSettings,
    user_id: uuid.UUID,
    erp_username: str,
    erp_password: str,
) -> uuid.UUID:
    """`POST /erp/link` with consent given (ERP-01, ERP-02, ACC-03): the job id to poll."""
    await sync_jobs.lock_user(db, user_id)
    pending = await sync_jobs.in_progress(db, user_id, sync_jobs.LINK_KINDS)
    if pending is not None:
        await db.rollback()
        return pending  # a double submit: not a new attempt (A-49)
    if await db.get(ErpLink, user_id) is not None:
        raise AppError("ERP_ALREADY_LINKED", 409, "Your ERP account is already linked.")
    await db.execute(
        update(User)
        .where(User.id == user_id)
        .values(consent_at=datetime.fromtimestamp(clock.now(), UTC))
    )
    return await _start(db, redis, queue, settings, user_id, erp_username, erp_password, "link")


async def request_refresh(
    db: AsyncSession,
    redis: Redis,
    queue: ArqRedis,
    settings: ApiSettings,
    user_id: uuid.UUID,
    erp_password: str,
) -> uuid.UUID:
    """`POST /erp/refresh` (ERP-08, ERP-10): log in again with the stored ERP username."""
    await sync_jobs.lock_user(db, user_id)
    pending = await sync_jobs.in_progress(db, user_id, sync_jobs.LINK_KINDS)
    if pending is not None:
        await db.rollback()
        return pending
    link = await db.get(ErpLink, user_id)
    if link is None:
        raise sync_jobs.not_linked()
    return await _start(
        db, redis, queue, settings, user_id, link.erp_username, erp_password, "refresh"
    )


async def _start(
    db: AsyncSession,
    redis: Redis,
    queue: ArqRedis,
    settings: ApiSettings,
    user_id: uuid.UUID,
    erp_username: str,
    erp_password: str,
    kind: str,
) -> uuid.UUID:
    # Counted only for attempts that reach the ERP (ERP-06; refresh too, ERP-10).
    await ratelimit.hit_sliding(redis, ratelimit.ERP_LINK, str(user_id))
    ciphertext = seal(settings.ERP_SEAL_PUBLIC_KEY, erp_password)
    job_id = sync_jobs.add_job(db, user_id, kind, "link" if kind == "link" else "manual")
    await db.commit()
    await sync_jobs.enqueue(db, queue, job_id, "link_erp", str(user_id), erp_username, ciphertext)
    return job_id


async def unlink(db: AsyncSession, redis: Redis, user_id: uuid.UUID, ip_hash: str) -> None:
    """`DELETE /erp/link` (ERP-09): the link and every row read from the ERP, then the
    cached token. Idempotent. A sync already running finds no link and writes nothing."""
    await sync_jobs.lock_user(db, user_id)
    result = await db.execute(delete(ErpLink).where(ErpLink.user_id == user_id))
    # Subjects cascade to attendance and their calendar entries; unmatched
    # entries (subject_id NULL) are deleted by user.
    await db.execute(delete(Subject).where(Subject.user_id == user_id))
    await db.execute(delete(CalendarEntry).where(CalendarEntry.user_id == user_id))
    await db.execute(delete(Holiday).where(Holiday.user_id == user_id))
    await db.execute(delete(AttendanceSnapshot).where(AttendanceSnapshot.user_id == user_id))
    if result.rowcount:  # type: ignore[attr-defined]
        audit.add(db, audit.Action.ERP_UNLINK, user_id, ip_hash)
    await db.commit()
    await drop_token(redis, user_id)
    log.info("erp_unlinked")


async def status(
    db: AsyncSession, redis: Redis, mode: CredentialMode, user_id: uuid.UUID
) -> LinkStatus:
    link = await db.get(ErpLink, user_id)
    pending = await sync_jobs.in_progress(db, user_id, sync_jobs.ERP_KINDS)
    expired = link is not None and mode == "token_only" and not await has_token(redis, user_id)
    return LinkStatus(
        linked=link is not None,
        status=link.status if link else None,
        last_synced_at=link.last_ok_at if link else None,
        credential_mode=mode,
        session_expired=expired,
        pending_job_id=pending,
    )

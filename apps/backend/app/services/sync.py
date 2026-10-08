"""The sync pipeline (ARCHITECTURE §8.2 steps 3-7; SRS ERP-03, ERP-05, SYNC-04).

P4-05 builds the seam (A-47): get a token, fetch the attendance summary with
the stored student reference (refreshing it on a 404, A-33), and write
`erp_links` in one transaction. P4-06 adds the calendar fetch, validation
(SRS 6.3) and the subject, attendance, calendar and snapshot writes inside that
same transaction.

Reads, ERP calls and the write use separate short transactions, so no database
transaction stays open while the ERP answers. Nothing here logs a username,
auid, ERP id or ciphertext (CLAUDE.md hard rule 6).
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

import structlog
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.db.models import ErpLink
from app.erp.client import ErpClient
from app.erp.credentials import CredentialProvider, ErpAccount
from app.erp.errors import ErpAccountInUse, ErpSessionExpired
from app.erp.models import StudentDetails, SubjectAttendance
from app.services import audit

log = structlog.get_logger()


@dataclass(frozen=True)
class NewLink:
    """A link or refresh: the login has just succeeded (ERP-03)."""

    erp_username: str = field(repr=False)
    erp_user_id: int = field(repr=False)
    # [stored] the ciphertext to save; [token_only] None (ERP-07).
    ciphertext: bytes | None = field(repr=False)
    refresh: bool = False


@dataclass(frozen=True)
class Fetched:
    student: StudentDetails = field(repr=False)
    attendance: list[SubjectAttendance] = field(repr=False)


def _now() -> datetime:
    return datetime.fromtimestamp(clock.now(), UTC)


def _reference(link: ErpLink | None) -> StudentDetails | None:
    if link is None or link.semester_no is None:
        return None
    return StudentDetails(id=int(link.erp_student_id), current_sem=link.semester_no)


async def link(
    sessions: async_sessionmaker[AsyncSession],
    creds: CredentialProvider,
    client: ErpClient,
    user_id: uuid.UUID,
    new: NewLink,
) -> None:
    """The first sync of a link or refresh. On any error nothing is written (A-21)."""
    async with sessions() as db:
        existing = await db.get(ErpLink, user_id)
        same_account = existing is not None and existing.erp_user_id == str(new.erp_user_id)
        stored = _reference(existing) if same_account else None
        await _check_account_free(db, user_id, new.erp_user_id)

    account = ErpAccount(user_id, new.erp_username, new.ciphertext)
    fetched = await _fetch(creds, client, account, stored)

    try:
        async with sessions.begin() as db:
            await _check_account_free(db, user_id, new.erp_user_id)
            row = await db.get(ErpLink, user_id, with_for_update=True)
            if row is None:
                row = ErpLink(user_id=user_id)
                db.add(row)
            row.erp_username = new.erp_username
            row.erp_user_id = str(new.erp_user_id)
            row.secret_ciphertext = new.ciphertext
            row.status = "active"
            _apply(row, fetched)
            # P4-06: validate and write subjects, attendance, calendar, snapshot here.
            action = audit.Action.ERP_REFRESH if new.refresh else audit.Action.ERP_LINK
            audit.add(db, action, user_id, None)
    except IntegrityError as exc:
        in_use = "uq_erp_links_erp_user_id" in str(exc.orig)
        if not in_use:
            raise
    else:
        log.info("erp_linked", refresh=new.refresh)
        return
    # Raised outside the except block: the IntegrityError text holds the ERP id.
    raise ErpAccountInUse("ERP account linked to another user")


async def sync(
    sessions: async_sessionmaker[AsyncSession],
    creds: CredentialProvider,
    client: ErpClient,
    user_id: uuid.UUID,
) -> None:
    """A sync of an existing link (SYNC-04, seam only until P4-06)."""
    async with sessions() as db:
        existing = await db.get(ErpLink, user_id)
        if existing is None:
            # Unlinked after the job was queued; the api refuses new ones (ERP_NOT_LINKED).
            raise ErpSessionExpired("no ERP link")
        account = ErpAccount(user_id, existing.erp_username, existing.secret_ciphertext)
        stored = _reference(existing)

    fetched = await _fetch(creds, client, account, stored)

    async with sessions.begin() as db:
        row = await db.get(ErpLink, user_id, with_for_update=True)
        if row is None:
            raise ErpSessionExpired("no ERP link")
        _apply(row, fetched)
        # P4-06: validate and write subjects, attendance, calendar, snapshot here.
    log.info("erp_synced")


async def mark_invalid(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> bool:
    """ERP-10: a 401 on a background ([stored]) login for a linked user. Never for a
    link or refresh the student started (A-47). True if there was a link to mark."""
    async with sessions.begin() as db:
        result = await db.execute(
            update(ErpLink).where(ErpLink.user_id == user_id).values(status="invalid")
        )
    marked = bool(result.rowcount)  # type: ignore[attr-defined]
    if marked:
        # The web banner reads the status; P6 adds the Telegram message.
        log.warning("erp_link_invalid")
    return marked


async def _check_account_free(db: AsyncSession, user_id: uuid.UUID, erp_user_id: int) -> None:
    """ERP-05: one ERP account per app account. The unique constraint backs this up."""
    owner = await db.scalar(
        select(ErpLink.user_id).where(
            ErpLink.erp_user_id == str(erp_user_id), ErpLink.user_id != user_id
        )
    )
    if owner is not None:
        raise ErpAccountInUse("ERP account linked to another user")


async def _fetch(
    creds: CredentialProvider,
    client: ErpClient,
    account: ErpAccount,
    stored: StudentDetails | None,
) -> Fetched:
    """The attendance summary, through the credential provider (ERP-11) and the
    student-reference refresh (A-33). The login username is the auid (ERP-CONTRACT §2)."""

    async def fetch(token: str) -> tuple[list[SubjectAttendance], StudentDetails]:
        async def attendance(student: StudentDetails) -> list[SubjectAttendance]:
            return await client.get_attendance(token, student.id, student.current_sem)

        return await client.with_student_refresh(token, account.erp_username, stored, attendance)

    rows, student = await creds.call(account, fetch)
    return Fetched(student=student, attendance=rows)


def _apply(row: ErpLink, fetched: Fetched) -> None:
    row.erp_student_id = str(fetched.student.id)
    row.semester_no = fetched.student.current_sem
    row.last_ok_at = _now()

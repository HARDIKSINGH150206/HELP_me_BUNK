"""Academic terms and term holidays (SRS OPS-05, OPS-06, OPS-07; A-35, A-51).

Terms are college-wide settings entered by the admin from the official
academic calendar, never per-user data and never from the ERP. Every change is
audited in the same transaction (ACC-04).

Overlap (OPS-05) is checked by the app under a transaction-level advisory lock
per `semester_no`, so two admins saving at once cannot both slip an
overlapping term past the check. The (`semester_no`, `starts_on`) unique
constraint backs it up.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

import structlog
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import AppError
from app.db.models import AcademicTerm, TermHoliday
from app.services import audit

log = structlog.get_logger()

# Distinguishes these advisory locks from any other user of pg_advisory_xact_lock.
_LOCK_NAMESPACE = 5_070


@dataclass(frozen=True)
class TermFields:
    semester_no: int
    starts_on: date
    ends_on: date
    notes: str | None


@dataclass(frozen=True)
class TermChanges:
    """A partial edit: None leaves a field as it is. `clear_notes` removes the notes."""

    semester_no: int | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    notes: str | None = None
    clear_notes: bool = False


def _conflict() -> AppError:
    return AppError("TERM_CONFLICT", 409, "This semester already has a term on these dates.")


def _not_found() -> AppError:
    return AppError("NOT_FOUND", 404, "Not found.")


def _check_dates(starts_on: date, ends_on: date) -> None:
    if ends_on < starts_on:
        raise AppError(
            "VALIDATION_ERROR",
            422,
            "The last working day can't be before the start.",
            {"ends_on": "before_starts_on"},
        )


async def _lock_semester(db: AsyncSession, semester_no: int) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :key)"),
        {"ns": _LOCK_NAMESPACE, "key": semester_no},
    )


async def _check_no_overlap(
    db: AsyncSession, fields: TermFields, exclude_id: uuid.UUID | None
) -> None:
    """Two terms of one semester may not share a day (OPS-05). Call under `_lock_semester`."""
    query = select(AcademicTerm.id).where(
        AcademicTerm.semester_no == fields.semester_no,
        AcademicTerm.starts_on <= fields.ends_on,
        AcademicTerm.ends_on >= fields.starts_on,
    )
    if exclude_id is not None:
        query = query.where(AcademicTerm.id != exclude_id)
    if await db.scalar(query.limit(1)) is not None:
        raise _conflict()


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise _conflict() from None


async def list_terms(db: AsyncSession) -> list[tuple[AcademicTerm, list[TermHoliday]]]:
    """Every term with its holidays, newest first."""
    terms = (
        await db.scalars(
            select(AcademicTerm).order_by(AcademicTerm.starts_on.desc(), AcademicTerm.semester_no)
        )
    ).all()
    holidays = (await db.scalars(select(TermHoliday).order_by(TermHoliday.day))).all()
    by_term: dict[uuid.UUID, list[TermHoliday]] = {}
    for holiday in holidays:
        by_term.setdefault(holiday.term_id, []).append(holiday)
    return [(term, by_term.get(term.id, [])) for term in terms]


async def get_term(db: AsyncSession, term_id: uuid.UUID) -> tuple[AcademicTerm, list[TermHoliday]]:
    term = await db.get(AcademicTerm, term_id)
    if term is None:
        raise _not_found()
    holidays = (
        await db.scalars(
            select(TermHoliday).where(TermHoliday.term_id == term_id).order_by(TermHoliday.day)
        )
    ).all()
    return term, list(holidays)


async def create_term(
    db: AsyncSession, fields: TermFields, admin_id: uuid.UUID, ip_hash: str
) -> AcademicTerm:
    _check_dates(fields.starts_on, fields.ends_on)
    await _lock_semester(db, fields.semester_no)
    await _check_no_overlap(db, fields, exclude_id=None)
    term = AcademicTerm(
        semester_no=fields.semester_no,
        starts_on=fields.starts_on,
        ends_on=fields.ends_on,
        notes=fields.notes,
    )
    db.add(term)
    audit.add(db, audit.Action.TERM_CHANGE, admin_id, ip_hash)
    await _commit(db)
    log.info("term_created")
    return term


async def update_term(
    db: AsyncSession,
    term_id: uuid.UUID,
    changes: TermChanges,
    admin_id: uuid.UUID,
    ip_hash: str,
) -> AcademicTerm:
    """Apply the fields the admin sent. Holidays must still lie within the term (A-51)."""
    term = await db.get(AcademicTerm, term_id)
    if term is None:
        raise _not_found()
    merged = TermFields(
        semester_no=changes.semester_no if changes.semester_no is not None else term.semester_no,
        starts_on=changes.starts_on or term.starts_on,
        ends_on=changes.ends_on or term.ends_on,
        notes=None if changes.clear_notes else (changes.notes or term.notes),
    )
    _check_dates(merged.starts_on, merged.ends_on)
    # Lock both semesters when the number changes, in a fixed order (no deadlock).
    for semester_no in sorted({term.semester_no, merged.semester_no}):
        await _lock_semester(db, semester_no)
    await _check_no_overlap(db, merged, exclude_id=term_id)
    outside = await db.scalar(
        select(func.count())
        .select_from(TermHoliday)
        .where(
            TermHoliday.term_id == term_id,
            (TermHoliday.day < merged.starts_on) | (TermHoliday.day > merged.ends_on),
        )
    )
    if outside:
        raise AppError(
            "VALIDATION_ERROR",
            422,
            "Remove the term holidays outside the new dates first.",
            {"holidays": "outside_term"},
        )
    term.semester_no = merged.semester_no
    term.starts_on = merged.starts_on
    term.ends_on = merged.ends_on
    term.notes = merged.notes
    term.updated_at = datetime.fromtimestamp(clock.now(), UTC)
    audit.add(db, audit.Action.TERM_CHANGE, admin_id, ip_hash)
    await _commit(db)
    await db.refresh(term)
    log.info("term_updated")
    return term


async def delete_term(
    db: AsyncSession, term_id: uuid.UUID, admin_id: uuid.UUID, ip_hash: str
) -> None:
    """Delete a term; its holidays go with it (ON DELETE CASCADE)."""
    result = await db.execute(delete(AcademicTerm).where(AcademicTerm.id == term_id))
    if result.rowcount == 0:  # type: ignore[attr-defined]
        await db.rollback()
        raise _not_found()
    audit.add(db, audit.Action.TERM_CHANGE, admin_id, ip_hash)
    await db.commit()
    log.info("term_deleted")


async def put_holiday(
    db: AsyncSession, term_id: uuid.UUID, day: date, name: str, admin_id: uuid.UUID, ip_hash: str
) -> TermHoliday:
    """Add a term holiday, or rename the one already on that day (OPS-06, A-51)."""
    term = await db.get(AcademicTerm, term_id, with_for_update=True)
    if term is None:
        raise _not_found()
    if not term.starts_on <= day <= term.ends_on:
        raise AppError(
            "VALIDATION_ERROR", 422, "The date must lie within the term.", {"day": "outside_term"}
        )
    holiday = await db.get(TermHoliday, (term_id, day))
    if holiday is None:
        holiday = TermHoliday(term_id=term_id, day=day, name=name)
        db.add(holiday)
    else:
        holiday.name = name
    audit.add(db, audit.Action.TERM_HOLIDAY_CHANGE, admin_id, ip_hash)
    await db.commit()
    log.info("term_holiday_saved")
    return holiday


async def delete_holiday(
    db: AsyncSession, term_id: uuid.UUID, day: date, admin_id: uuid.UUID, ip_hash: str
) -> None:
    result = await db.execute(
        delete(TermHoliday).where(TermHoliday.term_id == term_id, TermHoliday.day == day)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        await db.rollback()
        raise _not_found()
    audit.add(db, audit.Action.TERM_HOLIDAY_CHANGE, admin_id, ip_hash)
    await db.commit()
    log.info("term_holiday_deleted")


async def current_term(db: AsyncSession, semester_no: int, today: date) -> AcademicTerm | None:
    """A student's current term (OPS-07): their semester's term containing today (IST).

    `today` is the IST date (`clock.today_ist()`). Terms of one semester never
    overlap (OPS-05), so there is at most one.
    """
    term: AcademicTerm | None = await db.scalar(
        select(AcademicTerm).where(
            AcademicTerm.semester_no == semester_no,
            AcademicTerm.starts_on <= today,
            AcademicTerm.ends_on >= today,
        )
    )
    return term


async def holiday_days(db: AsyncSession, term_id: uuid.UUID) -> set[date]:
    """The term's admin-entered holidays, excluded from R like ERP holidays (OPS-06, BR-08)."""
    return set(
        (await db.scalars(select(TermHoliday.day).where(TermHoliday.term_id == term_id))).all()
    )

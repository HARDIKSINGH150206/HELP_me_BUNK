"""Attendance reads for the API and the bot (SRS ATT-01, ATT-02, ATT-05, BR-08, BR-09,
BR-15, OPS-07; D-10; A-52).

Every number comes from `app.attendance` (CLAUDE.md hard rule 3): this module
only loads rows and hands plain integers, dates and labels to the calculator
and the projection. Nothing here logs attendance values or course codes (rule 6).
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attendance import projection, rules
from app.attendance.projection import ClassBlock, ProjectionStatus
from app.core import clock
from app.core.errors import AppError
from app.db.models import (
    AcademicTerm,
    Attendance,
    AttendanceSnapshot,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    User,
)
from app.services import terms

STALE_AFTER: Final = timedelta(hours=6)  # BR-15
# With no current term, history covers about one semester (A-52).
HISTORY_WITHOUT_TERM: Final = timedelta(days=120)

_STATUS_ORDER: Final = {
    rules.Status.BELOW: 0,
    rules.Status.EDGE: 1,
    rules.Status.OK: 2,
    rules.Status.NO_CLASSES: 3,
}


@dataclass(frozen=True)
class SubjectNow:
    subject_id: uuid.UUID
    course_code: str
    name: str
    present: int
    total: int
    percent_tenths: int | None
    status: rules.Status
    can_skip_now: int
    must_attend: int


@dataclass(frozen=True)
class Current:
    """ATT-01."""

    target_pct: int
    synced_at: datetime | None
    stale: bool
    overall_tenths: int | None
    subjects: list[SubjectNow]


@dataclass(frozen=True)
class SubjectProjection:
    subject_id: uuid.UUID
    course_code: str
    name: str
    remaining: int | None  # None when the schedule is unknown
    skips_left_semester: int | Literal["CANNOT_RECOVER"] | None
    schedule_unknown: bool


@dataclass(frozen=True)
class Semester:
    """ATT-02. `subjects` is empty unless the status is ESTIMATED."""

    projection_status: ProjectionStatus
    semester_end: date | None
    subjects: list[SubjectProjection]


@dataclass(frozen=True)
class HistoryPoint:
    course_code: str
    present: int
    total: int
    percent_tenths: int | None


@dataclass(frozen=True)
class HistoryDay:
    day: date
    overall_tenths: int | None
    subjects: list[HistoryPoint]


@dataclass(frozen=True)
class History:
    """ATT-05."""

    since: date
    days: list[HistoryDay]


def _not_linked() -> AppError:
    return AppError("ERP_NOT_LINKED", 409, "Link your ERP account first.")


async def _link(db: AsyncSession, user_id: uuid.UUID) -> ErpLink:
    link = await db.get(ErpLink, user_id)
    if link is None:
        raise _not_linked()
    return link


async def _target(db: AsyncSession, user_id: uuid.UUID) -> int:
    target = await db.scalar(select(User.target_pct).where(User.id == user_id))
    return rules.DEFAULT_TARGET if target is None else target


async def _subjects(
    db: AsyncSession, user_id: uuid.UUID
) -> list[tuple[Subject, Attendance | None]]:
    rows = await db.execute(
        select(Subject, Attendance)
        .outerjoin(Attendance, Attendance.subject_id == Subject.id)
        .where(Subject.user_id == user_id)
    )
    return [(subject, att) for subject, att in rows.tuples()]


async def current(db: AsyncSession, user_id: uuid.UUID) -> Current:
    """ATT-01: per-subject status now, sorted BELOW, EDGE, OK, NO_CLASSES, then name."""
    await _link(db, user_id)
    target = await _target(db, user_id)
    out: list[SubjectNow] = []
    counts: list[tuple[int, int]] = []
    synced: list[datetime] = []
    for subject, att in await _subjects(db, user_id):
        present, total = (att.present, att.total) if att is not None else (0, 0)
        if att is not None:
            synced.append(att.synced_at)
        counts.append((present, total))
        out.append(
            SubjectNow(
                subject_id=subject.id,
                course_code=subject.course_code,
                name=subject.name,
                present=present,
                total=total,
                percent_tenths=rules.display_tenths(present, total),
                status=rules.status(present, total, target),
                can_skip_now=rules.can_skip_now(present, total, target),
                must_attend=rules.must_attend(present, total, target),
            )
        )
    out.sort(key=lambda s: (_STATUS_ORDER[s.status], s.name.casefold(), s.course_code))
    # A sync writes every row in one transaction, so they share one time; take the oldest.
    synced_at = min(synced) if synced else None
    now = clock.now_ist()
    return Current(
        target_pct=target,
        synced_at=synced_at,
        stale=synced_at is not None and now - synced_at > STALE_AFTER,
        overall_tenths=rules.overall_tenths(counts),
        subjects=out,
    )


async def _current_term(db: AsyncSession, link: ErpLink, today: date) -> AcademicTerm | None:
    if link.semester_no is None:
        return None
    return await terms.current_term(db, link.semester_no, today)


async def semester(db: AsyncSession, user_id: uuid.UUID) -> Semester:
    """ATT-02: classes left (R, BR-08) and skips left this semester (BR-09), all estimates."""
    link = await _link(db, user_id)
    now = clock.now_ist()
    today = now.date()
    term = await _current_term(db, link, today)
    if term is None:
        return Semester(ProjectionStatus.TERM_NOT_SET, None, [])

    window_start = max(term.starts_on, today - timedelta(days=projection.PATTERN_WINDOW_DAYS))
    entries = await db.execute(
        select(CalendarEntry.starts_at, CalendarEntry.label).where(
            CalendarEntry.user_id == user_id, CalendarEntry.day >= window_start
        )
    )
    blocks = []
    for starts_at, label in entries.tuples():
        local = starts_at.astimezone(clock.IST)
        blocks.append(ClassBlock(local.date(), local.time(), label))
    if not projection.has_enough_history(blocks, today, term.starts_on):
        return Semester(ProjectionStatus.NOT_ENOUGH_TIMETABLE_DATA, term.ends_on, [])

    erp_holidays = await db.scalars(
        select(Holiday.day).where(Holiday.user_id == user_id, Holiday.day >= window_start)
    )
    holidays = frozenset(erp_holidays.all()) | await terms.holiday_days(db, term.id)
    pattern = projection.weekly_pattern(blocks, today, term.starts_on, holidays)
    classes = projection.future_classes(
        blocks, today, now.time().replace(tzinfo=None), term.starts_on, term.ends_on, holidays
    )
    remaining = projection.remaining_by_label(classes)
    target = await _target(db, user_id)

    out: list[SubjectProjection] = []
    for subject, att in await _subjects(db, user_id):
        present, total = (att.present, att.total) if att is not None else (0, 0)
        known = projection.schedule_known(subject.course_code, classes, pattern)
        r = remaining[subject.course_code] if known else None
        out.append(
            SubjectProjection(
                subject_id=subject.id,
                course_code=subject.course_code,
                name=subject.name,
                remaining=r,
                skips_left_semester=(
                    None if r is None else rules.skips_left_semester(present, total, r, target)
                ),
                schedule_unknown=not known,
            )
        )
    out.sort(key=lambda s: (s.name.casefold(), s.course_code))
    return Semester(ProjectionStatus.ESTIMATED, term.ends_on, out)


async def history(db: AsyncSession, user_id: uuid.UUID) -> History:
    """ATT-05: daily snapshots for the current semester, for the student's current subjects.

    The semester starts at the current term's start; with no current term,
    the last 120 days are used (A-52).
    """
    link = await _link(db, user_id)
    today = clock.today_ist()
    term = await _current_term(db, link, today)
    since = term.starts_on if term is not None else today - HISTORY_WITHOUT_TERM
    codes = {subject.course_code for subject, _att in await _subjects(db, user_id)}
    snapshots = await db.scalars(
        select(AttendanceSnapshot)
        .where(AttendanceSnapshot.user_id == user_id, AttendanceSnapshot.day >= since)
        .order_by(AttendanceSnapshot.day)
    )
    days: list[HistoryDay] = []
    for snapshot in snapshots:
        points = [
            HistoryPoint(
                course_code=row["course_code"],
                present=row["present"],
                total=row["total"],
                percent_tenths=rules.display_tenths(row["present"], row["total"]),
            )
            for row in snapshot.totals
            if row["course_code"] in codes
        ]
        if points:
            days.append(
                HistoryDay(
                    day=snapshot.day,
                    overall_tenths=rules.overall_tenths((p.present, p.total) for p in points),
                    subjects=points,
                )
            )
    return History(since=since, days=days)

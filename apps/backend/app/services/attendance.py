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
from app.attendance.projection import ClassBlock, FutureClass, ProjectionStatus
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
MAX_PLAN_DAYS: Final = 31  # UI-UX §4.6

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
        present, total = _counts(att)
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


@dataclass(frozen=True)
class _Projection:
    """The classes left this term and how far they can be trusted (BR-08, A-53)."""

    status: ProjectionStatus
    term: AcademicTerm | None
    classes: list[FutureClass]
    pattern: projection.Pattern

    def remaining(self, label: str) -> int | None:
        """R for a subject: None unless projections are available and its schedule is known."""
        if self.status is not ProjectionStatus.ESTIMATED:
            return None
        if not projection.schedule_known(label, self.classes, self.pattern):
            return None
        return sum(1 for c in self.classes if c.label == label)


async def _project(
    db: AsyncSession, link: ErpLink, now: datetime, until: date | None
) -> _Projection:
    """Load the calendar and project the classes left.

    With a current term, classes run to its last working day. Without one,
    to `until` when given (a leave plan's last day), else none (A-53).
    """
    today = now.date()
    term = await _current_term(db, link, today)
    window_start = today - timedelta(days=projection.PATTERN_WINDOW_DAYS)
    start: date = term.starts_on if term is not None else window_start
    end: date | None = term.ends_on if term is not None else until
    entries = await db.execute(
        select(CalendarEntry.starts_at, CalendarEntry.label).where(
            CalendarEntry.user_id == link.user_id,
            CalendarEntry.day >= max(start, window_start),
        )
    )
    blocks = []
    for starts_at, label in entries.tuples():
        local = starts_at.astimezone(clock.IST)
        blocks.append(ClassBlock(local.date(), local.time(), label))

    if term is None:
        status = ProjectionStatus.TERM_NOT_SET
    elif not projection.has_enough_history(blocks, today, term.starts_on):
        status = ProjectionStatus.NOT_ENOUGH_TIMETABLE_DATA
    else:
        status = ProjectionStatus.ESTIMATED

    erp_holidays = await db.scalars(
        select(Holiday.day).where(Holiday.user_id == link.user_id, Holiday.day >= window_start)
    )
    holidays = frozenset(erp_holidays.all())
    if term is not None:
        holidays |= await terms.holiday_days(db, term.id)
    pattern = projection.weekly_pattern(blocks, today, start, holidays)
    classes = (
        []
        if end is None
        else projection.future_classes(
            blocks, today, now.time().replace(tzinfo=None), start, end, holidays
        )
    )
    return _Projection(status, term, classes, pattern)


async def semester(db: AsyncSession, user_id: uuid.UUID) -> Semester:
    """ATT-02: classes left (R, BR-08) and skips left this semester (BR-09), all estimates."""
    link = await _link(db, user_id)
    proj = await _project(db, link, clock.now_ist(), until=None)
    semester_end = proj.term.ends_on if proj.term is not None else None
    if proj.status is not ProjectionStatus.ESTIMATED:
        return Semester(proj.status, semester_end, [])
    target = await _target(db, user_id)

    out: list[SubjectProjection] = []
    for subject, att in await _subjects(db, user_id):
        present, total = _counts(att)
        r = proj.remaining(subject.course_code)
        out.append(
            SubjectProjection(
                subject_id=subject.id,
                course_code=subject.course_code,
                name=subject.name,
                remaining=r,
                skips_left_semester=(
                    None if r is None else rules.skips_left_semester(present, total, r, target)
                ),
                schedule_unknown=r is None,
            )
        )
    out.sort(key=lambda s: (s.name.casefold(), s.course_code))
    return Semester(ProjectionStatus.ESTIMATED, semester_end, out)


# --- Simulate and leave plan (ATT-03, BR-10, BR-12) ------------------------------


@dataclass(frozen=True)
class SimulatedSubject:
    subject_id: uuid.UUID
    course_code: str
    name: str
    classes_missed: int
    before_tenths: int | None
    after: rules.Simulation
    estimated: bool  # depends on estimated classes (D-10)


@dataclass(frozen=True)
class SubjectRef:
    subject_id: uuid.UUID
    course_code: str
    name: str


@dataclass(frozen=True)
class Simulated:
    """ATT-03. `projection_status` says why recovery is unknown when it is."""

    projection_status: ProjectionStatus
    semester_end: date | None
    target_pct: int
    results: list[SimulatedSubject]
    summary: rules.PlanSummary
    unaffected: list[SubjectRef]


def _counts(att: Attendance | None) -> tuple[int, int]:
    return (att.present, att.total) if att is not None else (0, 0)


def _invalid(field: str, reason: str, message: str) -> AppError:
    return AppError("VALIDATION_ERROR", 422, message, {field: reason})


def _simulated(
    proj: _Projection,
    target: int,
    affected: list[tuple[Subject, Attendance | None, int, bool]],
    others: list[Subject],
) -> Simulated:
    results: list[SimulatedSubject] = []
    for subject, att, k, uses_estimates in affected:
        present, total = _counts(att)
        r = proj.remaining(subject.course_code)
        if r is not None and k > r:
            r = None  # cannot happen within one projection; never fail a read on it
        after = rules.simulate(present, total, k, target, remaining=r)
        results.append(
            SimulatedSubject(
                subject_id=subject.id,
                course_code=subject.course_code,
                name=subject.name,
                classes_missed=k,
                before_tenths=rules.display_tenths(present, total),
                after=after,
                estimated=uses_estimates or after.recovery_possible is not None,
            )
        )
    results.sort(key=lambda s: (_STATUS_ORDER[s.after.status], s.name.casefold(), s.course_code))
    unaffected = sorted(
        (SubjectRef(s.id, s.course_code, s.name) for s in others),
        key=lambda s: (s.name.casefold(), s.course_code),
    )
    return Simulated(
        projection_status=proj.status,
        semester_end=proj.term.ends_on if proj.term is not None else None,
        target_pct=target,
        results=results,
        summary=rules.summarize(r.after for r in results),
        unaffected=unaffected,
    )


async def simulate_subject(
    db: AsyncSession, user_id: uuid.UUID, subject_id: uuid.UUID, count: int
) -> Simulated:
    """ATT-03 / BR-10: skip a subject's next `count` classes."""
    link = await _link(db, user_id)
    rows = await _subjects(db, user_id)
    chosen = next(((s, a) for s, a in rows if s.id == subject_id), None)
    if chosen is None:
        raise AppError("NOT_FOUND", 404, "Not found.")
    subject, att = chosen
    proj = await _project(db, link, clock.now_ist(), until=None)
    r = proj.remaining(subject.course_code)
    if r is not None and count > r:
        raise _invalid(
            "count", "more_than_remaining", f"Only about {r} classes are left this semester."
        )
    target = await _target(db, user_id)
    return _simulated(
        proj, target, [(subject, att, count, False)], [s for s, _ in rows if s is not subject]
    )


async def simulate_range(
    db: AsyncSession, user_id: uuid.UUID, first: date, last: date
) -> Simulated:
    """ATT-03 / BR-12: skip every class from `first` to `last` (IST, inclusive)."""
    link = await _link(db, user_id)
    now = clock.now_ist()
    today = now.date()
    if first < today:
        raise _invalid("from", "in_past", "Pick dates from today on.")
    if last < first:
        raise _invalid("to", "before_from", "The last day can't be before the first.")
    if (last - first).days + 1 > MAX_PLAN_DAYS:
        raise _invalid("to", "range_too_long", f"Pick at most {MAX_PLAN_DAYS} days.")
    proj = await _project(db, link, now, until=last)
    if proj.term is not None and last > proj.term.ends_on:
        raise _invalid("to", "after_semester_end", "Pick dates within the semester.")

    missed: dict[str, int] = {}
    estimated: set[str] = set()
    for c in proj.classes:
        if first <= c.day <= last:
            missed[c.label] = missed.get(c.label, 0) + 1
            if c.estimated:
                estimated.add(c.label)
    affected = []
    others = []
    for subject, att in await _subjects(db, user_id):
        k = missed.get(subject.course_code, 0)
        if k > 0:
            affected.append((subject, att, k, subject.course_code in estimated))
        else:
            others.append(subject)
    return _simulated(proj, await _target(db, user_id), affected, others)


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

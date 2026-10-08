"""The sync pipeline (ARCHITECTURE §8.2 steps 3-8; SRS ERP-03, ERP-05, SYNC-04, SYNC-05, 6.3).

1. Read the link, the stored student reference (A-33) and the current terms.
2. Fetch through the credential provider (ERP-11): the attendance summary
   first, through `ErpClient.with_student_refresh`, then the calendar months
   (`months_to_fetch`, A-36) one at a time with the reference it returned (A-48).
3. Validate (SRS 6.3 rules 2, 3 and 5) before opening a transaction.
4. One transaction: rule 4 against the previous sync, then subjects,
   attendance, calendar, holidays, the day's snapshot and `erp_links`. A rule 4
   rejection commits only the anomaly columns (REL-03).
5. After commit, the alert-state diff (BOT-15); P6-05 sends the alerts.

Reads, ERP calls and the write use separate short transactions, so no database
transaction stays open while the ERP answers. This is the only service that
imports `erp/` (ARCHITECTURE §4). Nothing here logs a username, auid, ERP id,
course code, attendance value, hash or ciphertext (CLAUDE.md hard rule 6).
"""

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import cast

import structlog
from sqlalchemy import Table, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.attendance import rules
from app.attendance.rules import Status
from app.core import clock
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
from app.erp.client import ErpClient
from app.erp.credentials import CredentialProvider, ErpAccount
from app.erp.errors import (
    ErpAccountInUse,
    ErpDataInvalid,
    ErpNotFound,
    ErpSessionExpired,
    ErpStudentNotFound,
)
from app.erp.models import CalendarMonth, ClassEntry, StudentDetails, SubjectAttendance
from app.erp.models import Holiday as ErpHoliday
from app.services import audit

log = structlog.get_logger()

Month = tuple[int, int]  # (year, month)

CLASS_HORIZON = timedelta(days=7)  # the ERP publishes classes about a week ahead
PATTERN_WINDOW = timedelta(days=14)  # BR-08: calendar rows this recent are refreshed (A-48)
MAX_SUBJECTS = 30  # SRS 6.3 rule 3
MAX_TOTAL = 1000  # SRS 6.3 rule 2
MAX_TOTAL_DROP = 5  # SRS 6.3 rule 4
ANOMALY_ACCEPTED_AT = 3  # the third identical rejected sync in a row is accepted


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
    """Parsed ERP responses, not yet validated."""

    student: StudentDetails = field(repr=False)
    attendance: list[SubjectAttendance] = field(repr=False)
    # Class entries from the class months only; holidays from every month fetched.
    classes: list[ClassEntry] = field(default_factory=list, repr=False)
    holidays: list[ErpHoliday] = field(default_factory=list, repr=False)


@dataclass(frozen=True)
class ClassBlock:
    """One class (BR-07): an active entry, unique on (time_table_id, day)."""

    day: date
    time_table_id: int
    label: str  # trimmed course code
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class SyncData:
    """Validated data, ready to write (SRS 6.3 rules 2, 3 and 5)."""

    subjects: list[SubjectAttendance] = field(repr=False)
    classes: list[ClassBlock] = field(repr=False)
    holidays: dict[date, str] = field(repr=False)


@dataclass(frozen=True)
class AlertTransition:
    """A subject whose status moved into BELOW or EDGE (BOT-15)."""

    subject_id: uuid.UUID
    status: Status


@dataclass(frozen=True)
class SyncResult:
    """`synced_at` is the time alerts show (BOT-18); P6-05 enqueues `alerts`."""

    synced_at: datetime
    alerts: list[AlertTransition]


# --- Pure steps ---------------------------------------------------------------------


def _shift(month: Month, n: int) -> Month:
    year, index = divmod(month[0] * 12 + month[1] - 1 + n, 12)
    return year, index + 1


def months_to_fetch(today: date, term_end: date | None) -> tuple[list[Month], list[Month]]:
    """The calendar months a sync fetches (ARCHITECTURE §8.2 step 4, A-36).

    Class months: the previous month (pattern history), the current month, and
    the next month when the next 7 days reach it. Holiday-only months: every
    later month up to the current term's `ends_on`, none without a current term.
    """
    current = (today.year, today.month)
    ahead = today + CLASS_HORIZON
    class_months = [_shift(current, -1), current]
    if (ahead.year, ahead.month) != current:
        class_months.append(_shift(current, 1))

    holiday_months: list[Month] = []
    if term_end is not None:
        last = (term_end.year, term_end.month)
        month = _shift(class_months[-1], 1)
        while month <= last:
            holiday_months.append(month)
            month = _shift(month, 1)
    return class_months, holiday_months


def _invalid(endpoint: str, rule: int, reason: str) -> ErpDataInvalid:
    """Reasons name the rule only, never a value (rule 6)."""
    log.warning("erp_data_invalid", endpoint=endpoint, rule=rule)
    return ErpDataInvalid(endpoint, reason)


def validate(fetched: Fetched) -> SyncData:
    """SRS 6.3 rules 2, 3 and 5, and BR-07 counting. Raises `ErpDataInvalid`."""
    subjects = fetched.attendance
    if not 1 <= len(subjects) <= MAX_SUBJECTS:
        raise _invalid("attendance_summary", 3, f"subject count not within 1-{MAX_SUBJECTS}")
    codes = {s.course_code for s in subjects}
    if "" in codes or len(codes) != len(subjects):
        # Subjects are keyed by course code (A-48).
        raise _invalid("attendance_summary", 3, "empty or duplicate course code")
    if any(not 0 <= s.present <= s.total <= MAX_TOTAL for s in subjects):
        raise _invalid("attendance_summary", 2, "present or total out of range")

    blocks: dict[tuple[int, date], ClassBlock] = {}
    for entry in fetched.classes:
        if not entry.active:
            continue
        if entry.start_time >= entry.end_time:
            raise _invalid("calendar_month", 5, "class does not end after it starts")
        key = (entry.time_table_id, entry.date_of_class)
        if key not in blocks:  # duplicates count once (BR-07)
            blocks[key] = ClassBlock(
                day=entry.date_of_class,
                time_table_id=entry.time_table_id,
                label=entry.course_code,
                starts_at=datetime.combine(entry.date_of_class, entry.start_time, clock.IST),
                ends_at=datetime.combine(entry.date_of_class, entry.end_time, clock.IST),
            )

    holidays: dict[date, str] = {}
    for holiday in fetched.holidays:
        holidays.setdefault(holiday.day, holiday.name)
    return SyncData(subjects=subjects, classes=list(blocks.values()), holidays=holidays)


def anomalous(previous: dict[str, int], subjects: Sequence[SubjectAttendance]) -> bool:
    """SRS 6.3 rule 4: subject count outside ±50% of the previous sync's, or any
    subject's `T` down by more than 5. `previous` maps course code to `T`."""
    if not previous:
        return False
    old, new = len(previous), len(subjects)
    if not old <= 2 * new <= 3 * old:
        return True
    return any(
        previous[s.course_code] - s.total > MAX_TOTAL_DROP
        for s in subjects
        if s.course_code in previous
    )


def anomaly_hash(subjects: Sequence[SubjectAttendance]) -> str:
    """SHA-256 of the sorted (course_code, P, T) list. Never logged."""
    rows = sorted([s.course_code, s.present, s.total] for s in subjects)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


# --- Pipeline -----------------------------------------------------------------------


def _reference(link: ErpLink | None) -> StudentDetails | None:
    if link is None or link.semester_no is None:
        return None
    return StudentDetails(id=int(link.erp_student_id), current_sem=link.semester_no)


async def _term_ends(db: AsyncSession, today: date) -> dict[int, date]:
    """`ends_on` of each semester's current term (OPS-07); the latest start wins."""
    rows = await db.execute(
        select(AcademicTerm.semester_no, AcademicTerm.ends_on)
        .where(AcademicTerm.starts_on <= today, AcademicTerm.ends_on >= today)
        .order_by(AcademicTerm.starts_on)
    )
    return {semester: ends_on for semester, ends_on in rows.tuples()}


async def link(
    sessions: async_sessionmaker[AsyncSession],
    creds: CredentialProvider,
    client: ErpClient,
    user_id: uuid.UUID,
    new: NewLink,
) -> SyncResult:
    """The first sync of a link or refresh. On any error nothing but the rule 4
    anomaly columns is written (A-21, SRS 6.3)."""
    started = clock.now()
    today = clock.today_ist(started)
    async with sessions() as db:
        existing = await db.get(ErpLink, user_id)
        same_account = existing is not None and existing.erp_user_id == str(new.erp_user_id)
        stored = _reference(existing) if same_account else None
        await _check_account_free(db, user_id, new.erp_user_id)
        term_ends = await _term_ends(db, today)

    account = ErpAccount(user_id, new.erp_username, new.ciphertext)
    fetched = await _fetch(creds, client, account, stored, today, term_ends)
    data = validate(fetched)

    rejected = False
    try:
        async with sessions.begin() as db:
            await _check_account_free(db, user_id, new.erp_user_id)
            row = await db.get(ErpLink, user_id, with_for_update=True)
            # Rule 4 compares with the previous sync of the same ERP account only.
            previous = row if row is not None and row.erp_user_id == str(new.erp_user_id) else None
            rejected = await _check_anomaly(db, user_id, previous, data, fetched.student)
            if not rejected:
                if row is None:
                    row = ErpLink(user_id=user_id)
                    db.add(row)
                row.erp_username = new.erp_username
                row.erp_user_id = str(new.erp_user_id)
                row.secret_ciphertext = new.ciphertext
                row.status = "active"
                await _write(db, user_id, row, data, fetched.student, started)
                action = audit.Action.ERP_REFRESH if new.refresh else audit.Action.ERP_LINK
                audit.add(db, action, user_id, None)
    except IntegrityError as exc:
        in_use = "uq_erp_links_erp_user_id" in str(exc.orig)
        if not in_use:
            raise
    else:
        if rejected:
            raise ErpDataInvalid("attendance_summary", "anomaly against the previous sync")
        log.info("erp_linked", refresh=new.refresh, **_counts(data))
        return await _finish(sessions, user_id, started)
    # Raised outside the except block: the IntegrityError text holds the ERP id.
    raise ErpAccountInUse("ERP account linked to another user")


async def sync(
    sessions: async_sessionmaker[AsyncSession],
    creds: CredentialProvider,
    client: ErpClient,
    user_id: uuid.UUID,
) -> SyncResult:
    """A sync of an existing link (SYNC-04, SYNC-05)."""
    started = clock.now()
    today = clock.today_ist(started)
    async with sessions() as db:
        existing = await db.get(ErpLink, user_id)
        if existing is None:
            # Unlinked after the job was queued; the api refuses new ones (ERP_NOT_LINKED).
            raise ErpSessionExpired("no ERP link")
        account = ErpAccount(user_id, existing.erp_username, existing.secret_ciphertext)
        stored = _reference(existing)
        term_ends = await _term_ends(db, today)

    fetched = await _fetch(creds, client, account, stored, today, term_ends)
    data = validate(fetched)

    async with sessions.begin() as db:
        row = await db.get(ErpLink, user_id, with_for_update=True)
        if row is None:
            # Unlinked while the ERP answered (SRS §7): write nothing.
            raise ErpSessionExpired("no ERP link")
        rejected = await _check_anomaly(db, user_id, row, data, fetched.student)
        if not rejected:
            await _write(db, user_id, row, data, fetched.student, started)
    if rejected:
        raise ErpDataInvalid("attendance_summary", "anomaly against the previous sync")
    log.info("erp_synced", **_counts(data))
    return await _finish(sessions, user_id, started)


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
    today: date,
    term_ends: dict[int, date],
) -> Fetched:
    """Every response a sync needs, through the credential provider (ERP-11).

    The attendance summary goes first, through the student-reference refresh
    (A-33); the calendar months then reuse the reference it returned, whose
    semester also picks the current term (A-48). The login username is the
    auid (ERP-CONTRACT §2).
    """

    async def fetch(token: str) -> Fetched:
        async def attendance(student: StudentDetails) -> list[SubjectAttendance]:
            return await client.get_attendance(token, student.id, student.current_sem)

        rows, student = await client.with_student_refresh(
            token, account.erp_username, stored, attendance
        )
        class_months, holiday_months = months_to_fetch(today, term_ends.get(student.current_sem))
        months = await _calendar(client, token, student.id, [*class_months, *holiday_months])
        return Fetched(
            student=student,
            attendance=rows,
            # Class entries in holiday-only months are ignored (ARCHITECTURE §8.2).
            classes=[c for m in months[: len(class_months)] for c in m.classes],
            holidays=[h for m in months for h in m.holidays],
        )

    return await creds.call(account, fetch)


async def _calendar(
    client: ErpClient, token: str, student_id: int, months: list[Month]
) -> list[CalendarMonth]:
    """The months one at a time, so the ERP never sees more requests in flight
    than there are ERP jobs (SYNC-07, A-48)."""
    parsed: list[CalendarMonth] = []
    for year, month in months:
        try:
            parsed.append(await client.get_calendar_month(token, student_id, year, month))
        except ErpNotFound as exc:
            endpoint = exc.endpoint
            break
    else:
        return parsed
    # The attendance call has just confirmed this reference (A-48). Raised
    # outside the except block, like every mapped ERP error.
    log.warning("erp_student_not_found", endpoint=endpoint)
    raise ErpStudentNotFound(endpoint, 404)


async def _check_anomaly(
    db: AsyncSession,
    user_id: uuid.UUID,
    row: ErpLink | None,
    data: SyncData,
    student: StudentDetails,
) -> bool:
    """SRS 6.3 rule 4 against the stored data. True if the sync is rejected; the
    anomaly columns on `row` are then the only change. `row` is None when there
    is no previous sync of this ERP account."""
    if row is None or row.semester_no is None or student.current_sem > row.semester_no:
        return False
    previous = await db.execute(
        select(Subject.course_code, Attendance.total)
        .join(Attendance, Attendance.subject_id == Subject.id)
        .where(Subject.user_id == user_id)
    )
    totals = {code: total for code, total in previous.tuples()}
    if not anomalous(totals, data.subjects):
        return False

    digest = anomaly_hash(data.subjects)
    count = row.anomaly_count + 1 if row.anomaly_hash == digest else 1
    if count >= ANOMALY_ACCEPTED_AT:
        log.warning("erp_anomaly_accepted_as_correction", count=count)
        return False
    row.anomaly_hash = digest
    row.anomaly_count = count
    log.warning("erp_data_invalid", endpoint="attendance_summary", rule=4, count=count)
    return True


async def _write(
    db: AsyncSession,
    user_id: uuid.UUID,
    row: ErpLink,
    data: SyncData,
    student: StudentDetails,
    started: float,
) -> None:
    """ARCHITECTURE §8.2 step 7, inside the caller's transaction (SYNC-04).

    Calendar entries from 14 days ago (the BR-08 pattern window) and holidays
    from today (IST) are replaced; earlier days only gain rows that are
    missing, so older history stays as it was stored (A-48).
    """
    synced_at = datetime.fromtimestamp(started, UTC)
    today = clock.today_ist(started)
    row.erp_student_id = str(student.id)
    row.semester_no = student.current_sem
    row.last_ok_at = synced_at
    row.anomaly_hash = None
    row.anomaly_count = 0

    # The Core table: an ORM-enabled multi-row insert can't return rows here.
    table = cast(Table, Subject.__table__)
    subjects = insert(table).values(
        [
            {
                "user_id": user_id,
                "course_code": s.course_code,
                "name": s.course_name,
                "semester_no": student.current_sem,
            }
            for s in data.subjects
        ]
    )
    upserted = await db.execute(
        subjects.on_conflict_do_update(
            index_elements=[table.c.user_id, table.c.course_code],
            set_={"name": subjects.excluded.name, "semester_no": subjects.excluded.semester_no},
        ).returning(table.c.course_code, table.c.id)
    )
    subject_ids = {code: id_ for code, id_ in upserted.tuples()}
    await db.execute(
        delete(Subject).where(
            Subject.user_id == user_id, Subject.course_code.not_in(list(subject_ids))
        )
    )

    attendance = insert(Attendance).values(
        [
            {
                "subject_id": subject_ids[s.course_code],
                "present": s.present,
                "total": s.total,
                "synced_at": synced_at,
            }
            for s in data.subjects
        ]
    )
    await db.execute(
        attendance.on_conflict_do_update(
            index_elements=[Attendance.subject_id],
            set_={
                "present": attendance.excluded.present,
                "total": attendance.excluded.total,
                "synced_at": attendance.excluded.synced_at,
            },
        )
    )

    await db.execute(
        delete(CalendarEntry).where(
            CalendarEntry.user_id == user_id, CalendarEntry.day >= today - PATTERN_WINDOW
        )
    )
    if data.classes:
        await db.execute(
            insert(CalendarEntry)
            .values(
                [
                    {
                        "user_id": user_id,
                        "day": block.day,
                        "subject_id": subject_ids.get(block.label),
                        "erp_time_table_id": str(block.time_table_id),
                        "label": block.label,
                        "starts_at": block.starts_at,
                        "ends_at": block.ends_at,
                    }
                    for block in data.classes
                ]
            )
            .on_conflict_do_nothing(
                index_elements=[
                    CalendarEntry.user_id,
                    CalendarEntry.day,
                    CalendarEntry.erp_time_table_id,
                ]
            )
        )
    # Stored blocks that matched no subject before may match one now (SRS 6.3 rule 5).
    await db.execute(
        update(CalendarEntry)
        .where(
            CalendarEntry.user_id == user_id,
            CalendarEntry.subject_id.is_(None),
            Subject.user_id == user_id,
            Subject.course_code == CalendarEntry.label,
        )
        .values(subject_id=Subject.id)
    )

    await db.execute(delete(Holiday).where(Holiday.user_id == user_id, Holiday.day >= today))
    if data.holidays:
        await db.execute(
            insert(Holiday)
            .values(
                [
                    {"user_id": user_id, "day": day, "name": name}
                    for day, name in data.holidays.items()
                ]
            )
            .on_conflict_do_nothing(index_elements=[Holiday.user_id, Holiday.day])
        )

    totals = [
        {"course_code": s.course_code, "present": s.present, "total": s.total}
        for s in sorted(data.subjects, key=lambda s: s.course_code)
    ]
    snapshot = insert(AttendanceSnapshot).values(user_id=user_id, day=today, totals=totals)
    await db.execute(
        snapshot.on_conflict_do_update(
            index_elements=[AttendanceSnapshot.user_id, AttendanceSnapshot.day],
            set_={"totals": snapshot.excluded.totals},
        )
    )


async def _finish(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, started: float
) -> SyncResult:
    """ARCHITECTURE §8.2 step 8, after commit: statuses against `alert_state` (BOT-15).

    `alert_state` follows the status, so a subject alerts again only after it
    leaves BELOW or EDGE and comes back.
    """
    alerts: list[AlertTransition] = []
    async with sessions.begin() as db:
        target = await db.scalar(select(User.target_pct).where(User.id == user_id))
        rows = await db.execute(
            select(Subject, Attendance.present, Attendance.total)
            .join(Attendance, Attendance.subject_id == Subject.id)
            .where(Subject.user_id == user_id)
            .with_for_update(of=Subject)
        )
        for subject, present, total in rows.tuples():
            if target is None:
                break  # the account was deleted meanwhile
            current = rules.status(present, total, target)
            previous = Status(subject.alert_state)
            if rules.enters_alert(previous, current):
                alerts.append(AlertTransition(subject.id, current))
            if current != previous:
                subject.alert_state = current.value
    return SyncResult(synced_at=datetime.fromtimestamp(started, UTC), alerts=alerts)


def _counts(data: SyncData) -> dict[str, int]:
    """Row counts for logs; unmatched blocks feed `/admin/health` (ARCHITECTURE §15)."""
    codes = {s.course_code for s in data.subjects}
    return {
        "subjects": len(data.subjects),
        "classes": len(data.classes),
        "unmatched_blocks": sum(1 for b in data.classes if b.label not in codes),
        "holidays": len(data.holidays),
    }

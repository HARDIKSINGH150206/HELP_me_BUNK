"""Calendar reads (SRS ATT-04, BR-11, OPS-06; UI-UX §4.4, §4.5; A-54).

Only stored, published class blocks and holidays: estimated classes (D-10)
are never shown as calendar entries. Safe-to-skip marks come from
`app.attendance.rules` (CLAUDE.md hard rule 3).
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attendance import rules
from app.core import clock
from app.core.errors import AppError
from app.db.models import (
    Attendance,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    TermHoliday,
    User,
)
from app.services import terms

MAX_RANGE_DAYS: Final = 31
HOLIDAY: Final = "Holiday"  # shown when the ERP gives no name


@dataclass(frozen=True)
class Block:
    starts_at: datetime  # IST
    ends_at: datetime  # IST
    course_code: str
    subject_id: uuid.UUID | None  # None when the block matches no subject
    name: str | None


@dataclass(frozen=True)
class TodayBlock:
    block: Block
    safe_to_skip: bool | None  # BR-11; None for a block that matches no subject
    subject_status: rules.Status | None


@dataclass(frozen=True)
class Today:
    day: date
    holiday: str | None  # the holiday's name when today is an ERP or term holiday
    classes: list[TodayBlock]


@dataclass(frozen=True)
class DayOff:
    day: date
    name: str


@dataclass(frozen=True)
class Range:
    first: date
    last: date
    classes: list[Block]
    holidays: list[DayOff]


async def _link(db: AsyncSession, user_id: uuid.UUID) -> ErpLink:
    link = await db.get(ErpLink, user_id)
    if link is None:
        raise AppError("ERP_NOT_LINKED", 409, "Link your ERP account first.")
    return link


async def _holidays(db: AsyncSession, link: ErpLink, first: date, last: date) -> dict[date, str]:
    """ERP holidays and the current term's holidays in [first, last] (OPS-06)."""
    out: dict[date, str] = {}
    if link.semester_no is not None:
        term = await terms.current_term(db, link.semester_no, clock.today_ist())
        if term is not None:
            rows = await db.execute(
                select(TermHoliday.day, TermHoliday.name).where(
                    TermHoliday.term_id == term.id,
                    TermHoliday.day >= first,
                    TermHoliday.day <= last,
                )
            )
            # Not out.update(...): a Result has .keys(), so update() would treat it as a mapping.
            for day, name in rows.tuples():
                out[day] = name
    erp = await db.execute(
        select(Holiday.day, Holiday.name).where(
            Holiday.user_id == link.user_id, Holiday.day >= first, Holiday.day <= last
        )
    )
    for day, erp_name in erp.tuples():
        out[day] = erp_name or out.get(day) or HOLIDAY
    return out


async def _blocks(db: AsyncSession, user_id: uuid.UUID, first: date, last: date) -> list[Block]:
    rows = await db.execute(
        select(CalendarEntry, Subject.name)
        .outerjoin(Subject, Subject.id == CalendarEntry.subject_id)
        .where(
            CalendarEntry.user_id == user_id,
            CalendarEntry.day >= first,
            CalendarEntry.day <= last,
        )
        .order_by(CalendarEntry.starts_at, CalendarEntry.label)
    )
    return [
        Block(
            starts_at=entry.starts_at.astimezone(clock.IST),
            ends_at=entry.ends_at.astimezone(clock.IST),
            course_code=entry.label,
            subject_id=entry.subject_id,
            name=name,
        )
        for entry, name in rows.tuples()
    ]


async def today(db: AsyncSession, user_id: uuid.UUID) -> Today:
    """ATT-04: today's classes in time order with cumulative safe-to-skip marks (BR-11).

    Every class today is marked, including ones that have started: the ERP may
    not have counted them yet (A-54). A term holiday counts as a holiday (OPS-06).
    """
    link = await _link(db, user_id)
    day = clock.today_ist()
    holiday = (await _holidays(db, link, day, day)).get(day)
    if holiday is not None:
        return Today(day, holiday, [])

    blocks = await _blocks(db, user_id, day, day)
    target = await db.scalar(select(User.target_pct).where(User.id == user_id))
    target = rules.DEFAULT_TARGET if target is None else target
    counts = {
        subject_id: (present, total)
        for subject_id, present, total in (
            await db.execute(
                select(Attendance.subject_id, Attendance.present, Attendance.total)
                .join(Subject, Subject.id == Attendance.subject_id)
                .where(Subject.user_id == user_id)
            )
        ).tuples()
    }
    per_subject: dict[uuid.UUID, int] = {}
    for block in blocks:
        if block.subject_id is not None:
            per_subject[block.subject_id] = per_subject.get(block.subject_id, 0) + 1
    marks = {
        subject_id: rules.today_marks(*counts.get(subject_id, (0, 0)), n, target)
        for subject_id, n in per_subject.items()
    }

    seen: dict[uuid.UUID, int] = {}
    out: list[TodayBlock] = []
    for block in blocks:
        if block.subject_id is None:
            out.append(TodayBlock(block, None, None))
            continue
        i = seen.get(block.subject_id, 0)
        seen[block.subject_id] = i + 1
        present, total = counts.get(block.subject_id, (0, 0))
        out.append(
            TodayBlock(
                block,
                safe_to_skip=marks[block.subject_id][i],
                subject_status=rules.status(present, total, target),
            )
        )
    return Today(day, None, out)


async def between(db: AsyncSession, user_id: uuid.UUID, first: date, last: date) -> Range:
    """Published classes and holidays from `first` to `last` (IST, inclusive)."""
    if last < first:
        raise AppError(
            "VALIDATION_ERROR",
            422,
            "The last day can't be before the first.",
            {"to": "before_from"},
        )
    if (last - first).days + 1 > MAX_RANGE_DAYS:
        raise AppError(
            "VALIDATION_ERROR",
            422,
            f"Pick at most {MAX_RANGE_DAYS} days.",
            {"to": "range_too_long"},
        )
    link = await _link(db, user_id)
    holidays = await _holidays(db, link, first, last)
    blocks = [
        b for b in await _blocks(db, user_id, first, last) if b.starts_at.date() not in holidays
    ]
    return Range(
        first=first,
        last=last,
        classes=blocks,
        holidays=[DayOff(day, name) for day, name in sorted(holidays.items())],
    )

"""Remaining-classes estimate (SRS BR-08, D-10, A-36, A-52).

The ERP publishes classes only about a week ahead, so the classes left this
semester are the published ones plus an estimate from the weekly timetable.
Pure functions on plain dates, times and labels: no I/O, standard library
only (ARCHITECTURE §4). Every date and time here is local IST (BR-14).

Classes are keyed by their trimmed course code (`label`), as the ERP calendar
names them; the caller maps labels to subjects.

Terms:
- **L**, the last published class day: the latest day of any class block.
- **Weekly pattern:** for each weekday, the (start time, label) pairs of the
  most recent date of that weekday that had classes and was not a holiday,
  among days from 14 days ago through L. The latest week wins, so a timetable
  change applies from the next sync.
- **Future classes:** published blocks starting after now, up to the term's
  last working day; then, for each day after L (from today, counting only
  classes that start after now) up to that day, the pattern's classes for its
  weekday. Holidays (ERP and term) add nothing.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, time, timedelta
from enum import StrEnum
from typing import Final

PATTERN_WINDOW_DAYS: Final = 14
MIN_HISTORY_DAYS: Final = 7


class ProjectionStatus(StrEnum):
    """SRS ATT-02."""

    ESTIMATED = "ESTIMATED"
    TERM_NOT_SET = "TERM_NOT_SET"
    NOT_ENOUGH_TIMETABLE_DATA = "NOT_ENOUGH_TIMETABLE_DATA"


@dataclass(frozen=True, slots=True)
class ClassBlock:
    """One stored class block (BR-07): its day, IST start time and trimmed course code."""

    day: date
    start: time
    label: str


@dataclass(frozen=True, slots=True)
class FutureClass:
    """A class still to come this term. `estimated` when it comes from the weekly pattern."""

    day: date
    start: time
    label: str
    estimated: bool


Pattern = Mapping[int, tuple[tuple[time, str], ...]]  # weekday (0 = Monday) -> classes


def _term_blocks(blocks: Iterable[ClassBlock], term_start: date) -> list[ClassBlock]:
    # Classes before the term began belong to another semester's timetable (A-52).
    return [b for b in blocks if b.day >= term_start]


def has_enough_history(blocks: Iterable[ClassBlock], today: date, term_start: date) -> bool:
    """BR-08: class history must span at least 7 days.

    Counted from the earliest class of this term in the last 14 days to today.
    """
    window_start = today - timedelta(days=PATTERN_WINDOW_DAYS)
    past = [b.day for b in _term_blocks(blocks, term_start) if window_start <= b.day <= today]
    return bool(past) and (today - min(past)).days >= MIN_HISTORY_DAYS


def weekly_pattern(
    blocks: Iterable[ClassBlock], today: date, term_start: date, holidays: frozenset[date]
) -> dict[int, tuple[tuple[time, str], ...]]:
    """BR-08: per weekday, the classes of its most recent non-holiday day with classes."""
    window_start = today - timedelta(days=PATTERN_WINDOW_DAYS)
    by_day: dict[date, set[tuple[time, str]]] = {}
    for block in _term_blocks(blocks, term_start):
        if block.day >= window_start and block.day not in holidays:
            by_day.setdefault(block.day, set()).add((block.start, block.label))
    latest: dict[int, date] = {}
    for day in by_day:
        weekday = day.weekday()
        if weekday not in latest or day > latest[weekday]:
            latest[weekday] = day
    return {weekday: tuple(sorted(by_day[day])) for weekday, day in latest.items()}


def future_classes(
    blocks: Iterable[ClassBlock],
    today: date,
    now: time,
    term_start: date,
    term_end: date,
    holidays: frozenset[date],
) -> list[FutureClass]:
    """Every class left this term, in time order (BR-08). Used for R and the leave plan (BR-12).

    `holidays` holds the ERP holidays and the term's holidays together.
    """
    term_blocks = _term_blocks(blocks, term_start)
    if not term_blocks:
        return []
    last_published = max(b.day for b in term_blocks)

    def upcoming(day: date, start: time) -> bool:
        return day > today or (day == today and start > now)

    out = [
        FutureClass(b.day, b.start, b.label, estimated=False)
        for b in term_blocks
        if upcoming(b.day, b.start) and b.day <= term_end and b.day not in holidays
    ]
    pattern = weekly_pattern(term_blocks, today, term_start, holidays)
    day = max(last_published + timedelta(days=1), today)
    while day <= term_end:
        if day not in holidays:
            out.extend(
                FutureClass(day, start, label, estimated=True)
                for start, label in pattern.get(day.weekday(), ())
                if upcoming(day, start)
            )
        day += timedelta(days=1)
    out.sort(key=lambda c: (c.day, c.start, c.label))
    return out


def remaining_by_label(classes: Iterable[FutureClass]) -> Counter[str]:
    """R per course code: the number of classes left this term (BR-08)."""
    return Counter(c.label for c in classes)


def schedule_known(label: str, classes: Iterable[FutureClass], pattern: Pattern) -> bool:
    """BR-08: a subject's schedule is unknown when it has no published classes still to
    come and no classes in the weekly pattern."""
    in_pattern = any(label == lbl for day in pattern.values() for _start, lbl in day)
    return in_pattern or any(c.label == label and not c.estimated for c in classes)

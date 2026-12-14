"""Day and date-range words the bot understands (SRS BOT-07, BOT-08; UI-UX §6.2).

Pure functions over an injected `today` (IST), so they are table-tested and the
free-text parser (P6-04) can reuse them.
"""

import re
from datetime import date, timedelta

WEEKDAYS = {
    name: i
    for i, names in enumerate(
        (
            ("mon", "monday"),
            ("tue", "tues", "tuesday"),
            ("wed", "wednesday"),
            ("thu", "thur", "thurs", "thursday"),
            ("fri", "friday"),
            ("sat", "saturday"),
            ("sun", "sunday"),
        )
    )
    for name in names
}
_DD_MM = re.compile(r"^(\d{1,2})[-/.](\d{1,2})$")
_RANGE = re.compile(r"^\s*(\S+)\s*(?:to|till|until|-|\u2013)\s*(\S+)\s*$", re.IGNORECASE)


def _dd_mm(day: int, month: int, today: date) -> date | None:
    """`dd-mm` in this year, or next year if that date has passed."""
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        if candidate >= today:
            return candidate
    return None


def parse_day(word: str, today: date) -> date | None:
    """`today`, `tomorrow`/`tmrw`, a weekday (its next occurrence, today included) or
    `dd-mm`. None if the word is none of these."""
    w = word.strip().casefold()
    if w in ("today", "tdy"):
        return today
    if w in ("tomorrow", "tmrw", "tmr", "tom"):
        return today + timedelta(days=1)
    if w in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS[w] - today.weekday()) % 7)
    m = _DD_MM.match(w)
    if m:
        return _dd_mm(int(m.group(1)), int(m.group(2)), today)
    return None


def parse_range(text: str, today: date) -> tuple[date, date] | None:
    """`10-10 to 12-10` (UI-UX §6.2 "Pick dates"), or a single day."""
    m = _RANGE.match(text)
    if m:
        first, last = parse_day(m.group(1), today), parse_day(m.group(2), today)
        if first is not None and last is not None:
            if last < first:  # "28-12 to 02-01" wraps into the next year
                last = _dd_mm(last.day, last.month, first) or last
            return first, last
    single = parse_day(text, today)
    return (single, single) if single is not None else None


PLAN_PRESETS = {
    "today": "Today",
    "tomorrow": "Tomorrow",
    "next3": "Next 3 days",
    "week": "This week",
}


def preset_range(preset: str, today: date) -> tuple[date, date] | None:
    """The `/plan` buttons (BOT-08; A-61): today; tomorrow; today and the next two
    days; today to Sunday."""
    if preset == "today":
        return today, today
    if preset == "tomorrow":
        return today + timedelta(days=1), today + timedelta(days=1)
    if preset == "next3":
        return today, today + timedelta(days=2)
    if preset == "week":
        return today, today + timedelta(days=6 - today.weekday())
    return None

"""Day words, date ranges and subject matching for /bunk and /plan (BOT-07, BOT-08; A-61)."""

import uuid
from datetime import date

import pytest

from app.bot.dates import parse_day, parse_range, preset_range
from app.bot.subjects import SubjectChoice, match
from app.services.bot_plan import parse_bunk_data

MON = date(2026, 10, 5)


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("today", MON),
        ("Tomorrow", date(2026, 10, 6)),
        ("tmrw", date(2026, 10, 6)),
        ("mon", MON),  # a weekday includes today
        ("wed", date(2026, 10, 7)),
        ("Sunday", date(2026, 10, 11)),
        ("12-10", date(2026, 10, 12)),
        ("12/10", date(2026, 10, 12)),
        ("4-10", date(2027, 10, 4)),  # passed this year: next year
        ("31-02", None),
        ("someday", None),
        ("", None),
    ],
)
def test_parse_day(word: str, expected: date | None) -> None:  # BOT-07
    assert parse_day(word, MON) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10-10 to 12-10", (date(2026, 10, 10), date(2026, 10, 12))),
        ("10-10 - 12-10", (date(2026, 10, 10), date(2026, 10, 12))),
        ("tomorrow till fri", (date(2026, 10, 6), date(2026, 10, 9))),
        ("28-12 to 2-1", (date(2026, 12, 28), date(2027, 1, 2))),
        ("10-10", (date(2026, 10, 10), date(2026, 10, 10))),
        ("10-10 to never", None),
        ("hello", None),
    ],
)
def test_parse_range(text: str, expected: tuple[date, date] | None) -> None:  # BOT-08
    assert parse_range(text, MON) == expected


@pytest.mark.parametrize(
    ("preset", "expected"),
    [
        ("today", (MON, MON)),
        ("tomorrow", (date(2026, 10, 6), date(2026, 10, 6))),
        ("next3", (MON, date(2026, 10, 7))),
        ("week", (MON, date(2026, 10, 11))),
        ("nope", None),
    ],
)
def test_plan_presets(preset: str, expected: tuple[date, date] | None) -> None:  # BOT-08
    assert preset_range(preset, MON) == expected


def test_week_on_a_sunday_is_just_sunday() -> None:  # BOT-08
    sun = date(2026, 10, 11)
    assert preset_range("week", sun) == (sun, sun)


SUBJECTS = [
    SubjectChoice(uuid.uuid4(), "CS501", "Operating Systems", "OS"),
    SubjectChoice(uuid.uuid4(), "CS503", "Computer Networks", "CN"),
    SubjectChoice(uuid.uuid4(), "CS504", "Compiler Design", "CD"),
    SubjectChoice(uuid.uuid4(), "MA101", "Maths", "Maths"),
]


@pytest.mark.parametrize(
    ("query", "codes"),
    [
        ("os", ["CS501"]),
        ("CS503", ["CS503"]),
        ("operating systems", ["CS501"]),
        ("comp", ["CS503", "CS504"]),  # ambiguous
        ("compiler", ["CS504"]),
        ("networks", ["CS503"]),  # contained
        ("ma", ["MA101"]),
        ("xyz", []),
        ("", []),
    ],
)
def test_match_subjects(query: str, codes: list[str]) -> None:  # BOT-07
    assert [s.course_code for s in match(query, SUBJECTS)] == codes


def test_bunk_callback_data_round_trips() -> None:  # BOT-07: fits Telegram's 64 bytes
    sid = uuid.uuid4()
    for data, expected in (
        (f"bk:{sid.hex}", (sid, None)),
        (f"bk:{sid.hex}:20261007", (sid, date(2026, 10, 7))),
    ):
        assert len(data.encode()) <= 64
        assert parse_bunk_data(data) == expected
    for bad in ("bk:", "bk:nothex", f"bk:{sid.hex}:2026", "pl:week", f"bk:{sid.hex}:20261399"):
        assert parse_bunk_data(bad) is None

"""Contract tests: the ERP parsers against every mock-ERP fixture (ARCHITECTURE §17).

The fixtures are synthetic (A-43), built by tools/mock-erp/fixtures/generate.py
from docs/ERP-CONTRACT.md. Shape is all the parsers check; `invalid-data` must
parse here and is rejected later by sync validation (SRS 6.3 rule 2, P4-06).
"""

import re
from datetime import date, time
from pathlib import Path

import pytest

from app.erp.errors import ErpSchemaChanged
from app.erp.models import CalendarMonth, ClassEntry
from app.erp.parsers import (
    parse_attendance,
    parse_calendar_month,
    parse_login,
    parse_student_details,
)

FIXTURES = Path(__file__).resolve().parents[4] / "tools" / "mock-erp" / "fixtures"
SCENARIOS = sorted(p.name for p in FIXTURES.iterdir() if p.is_dir() and p.name != "__pycache__")
CALENDAR_FILE = re.compile(r"calendar-month-(\d{4})-(\d{2})\.json")
FIXED_FILES = {"authenticate.json", "student-details.json", "attendance-summary.json"}


def _read(scenario: str, name: str) -> bytes:
    return (FIXTURES / scenario / name).read_bytes()


def _calendar_files(scenario: str) -> list[tuple[str, int, int]]:
    out = []
    for path in sorted((FIXTURES / scenario).glob("calendar-month-*.json")):
        m = CALENDAR_FILE.fullmatch(path.name)
        assert m, path.name
        out.append((path.name, int(m[1]), int(m[2])))
    return out


def _months(scenario: str) -> list[CalendarMonth]:
    return [parse_calendar_month(_read(scenario, f), y, m) for f, y, m in _calendar_files(scenario)]


def _classes(scenario: str) -> list[ClassEntry]:
    return [c for month in _months(scenario) for c in month.classes]


def test_every_contract_scenario_has_fixtures() -> None:  # ERP-CONTRACT §5
    assert SCENARIOS == sorted(
        [
            "normal",
            "below-75",
            "labs",
            "holiday-week",
            "new-semester",
            "zero-classes",
            "changed-shape",
            "invalid-data",
        ]
    )


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_fixture_file_has_a_parser(scenario: str) -> None:  # ERP-CONTRACT §5
    names = {p.name for p in (FIXTURES / scenario).glob("*.json")}
    calendars = {n for n in names if CALENDAR_FILE.fullmatch(n)}
    assert names - calendars == FIXED_FILES
    assert calendars


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_login_and_student_details_parse(scenario: str) -> None:  # SRS 6.3 rule 1
    login = parse_login(_read(scenario, "authenticate.json"))
    assert login.token
    assert login.user_id > 0
    student = parse_student_details(_read(scenario, "student-details.json"))
    assert student.id > 0
    assert student.current_sem == (6 if scenario == "new-semester" else 5)


@pytest.mark.parametrize("scenario", [s for s in SCENARIOS if s != "changed-shape"])
def test_attendance_summary_parses(scenario: str) -> None:  # SRS 6.3 rule 1
    subjects = parse_attendance(_read(scenario, "attendance-summary.json"))
    assert subjects
    for s in subjects:
        assert s.course_code == s.course_code.strip()
        assert s.course_name


def test_changed_shape_attendance_is_schema_changed() -> None:  # SRS 6.3 rule 1, SYNC-05
    with pytest.raises(ErpSchemaChanged) as info:
        parse_attendance(_read("changed-shape", "attendance-summary.json"))
    assert info.value.code == "ERP_SCHEMA_CHANGED"
    assert "data.details.0.present: missing" in info.value.problems


def test_invalid_data_still_has_a_valid_shape() -> None:  # SRS 6.3 rules 1-2
    subjects = {
        s.course_code: s for s in parse_attendance(_read("invalid-data", "attendance-summary.json"))
    }
    # Rejected by sync validation (P4-06), not by the parser.
    assert (subjects["BCS503"].present, subjects["BCS503"].total) == (19, 18)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_calendar_months_parse(scenario: str) -> None:  # SRS 6.3 rules 1, 5
    for month in _months(scenario):
        for c in month.classes:
            assert (c.date_of_class.year, c.date_of_class.month) == (month.year, month.month)
            assert c.course_code == c.course_code.strip()
        for h in month.holidays:
            assert (h.day.year, h.day.month) == (month.year, month.month)


def test_course_codes_are_trimmed() -> None:  # ERP-CONTRACT §3.3, §3.6
    raw = _read("normal", "attendance-summary.json")
    assert b'"BCS502 "' in raw  # the fixture keeps the ERP's padding
    codes = {s.course_code for s in parse_attendance(raw)}
    assert "BCS502" in codes
    assert "BCS502" in {c.course_code for c in _classes("normal")}


def test_normal_attendance_values() -> None:  # SRS 6.3 rule 1
    subjects = {
        s.course_code: (s.present, s.total)
        for s in parse_attendance(_read("normal", "attendance-summary.json"))
    }
    assert subjects == {
        "BCS501": (20, 23),
        "BCS502": (11, 13),
        "BCS503": (15, 18),
        "BCSL504": (5, 5),
        "BCS515C": (15, 18),
        "BRMK557": (13, 15),
    }


def test_holidays_are_dated_by_day_index() -> None:  # ERP-CONTRACT §3.6
    holidays = {h.day: h.name for m in _months("normal") for h in m.holidays}
    assert holidays == {
        date(2026, 10, 2): "Gandhi Jayanti",
        date(2026, 11, 1): "Kannada Rajyotsava",
        date(2026, 11, 9): "Deepavali",
        date(2026, 12, 25): "Christmas",
    }


def test_multi_day_holiday_is_listed_on_every_day() -> None:  # ERP-CONTRACT §3.6, §5
    days = {
        h.day for m in _months("holiday-week") for h in m.holidays if h.name == "Dasara Vacation"
    }
    assert days == {date(2026, 10, d) for d in range(19, 25)}


def test_future_months_hold_holidays_only() -> None:  # ERP-CONTRACT §3.6
    months = {(m.year, m.month): m for m in _months("normal")}
    assert months[(2026, 11)].classes == []
    assert months[(2026, 12)].classes == []
    assert max(c.date_of_class for c in _classes("normal")) == date(2026, 10, 10)


def test_inactive_entries_are_kept_for_validation() -> None:  # BR-07
    # The parser keeps `active = false` entries; counting only active ones is SRS 6.3 rule 5.
    inactive = [c for c in _classes("normal") if not c.active]
    assert [(c.date_of_class, c.time_table_id) for c in inactive] == [(date(2026, 9, 15), 22)]


def test_lab_entries_are_kept_as_sent() -> None:  # BR-07
    wed = [c for c in _classes("labs") if c.date_of_class == date(2026, 10, 7)]
    labs = [c for c in wed if c.course_code == "BCSL504"]
    # Three hourly entries of one block plus one exact duplicate: de-duplication is P4-06's job.
    assert len(labs) == 4
    assert {c.time_table_id for c in labs} == {31}
    assert labs[0].start_time == time(9, 0)

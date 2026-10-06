"""ERP parser edge cases the fixtures don't cover (SRS 6.3 rule 1, PRIV-01)."""

import json
from datetime import date
from typing import Any

import pytest

from app.erp.errors import ErpDataInvalid, ErpSchemaChanged
from app.erp.models import ClassEntry
from app.erp.parsers import (
    parse_attendance,
    parse_calendar_month,
    parse_login,
    parse_student_details,
)

# Stands in for a value that must never reach an error message.
SENTINEL = "SENTINEL-VALUE-7731"


def body(data: Any) -> bytes:
    return json.dumps({"data": data, "status": 200, "success": True}).encode()


def subject(**overrides: Any) -> dict[str, Any]:
    return {"course_code": "BCS501", "course_name": "SE", "present": 3, "total": 4, **overrides}


def class_entry(**overrides: Any) -> dict[str, Any]:
    return {
        "course_code": "BCS501 ",
        "date_of_class": "2026-02-02",
        "start_time": "09:00",
        "end_time": "10:00",
        "time_table_id": 11,
        "active": True,
        **overrides,
    }


def february(**days: list[dict[str, Any]]) -> bytes:
    """A 28-day February 2026 with entries on the given days (`d2=[...]`)."""
    return body([days.get(f"d{d}", []) for d in range(1, 29)])


def test_login_reads_token_and_user_id() -> None:  # ERP-CONTRACT §3.1
    login = parse_login(body({"token": "t-1", "userId": 7, "userName": "x", "role": "STUDENT"}))
    assert (login.token, login.user_id) == ("t-1", 7)


def test_unread_fields_are_dropped() -> None:  # PRIV-01
    row = {"id": 9, "current_sem": 3, "mobile": SENTINEL, "auid": SENTINEL, "father_name": SENTINEL}
    student = parse_student_details(body([row]))
    assert student.model_dump() == {"id": 9, "current_sem": 3}
    assert SENTINEL not in repr(student)


@pytest.mark.parametrize("rows", [0, 2])
def test_student_details_needs_exactly_one_row(rows: int) -> None:  # ERP-CONTRACT §3.2
    with pytest.raises(ErpDataInvalid) as info:
        parse_student_details(body([{"id": n, "current_sem": 5} for n in range(rows)]))
    assert info.value.code == "ERP_DATA_INVALID"


@pytest.mark.parametrize(
    ("raw", "problem"),
    [
        (b"<html>Bad gateway</html>", "<root>: json_invalid"),
        (b'{"status": 200, "success": true}', "data: missing"),
        (body(None), "data: model_type"),
        (body({"details": [subject(present="3")]}), "data.details.0.present: int_type"),
        (body({"details": [subject(total=4.0)]}), "data.details.0.total: int_type"),
        (body({"details": [subject(present=True)]}), "data.details.0.present: int_type"),
        (body({"details": [subject(course_code=None)]}), "data.details.0.course_code: string_type"),
        (body({"details": [subject(course_name=7)]}), "data.details.0.course_name: string_type"),
    ],
)
def test_attendance_shape_errors(raw: bytes, problem: str) -> None:  # SRS 6.3 rule 1
    with pytest.raises(ErpSchemaChanged) as info:
        parse_attendance(raw)
    assert info.value.code == "ERP_SCHEMA_CHANGED"
    assert info.value.endpoint == "attendance_summary"
    assert problem in info.value.problems


def test_errors_never_carry_response_values() -> None:  # CLAUDE.md rule 6
    with pytest.raises(ErpSchemaChanged) as info:
        parse_attendance(body({"details": [subject(present=SENTINEL, course_code=SENTINEL[:0])]}))
    exc = info.value
    assert SENTINEL not in str(exc)
    assert SENTINEL not in repr(exc.problems)
    # The Pydantic error holds the input; it must not ride along as the cause or context.
    assert exc.__cause__ is None
    assert exc.__context__ is None


def test_problem_list_is_capped() -> None:  # SRS 6.3 rule 1
    rows = [subject(present="x") for _ in range(20)]
    with pytest.raises(ErpSchemaChanged) as info:
        parse_attendance(body({"details": rows}))
    assert len(info.value.problems) == 5


def test_calendar_classifies_and_dates_entries() -> None:  # ERP-CONTRACT §3.6
    month = parse_calendar_month(
        february(
            d2=[class_entry(), class_entry(time_table_id=12, active=False)],
            d3=[
                {"holiday_name": "Founders' Day", "from_date": "2026-02-02T18:30:00", "leave_id": 4}
            ],
        ),
        2026,
        2,
    )
    assert [(c.course_code, c.time_table_id, c.active) for c in month.classes] == [
        ("BCS501", 11, True),
        ("BCS501", 12, False),
    ]
    assert [(h.day, h.name) for h in month.holidays] == [(date(2026, 2, 3), "Founders' Day")]


def test_null_holiday_name_is_a_class() -> None:  # ERP-CONTRACT §3.6
    month = parse_calendar_month(february(d2=[class_entry(holiday_name=None)]), 2026, 2)
    assert len(month.classes) == 1
    assert month.holidays == []


def test_calendar_drops_staff_fields() -> None:  # PRIV-01
    entry = class_entry(employee_name=SENTINEL, emp_ids=SENTINEL, roomcode="A1")
    month = parse_calendar_month(february(d2=[entry]), 2026, 2)
    assert set(ClassEntry.model_fields) == set(month.classes[0].model_dump())
    assert SENTINEL not in repr(month)


@pytest.mark.parametrize("days", [27, 29, 31])
def test_calendar_needs_one_element_per_day(days: int) -> None:  # ERP-CONTRACT §3.6
    with pytest.raises(ErpSchemaChanged) as info:
        parse_calendar_month(body([[] for _ in range(days)]), 2026, 2)
    assert info.value.problems == [f"data: {days} days, expected 28"]


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        (class_entry(active=1), "data.1.0.class.active: bool_type"),
        (
            class_entry(date_of_class="02/02/2026"),
            "data.1.0.class.date_of_class: date_parsing",
        ),
        (class_entry(start_time="9am"), "data.1.0.class.start_time: time_parsing"),
        (class_entry(time_table_id="11"), "data.1.0.class.time_table_id: int_type"),
        ({"holiday_name": 5}, "data.1.0.holiday.holiday_name: string_type"),
        ({"course_code": "BCS501"}, "data.1.0.class.date_of_class: missing"),
    ],
)
def test_calendar_shape_errors(entry: dict[str, Any], problem: str) -> None:  # SRS 6.3 rule 1
    with pytest.raises(ErpSchemaChanged) as info:
        parse_calendar_month(february(d2=[entry]), 2026, 2)
    assert info.value.endpoint == "calendar_month"
    assert problem in info.value.problems

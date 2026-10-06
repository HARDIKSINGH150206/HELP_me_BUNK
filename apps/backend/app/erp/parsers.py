"""Parse raw ERP response bodies into the models in `models.py` (SRS 6.3 rule 1).

Each parser takes the body as bytes and either returns models holding only
the "read" fields or raises `ErpSchemaChanged`. Business rules (P ≤ T, subject
counts, anomaly checks, calendar counting) are validated later in the sync
pipeline (SRS 6.3 rules 2-5); the one exception is the student-details row
count, which the contract defines as a data error (ERP-CONTRACT §3.2).

Failures are reported by field location and error type only, never by value,
and the Pydantic error is not chained, so no response value can reach a log or
Sentry through the exception (CLAUDE.md hard rule 6).
"""

import calendar
from datetime import date

import structlog
from pydantic import BaseModel, ValidationError

from app.erp.errors import ErpDataInvalid, ErpSchemaChanged
from app.erp.models import (
    AttendanceSummary,
    CalendarDays,
    CalendarMonth,
    ClassEntry,
    Envelope,
    Holiday,
    Login,
    StudentDetails,
    SubjectAttendance,
)

log = structlog.get_logger()

MAX_PROBLEMS = 5


def _validate[M: BaseModel](model: type[M], raw: bytes, endpoint: str) -> M:
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False, include_input=False)
        problems = [f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['type']}" for e in errors]
    # Raised outside the except block so the ValidationError (which holds input
    # values) is not attached as __context__.
    problems = problems[:MAX_PROBLEMS]
    log.warning("erp_schema_changed", endpoint=endpoint, problems=problems)
    raise ErpSchemaChanged(endpoint, problems)


def parse_login(raw: bytes) -> Login:
    """§3.1: the token and the ERP user id."""
    return _validate(Envelope[Login], raw, "login").data


def parse_student_details(raw: bytes) -> StudentDetails:
    """§3.2: the student id and current semester. Exactly one row, or ERP_DATA_INVALID."""
    rows = _validate(Envelope[list[StudentDetails]], raw, "student_details").data
    if len(rows) != 1:
        log.warning("erp_data_invalid", endpoint="student_details", rows=len(rows))
        raise ErpDataInvalid("student_details", f"expected 1 row, got {len(rows)}")
    return rows[0]


def parse_attendance(raw: bytes) -> list[SubjectAttendance]:
    """§3.3: one row per subject, course codes trimmed."""
    return _validate(Envelope[AttendanceSummary], raw, "attendance_summary").data.details


def parse_calendar_month(raw: bytes, year: int, month: int) -> CalendarMonth:
    """§3.6: class entries as sent, and holidays dated by the day they are listed under."""
    endpoint = "calendar_month"
    days = _validate(Envelope[CalendarDays], raw, endpoint).data
    expected = calendar.monthrange(year, month)[1]
    if len(days) != expected:
        # Day i + 1 is read from index i, so a wrong length makes every date unreliable.
        problems = [f"data: {len(days)} days, expected {expected}"]
        log.warning("erp_schema_changed", endpoint=endpoint, problems=problems)
        raise ErpSchemaChanged(endpoint, problems)

    classes: list[ClassEntry] = []
    holidays: list[Holiday] = []
    for index, entries in enumerate(days):
        for entry in entries:
            if isinstance(entry, ClassEntry):
                classes.append(entry)
            else:
                day = date(year, month, index + 1)
                holidays.append(Holiday(day=day, name=entry.holiday_name))
    return CalendarMonth(year=year, month=month, classes=classes, holidays=holidays)

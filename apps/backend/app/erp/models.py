"""Pydantic models of the ERP responses we read (docs/ERP-CONTRACT.md §3).

Only fields the contract marks "read" are declared. Every other field,
including all personal data, is dropped on parse (`extra="ignore"`) and never
kept (PRIV-01). Declared fields are strict: a string where an int belongs, an
int where a bool belongs, or a missing field is a shape change (SRS 6.3
rule 1). Validate from raw JSON bytes (`model_validate_json`) so ISO dates
and `HH:MM` times are accepted in strict mode.
"""

from datetime import date, time
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Discriminator, Field, Tag


class ErpModel(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)


# The ERP pads some course codes with trailing spaces ("BCS502 "); subjects
# and calendar entries are matched on the trimmed code (ERP-CONTRACT §3.6).
CourseCode = Annotated[str, AfterValidator(str.strip)]


class Envelope[T](ErpModel):
    """Every response wraps its payload as `{data, status, success}`; only `data` is read."""

    data: T


# §3.1 Login
class Login(ErpModel):
    token: str
    user_id: int = Field(alias="userId")


# §3.2 Student details
class StudentDetails(ErpModel):
    id: int
    current_sem: int


# §3.3 Attendance summary
class SubjectAttendance(ErpModel):
    course_code: CourseCode
    course_name: str
    present: int
    total: int


class AttendanceSummary(ErpModel):
    details: list[SubjectAttendance]


# §3.6 Calendar month
class ClassEntry(ErpModel):
    course_code: CourseCode
    date_of_class: date
    start_time: time  # IST; the ERP sends no time zone
    end_time: time
    time_table_id: int
    active: bool


class HolidayEntry(ErpModel):
    holiday_name: str


def _entry_kind(value: Any) -> str:
    """A holiday if it has `holiday_name`; otherwise a class (ERP-CONTRACT §3.6)."""
    if isinstance(value, dict) and value.get("holiday_name") is not None:
        return "holiday"
    return "class"


CalendarEntry = Annotated[
    Annotated[ClassEntry, Tag("class")] | Annotated[HolidayEntry, Tag("holiday")],
    Discriminator(_entry_kind),
]

# `data[i]` holds the entries for day i + 1 of the month.
CalendarDays = list[list[CalendarEntry]]


class Holiday(ErpModel):
    """A holiday, dated by the day it is listed under (`from_date` is not read)."""

    day: date
    name: str


class CalendarMonth(ErpModel):
    """One parsed month: class entries as sent (not yet de-duplicated) and dated holidays."""

    year: int
    month: int
    classes: list[ClassEntry]
    holidays: list[Holiday]

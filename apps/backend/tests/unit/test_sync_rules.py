"""Pure steps of the sync pipeline: the month window, validation and rule 4.

SRS 6.3 rules 2-5, BR-07, ARCHITECTURE §8.2 step 4, A-36 and A-48. No I/O.
"""

from datetime import date, datetime, time

import pytest

from app.core.clock import IST
from app.erp.errors import ErpDataInvalid
from app.erp.models import ClassEntry, Holiday, StudentDetails, SubjectAttendance
from app.services.sync import Fetched, anomalous, anomaly_hash, months_to_fetch, validate

STUDENT = StudentDetails(id=1, current_sem=5)


def subject(code: str = "BCS501", present: int = 20, total: int = 23) -> SubjectAttendance:
    return SubjectAttendance(course_code=code, course_name="Subject", present=present, total=total)


def entry(
    day: int = 5,
    tt: int = 1,
    code: str = "BCS501",
    start: time = time(9, 0),
    end: time = time(10, 0),
    active: bool = True,
) -> ClassEntry:
    return ClassEntry(
        course_code=code,
        date_of_class=date(2026, 10, day),
        start_time=start,
        end_time=end,
        time_table_id=tt,
        active=active,
    )


def fetched(
    subjects: list[SubjectAttendance] | None = None,
    classes: list[ClassEntry] | None = None,
    holidays: list[Holiday] | None = None,
) -> Fetched:
    return Fetched(
        student=STUDENT,
        attendance=[subject()] if subjects is None else subjects,
        classes=classes or [],
        holidays=holidays or [],
    )


# --- Month window (ARCHITECTURE §8.2 step 4, A-36) --------------------------------------


@pytest.mark.parametrize(
    ("today", "class_months"),
    [
        (date(2026, 10, 5), [(2026, 9), (2026, 10)]),
        (date(2026, 10, 24), [(2026, 9), (2026, 10)]),  # +7 days is 31 Oct
        (date(2026, 10, 25), [(2026, 9), (2026, 10), (2026, 11)]),  # +7 days is 1 Nov
        (date(2026, 12, 28), [(2026, 11), (2026, 12), (2027, 1)]),
        (date(2027, 1, 3), [(2026, 12), (2027, 1)]),
    ],
)
def test_class_months_are_previous_current_and_next_within_7_days(
    today: date, class_months: list[tuple[int, int]]
) -> None:  # A-36
    assert months_to_fetch(today, None) == (class_months, [])


def test_no_current_term_fetches_no_holiday_only_months() -> None:  # ARCHITECTURE §8.2 step 4
    assert months_to_fetch(date(2026, 10, 5), None)[1] == []


def test_holiday_only_months_run_to_the_term_end() -> None:  # ARCHITECTURE §8.2 step 4
    assert months_to_fetch(date(2026, 10, 5), date(2027, 1, 15)) == (
        [(2026, 9), (2026, 10)],
        [(2026, 11), (2026, 12), (2027, 1)],
    )


def test_term_ending_within_the_class_months_adds_none() -> None:  # ARCHITECTURE §8.2 step 4
    assert months_to_fetch(date(2026, 10, 26), date(2026, 11, 20))[1] == []
    assert months_to_fetch(date(2026, 10, 5), date(2026, 10, 30))[1] == []


def test_a_full_year_term_is_bounded() -> None:  # SRS 6.2: a term is at most 366 days
    classes, holidays = months_to_fetch(date(2026, 8, 1), date(2027, 8, 1))
    assert classes == [(2026, 7), (2026, 8)]
    assert holidays[0] == (2026, 9) and holidays[-1] == (2027, 8) and len(holidays) == 12


# --- Rules 2 and 3 ------------------------------------------------------------------


@pytest.mark.parametrize(("present", "total"), [(0, 0), (5, 5), (0, 1000), (1000, 1000)])
def test_counts_in_range_pass(present: int, total: int) -> None:  # SRS 6.3 rule 2
    assert validate(fetched([subject(present=present, total=total)])).subjects


@pytest.mark.parametrize(("present", "total"), [(19, 18), (0, 1001), (-1, 3)])
def test_counts_out_of_range_are_data_invalid(present: int, total: int) -> None:  # SRS 6.3 rule 2
    with pytest.raises(ErpDataInvalid):
        validate(fetched([subject(present=present, total=total)]))


@pytest.mark.parametrize("count", [0, 31])
def test_subject_count_outside_1_to_30_is_data_invalid(count: int) -> None:  # SRS 6.3 rule 3
    with pytest.raises(ErpDataInvalid):
        validate(fetched([subject(f"C{n}") for n in range(count)]))


def test_30_subjects_pass() -> None:  # SRS 6.3 rule 3
    assert len(validate(fetched([subject(f"C{n}") for n in range(30)])).subjects) == 30


@pytest.mark.parametrize("codes", [["BCS501", "BCS501 "], ["  "]])
def test_duplicate_or_empty_course_codes_are_data_invalid(codes: list[str]) -> None:  # A-48
    with pytest.raises(ErpDataInvalid):
        validate(fetched([subject(code) for code in codes]))


# --- Rule 5 and BR-07 ---------------------------------------------------------------


def test_class_that_does_not_end_after_it_starts_is_data_invalid() -> None:  # SRS 6.3 rule 5
    with pytest.raises(ErpDataInvalid):
        validate(fetched(classes=[entry(start=time(10, 0), end=time(10, 0))]))


def test_inactive_classes_are_dropped_unchecked() -> None:  # SRS 6.3 rule 5, BR-07
    bad_but_inactive = entry(tt=2, start=time(11, 0), end=time(10, 0), active=False)
    data = validate(fetched(classes=[entry(), bad_but_inactive]))
    assert [b.time_table_id for b in data.classes] == [1]


def test_one_class_per_time_table_id_and_day() -> None:  # BR-07
    data = validate(fetched(classes=[entry(), entry(), entry(day=6), entry(tt=2)]))
    assert sorted((b.time_table_id, b.day.day) for b in data.classes) == [(1, 5), (1, 6), (2, 5)]


def test_class_times_are_ist_and_codes_trimmed() -> None:  # ERP-CONTRACT §3.6
    [block] = validate(fetched(classes=[entry(code="BCS502 ")])).classes
    assert block.label == "BCS502"
    assert block.starts_at == datetime(2026, 10, 5, 9, 0, tzinfo=IST)
    assert block.starts_at.utcoffset() is not None
    assert block.ends_at == datetime(2026, 10, 5, 10, 0, tzinfo=IST)


def test_holidays_one_per_day_first_name_wins() -> None:  # ERP-CONTRACT §3.6
    day = date(2026, 10, 2)
    holidays = [Holiday(day=day, name="First"), Holiday(day=day, name="Second")]
    assert validate(fetched(holidays=holidays)).holidays == {day: "First"}


# --- Rule 4 -------------------------------------------------------------------------


def test_no_previous_data_is_never_anomalous() -> None:  # SRS 6.3 rule 4
    assert not anomalous({}, [subject()])


@pytest.mark.parametrize(
    ("old", "new", "flagged"),
    [(6, 3, False), (6, 2, True), (6, 9, False), (6, 10, True), (5, 3, False), (5, 2, True)],
)
def test_subject_count_within_50_percent(old: int, new: int, flagged: bool) -> None:  # rule 4
    previous = {f"C{n}": 10 for n in range(old)}
    assert anomalous(previous, [subject(f"C{n}", 5, 10) for n in range(new)]) is flagged


@pytest.mark.parametrize(("drop", "flagged"), [(5, False), (6, True), (-3, False)])
def test_total_may_drop_by_at_most_5(drop: int, flagged: bool) -> None:  # SRS 6.3 rule 4
    previous = {"A": 20, "B": 20}
    rows = [subject("A", 0, 20 - drop), subject("B", 0, 20)]
    assert anomalous(previous, rows) is flagged


def test_new_subjects_are_not_compared_by_total() -> None:  # SRS 6.3 rule 4
    assert not anomalous({"A": 20, "B": 20}, [subject("A", 0, 20), subject("C", 0, 0)])


def test_anomaly_hash_ignores_row_order_and_covers_counts() -> None:  # SRS 6.3 rule 4
    a, b = subject("A", 1, 2), subject("B", 3, 4)
    assert anomaly_hash([a, b]) == anomaly_hash([b, a])
    assert anomaly_hash([a, b]) != anomaly_hash([a, subject("B", 3, 5)])
    assert len(anomaly_hash([a])) == 64


# --- Logging (rule 6) ---------------------------------------------------------------


def test_rejections_log_no_values(capsys: pytest.CaptureFixture[str]) -> None:  # SEC-04
    with pytest.raises(ErpDataInvalid) as info:
        validate(fetched([subject("SECRETCODE", 777, 666)]))
    out = capsys.readouterr().out
    assert "erp_data_invalid" in out
    for value in ("SECRETCODE", "777", "666"):
        assert value not in out
        assert value not in str(info.value)

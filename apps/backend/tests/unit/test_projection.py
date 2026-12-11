"""Remaining-classes estimate (SRS BR-08, D-10; A-36, A-52)."""

from datetime import date, time, timedelta

from app.attendance.projection import (
    ClassBlock,
    FutureClass,
    future_classes,
    has_enough_history,
    remaining_by_label,
    schedule_known,
    weekly_pattern,
)

# Monday 5 Oct 2026, 09:30 IST.
TODAY = date(2026, 10, 5)
NOW = time(9, 30)
TERM_START = date(2026, 8, 1)
NO_HOLIDAYS: frozenset[date] = frozenset()

# Weekly timetable: Mon OS 09:00 + DBMS 11:00, Wed OS 09:00, Fri CN 10:00.
TIMETABLE = {0: [(time(9), "OS"), (time(11), "DBMS")], 2: [(time(9), "OS")], 4: [(time(10), "CN")]}


def week_blocks(
    first: date, last: date, timetable: dict[int, list[tuple[time, str]]] | None = None
) -> list[ClassBlock]:
    table = TIMETABLE if timetable is None else timetable
    out: list[ClassBlock] = []
    day = first
    while day <= last:
        out.extend(ClassBlock(day, start, label) for start, label in table.get(day.weekday(), []))
        day += timedelta(days=1)
    return out


# Published: 14 days of history plus this week (through Fri 9 Oct).
PUBLISHED = week_blocks(TODAY - timedelta(days=14), date(2026, 10, 9))


def project(
    blocks: list[ClassBlock] = PUBLISHED,
    *,
    today: date = TODAY,
    now: time = NOW,
    term_end: date,
    holidays: frozenset[date] = NO_HOLIDAYS,
) -> list[FutureClass]:
    return future_classes(blocks, today, now, TERM_START, term_end, holidays)


# --- Published and estimated classes ---------------------------------------------


def test_published_classes_count_only_after_now() -> None:  # BR-08
    classes = project(term_end=date(2026, 10, 9))
    # Today: OS 09:00 has started (not counted), DBMS 11:00 is still to come.
    assert [(c.day, c.label) for c in classes] == [
        (TODAY, "DBMS"),
        (date(2026, 10, 7), "OS"),
        (date(2026, 10, 9), "CN"),
    ]
    assert not any(c.estimated for c in classes)


def test_estimate_starts_the_day_after_the_last_published_day() -> None:  # BR-08, D-10
    classes = project(term_end=date(2026, 10, 16))
    estimated = [(c.day, c.label) for c in classes if c.estimated]
    assert estimated == [
        (date(2026, 10, 12), "OS"),
        (date(2026, 10, 12), "DBMS"),
        (date(2026, 10, 14), "OS"),
        (date(2026, 10, 16), "CN"),
    ]
    assert remaining_by_label(classes) == {"OS": 3, "DBMS": 2, "CN": 2}


def test_published_classes_after_the_term_end_do_not_count() -> None:  # BR-08, OPS-07
    classes = project(term_end=date(2026, 10, 7))
    assert remaining_by_label(classes) == {"DBMS": 1, "OS": 1}


def test_month_boundary_uses_next_months_published_days() -> None:  # BR-08 (P5-01)
    # Today Wed 28 Oct; the ERP has published through Tue 3 Nov, across the month end.
    today = date(2026, 10, 28)
    blocks = week_blocks(today - timedelta(days=14), date(2026, 11, 3))
    classes = project(blocks, today=today, now=time(8), term_end=date(2026, 11, 9))
    published = [(c.day, c.label) for c in classes if not c.estimated]
    estimated = [(c.day, c.label) for c in classes if c.estimated]
    assert published == [
        (date(2026, 10, 28), "OS"),
        (date(2026, 10, 30), "CN"),
        (date(2026, 11, 2), "OS"),
        (date(2026, 11, 2), "DBMS"),
    ]
    # The estimate starts on Wed 4 Nov, the day after the last published day.
    assert estimated == [
        (date(2026, 11, 4), "OS"),
        (date(2026, 11, 6), "CN"),
        (date(2026, 11, 9), "OS"),
        (date(2026, 11, 9), "DBMS"),
    ]


def test_estimate_counts_today_when_nothing_is_published_ahead() -> None:  # BR-08
    # The last published class was Fri 2 Oct: today (Mon) is estimated from the pattern.
    history = week_blocks(TODAY - timedelta(days=14), date(2026, 10, 2))
    classes = project(history, term_end=TODAY)
    assert [(c.label, c.estimated) for c in classes] == [("DBMS", True)]  # OS 09:00 has started


# --- Holidays ---------------------------------------------------------------------


def test_erp_and_term_holidays_add_no_classes() -> None:  # BR-08, OPS-06 (P5-01 holiday skip)
    erp_holiday = date(2026, 10, 7)  # published Wednesday
    term_holiday = date(2026, 10, 12)  # estimated Monday
    classes = project(term_end=date(2026, 10, 16), holidays=frozenset({erp_holiday, term_holiday}))
    days = {c.day for c in classes}
    assert erp_holiday not in days
    assert term_holiday not in days
    assert remaining_by_label(classes) == {"OS": 1, "DBMS": 1, "CN": 2}


def test_pattern_skips_holiday_days() -> None:  # BR-08
    # Last Wednesday (30 Sep) was a holiday with a special class; the Wednesday before wins.
    blocks = [b for b in PUBLISHED if b.day != date(2026, 9, 30)]
    blocks.append(ClassBlock(date(2026, 9, 30), time(14), "LAB"))
    pattern = weekly_pattern(blocks, TODAY, TERM_START, frozenset({date(2026, 9, 30)}))
    assert pattern[2] == ((time(9), "OS"),)


# --- Timetable changes ------------------------------------------------------------


def test_latest_week_wins_per_weekday() -> None:  # BR-08 (P5-01 timetable change)
    # From Fri 2 Oct, Friday's CN moves to 14:00 and a DBMS class is added.
    old = week_blocks(TODAY - timedelta(days=14), date(2026, 10, 1))
    new = week_blocks(
        date(2026, 10, 2),
        date(2026, 10, 9),
        {**TIMETABLE, 4: [(time(14), "CN"), (time(15), "DBMS")]},
    )
    pattern = weekly_pattern(old + new, TODAY, TERM_START, NO_HOLIDAYS)
    assert pattern[4] == ((time(14), "CN"), (time(15), "DBMS"))
    assert pattern[0] == ((time(9), "OS"), (time(11), "DBMS"))
    classes = project(old + new, term_end=date(2026, 10, 16))
    assert [(c.start, c.label) for c in classes if c.day == date(2026, 10, 16)] == [
        (time(14), "CN"),
        (time(15), "DBMS"),
    ]


def test_pattern_ignores_days_older_than_14_days() -> None:  # BR-08
    blocks = [*PUBLISHED, ClassBlock(TODAY - timedelta(days=15), time(16), "OLD")]
    pattern = weekly_pattern(blocks, TODAY, TERM_START, NO_HOLIDAYS)
    assert all(label != "OLD" for day in pattern.values() for _s, label in day)


def test_last_semesters_classes_are_not_used() -> None:  # BR-08, A-52
    # The term began on Thu 1 Oct; last semester's September timetable is ignored.
    last_sem = week_blocks(date(2026, 9, 21), date(2026, 9, 30), {1: [(time(9), "OLD")]})
    this_sem = week_blocks(date(2026, 10, 1), date(2026, 10, 9))
    pattern = weekly_pattern(last_sem + this_sem, TODAY, date(2026, 10, 1), NO_HOLIDAYS)
    assert 1 not in pattern  # Tuesday had classes only last semester


# --- History check ----------------------------------------------------------------


def test_under_7_days_of_history_is_not_enough() -> None:  # BR-08, ATT-02 (P5-01 short history)
    term_start = TODAY - timedelta(days=5)
    blocks = week_blocks(term_start, date(2026, 10, 9))
    assert not has_enough_history(blocks, TODAY, term_start)


def test_7_days_of_history_is_enough() -> None:  # BR-08
    blocks = [ClassBlock(TODAY - timedelta(days=7), time(9), "OS")]
    assert has_enough_history(blocks, TODAY, TERM_START)
    blocks = [ClassBlock(TODAY - timedelta(days=6), time(9), "OS")]
    assert not has_enough_history(blocks, TODAY, TERM_START)


def test_no_classes_at_all_is_not_enough() -> None:  # BR-08
    assert not has_enough_history([], TODAY, TERM_START)
    future_only = [ClassBlock(TODAY + timedelta(days=2), time(9), "OS")]
    assert not has_enough_history(future_only, TODAY, TERM_START)
    assert project([], term_end=date(2026, 12, 15)) == []


def test_history_before_the_term_start_does_not_count() -> None:  # BR-08, A-52
    blocks = week_blocks(TODAY - timedelta(days=14), date(2026, 10, 9))
    assert has_enough_history(blocks, TODAY, TERM_START)
    assert not has_enough_history(blocks, TODAY, TODAY - timedelta(days=3))


# --- Schedule unknown -------------------------------------------------------------


def test_schedule_unknown_without_published_or_pattern_classes() -> None:  # BR-08
    classes = project(term_end=date(2026, 10, 16))
    pattern = weekly_pattern(PUBLISHED, TODAY, TERM_START, NO_HOLIDAYS)
    assert schedule_known("OS", classes, pattern)
    assert not schedule_known("ELECTIVE", classes, pattern)


def test_schedule_known_from_the_pattern_even_with_nothing_left() -> None:  # BR-08
    # The term ends today after OS 09:00 has started: R = 0 for OS, but its schedule is known.
    pattern = weekly_pattern(PUBLISHED, TODAY, TERM_START, NO_HOLIDAYS)
    classes = project(term_end=TODAY)
    assert remaining_by_label(classes)["OS"] == 0
    assert schedule_known("OS", classes, pattern)

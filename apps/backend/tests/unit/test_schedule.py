import uuid
from datetime import datetime, timedelta

from app.core.clock import IST
from app.services import schedule

MONDAY = datetime(2026, 10, 5, tzinfo=IST)
SUNDAY = datetime(2026, 10, 11, tzinfo=IST)
USER = uuid.UUID("01920000-0000-7000-8000-000000000001")


def due_times(user_id: uuid.UUID, day: datetime, last_active: datetime) -> list[datetime]:
    """Every 5-minute window of the day in which the user is due, by its start."""
    hits = []
    start = day
    while start < day + timedelta(days=1):
        end = start + schedule.WINDOW
        if schedule.due(user_id, last_active, start, end):
            hits.append(start)
        start = end
    return hits


def slot_window(hour: int, user_id: uuid.UUID, day: datetime = MONDAY) -> datetime:
    at = day.replace(hour=hour) + timedelta(minutes=schedule.jitter_minutes(user_id))
    return at - timedelta(minutes=at.minute % 5)


def test_jitter_is_fixed_and_within_the_hour() -> None:  # SYNC-09
    ids = [uuid.uuid4() for _ in range(500)]
    offsets = [schedule.jitter_minutes(user_id) for user_id in ids]
    assert all(0 <= offset <= 59 for offset in offsets)
    assert [schedule.jitter_minutes(user_id) for user_id in ids] == offsets
    assert len(set(offsets)) > 30  # spread over the hour, not one value


def test_active_user_is_due_once_per_slot_monday_to_saturday() -> None:  # SYNC-09
    for day in range(6):
        date = MONDAY + timedelta(days=day)
        expected = [slot_window(hour, USER, date) for hour in schedule.SLOT_HOURS]
        assert due_times(USER, date, last_active=date) == expected


def test_no_scheduled_syncs_on_sunday() -> None:  # SYNC-09
    assert due_times(USER, SUNDAY, last_active=SUNDAY) == []


def test_user_inactive_seven_days_syncs_only_at_19() -> None:  # SYNC-09
    last_active = MONDAY - timedelta(days=7)
    assert due_times(USER, MONDAY, last_active) == [slot_window(19, USER)]


def test_user_active_within_seven_days_keeps_every_slot() -> None:  # SYNC-09
    last_active = MONDAY - timedelta(days=6)
    assert len(due_times(USER, MONDAY, last_active)) == len(schedule.SLOT_HOURS)


def test_user_inactive_thirty_days_never_syncs() -> None:  # SYNC-09
    last_active = MONDAY - timedelta(days=30)
    assert due_times(USER, MONDAY, last_active) == []


def test_window_ends_at_the_run_time_floored_to_five_minutes() -> None:  # SYNC-09
    run = MONDAY.replace(hour=10, minute=5, second=0, microsecond=123_456)
    start, end = schedule.window(run.timestamp())
    assert (start, end) == (MONDAY.replace(hour=10), MONDAY.replace(hour=10, minute=5))
    late = run + timedelta(minutes=2)
    assert schedule.window(late.timestamp()) == (start, end)


def test_slot_on_a_window_edge_falls_in_exactly_one_window() -> None:  # SYNC-09
    at = slot_window(9, USER) + timedelta(minutes=schedule.jitter_minutes(USER) % 5)
    before = (at - schedule.WINDOW, at)
    after = (at, at + schedule.WINDOW)
    assert not schedule.due(USER, MONDAY, *before)
    assert schedule.due(USER, MONDAY, *after)

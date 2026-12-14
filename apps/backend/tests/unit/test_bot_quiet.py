"""Quiet hours, block events and alert copy (SRS BOT-15, BOT-20; UI-UX §6.2; A-64)."""

from datetime import datetime

import pytest

from app.bot import templates as t
from app.bot.models import Update
from app.bot.quiet import release_at
from app.core.clock import IST


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, tzinfo=IST)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (at(5, 7, 0), None),
        (at(5, 12, 0), None),
        (at(5, 21, 59), None),
        (at(5, 22, 0), at(6, 7, 0)),
        (at(5, 23, 30), at(6, 7, 0)),
        (at(6, 0, 15), at(6, 7, 0)),
        (at(6, 6, 59), at(6, 7, 0)),
    ],
)
def test_release_at(now: datetime, expected: datetime | None) -> None:  # BOT-20
    assert release_at(now) == expected


@pytest.mark.parametrize(
    ("status", "blocked"),
    [("kicked", True), ("left", True), ("member", False), ("administrator", None)],
)
def test_block_events(status: str, blocked: bool | None) -> None:  # P6-05
    raw = {
        "update_id": 1,
        "my_chat_member": {
            "chat": {"id": 7, "type": "private"},
            "date": 1,
            "new_chat_member": {"status": status, "user": {"id": 1}},
        },
    }
    update = Update.model_validate(raw)
    assert update.my_chat_member is not None
    assert update.my_chat_member.blocked is blocked


def test_alert_copy_matches_ui_ux() -> None:  # BOT-15, BOT-18, UI-UX §6.2
    assert t.alert_below("OS", "74.3%", 26, 35, 1, 75, "10:30 AM") == (
        "🔴 OS dropped below 75% (74.3%, 26/35).\n"
        "Attend the next 1 OS class to get back above 75%.\n"
        "Updated 10:30 AM."
    )
    assert t.alert_edge("Maths", "76.7%", 23, 30, 75, "10:30 AM") == (
        "🟡 No skips left in Maths (76.7%, 23/30).\n"
        "Missing the next class takes you below 75%.\n"
        "Updated 10:30 AM."
    )
    assert "next 3 OS classes" in t.alert_below("OS", "70.0%", 21, 30, 3, 75, "x")


def test_briefing_copy() -> None:  # BOT-16, UI-UX §6.2
    assert t.briefing("7:12 PM yesterday", "Today · Mon 5 Oct") == (
        "Good morning. Data updated 7:12 PM yesterday.\n\nToday · Mon 5 Oct"
    )

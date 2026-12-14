"""Bot formatting helpers (UI-UX §6.2, §6.3; A-60)."""

from datetime import datetime

from app.bot import templates as t
from app.core.clock import IST
from app.services.bot_replies import stale_line, updated_at


def test_short_names() -> None:  # UI-UX §6.3
    names = t.short_names(
        [
            ("CS501", "Operating Systems"),
            ("CS502", "Database Management Systems"),
            ("MA101", "Maths"),
            ("MA201", "Engineering Mathematics III"),
            ("HS101", "Constitution of India"),
            ("CS590", "Computer Science Lab"),
            ("CS591", "Cloud Security Lab"),  # same acronym as CS590
            ("XX100", "Introductory"),  # one-letter acronym
        ]
    )
    assert names == {
        "CS501": "OS",
        "CS502": "DMS",
        "MA101": "Maths",
        "MA201": "EM-III",
        "HS101": "CI",
        "CS590": "CS590",
        "CS591": "CS591",
        "XX100": "XX100",
    }


def test_pct_and_plural() -> None:  # UI-UX §6.2
    assert t.pct(743) == "74.3%"
    assert t.pct(1000) == "100.0%"
    assert t.pct(None) == "-"
    assert t.plural(1, "class", "classes") == "1 class"
    assert t.plural(3, "class", "classes") == "3 classes"
    assert t.plural(2, "hour") == "2 hours"


def test_times() -> None:  # UI-UX §6.2
    assert t.time_ist(0, 5) == "12:05 AM"
    assert t.time_ist(12, 0) == "12:00 PM"
    assert t.time_ist(19, 12) == "7:12 PM"
    now = datetime(2026, 10, 5, 9, 30, tzinfo=IST)
    assert updated_at(datetime(2026, 10, 5, 8, 30, tzinfo=IST), now) == "8:30 AM"
    assert updated_at(datetime(2026, 10, 4, 19, 12, tzinfo=IST), now) == "7:12 PM yesterday"
    assert updated_at(datetime(2026, 10, 1, 19, 12, tzinfo=IST), now) == "Thu 1 Oct, 7:12 PM"
    assert stale_line(datetime(2026, 10, 5, 2, 0, tzinfo=IST), now).startswith(
        "⚠️ This data is 7 hours old."
    )
    assert "3 days old" in stale_line(datetime(2026, 10, 2, 9, 0, tzinfo=IST), now)


def test_escaping() -> None:  # A-60
    assert t.esc("A&B <lab>") == "A&amp;B &lt;lab&gt;"
    assert "<" not in t.unlinked("https://x.example/?a=<b>")


def test_fixed_copy_has_no_stray_html() -> None:  # A-60: our copy must survive HTML mode
    for text in (
        t.help_text(),
        t.not_understood(),
        t.linked(),
        t.already_linked(),
        t.first_sync_running(),
    ):
        assert "<" not in text and "&" not in text

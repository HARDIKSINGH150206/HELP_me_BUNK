"""Free-text parser, table-driven (SRS BOT-11; UI-UX §6.2; A-63)."""

import uuid
from datetime import date

import pytest

from app.bot.parser import acronym, parse
from app.bot.subjects import SubjectChoice

MON = date(2026, 10, 5)
TUE = date(2026, 10, 6)


def s(code: str, name: str, short: str) -> SubjectChoice:
    return SubjectChoice(uuid.uuid5(uuid.NAMESPACE_DNS, code), code, name, short)


OS = s("CS501", "Operating Systems", "OS")
DBMS = s("CS502", "DBMS", "DBMS")
CN = s("CS503", "Computer Networks", "CN")
CD = s("CS504", "Compiler Design", "CD")
SE = s("CS505", "Software Engineering", "SE")
SEC = s("CS506", "Security Engineering", "CS506")  # same acronym as SE: shown by code
MATHS = s("MA101", "Engineering Mathematics III", "EM-III")
COI = s("HS101", "Constitution of India", "CI")
IT = s("CS507", "Information Technology", "IT")
DSA = s("CS508", "Data Structures and Algorithms", "DSA")
SUBJECTS = [OS, DBMS, CN, CD, SE, SEC, MATHS, COI, IT, DSA]


def test_acronym_ignores_bot11_stopwords() -> None:  # BOT-11
    assert acronym("Data Structures and Algorithms") == "dsa"
    assert acronym("Constitution of India") == "ci"
    assert acronym("The Theory of Computation") == "tc"
    assert acronym("Signals & Systems") == "ss"


@pytest.mark.parametrize(
    ("text", "kind", "subjects", "day"),
    [
        # UI-UX §6.2 example: one block per subject, covering tomorrow.
        ("can I bunk OS and DBMS tomorrow", "bunk", [OS, DBMS], TUE),
        ("bunk os", "bunk", [OS], None),
        ("Can I skip CS503 today?", "bunk", [CN], MON),
        ("miss operating systems on wed", "bunk", [OS], date(2026, 10, 7)),
        ("can i miss computer networks tmrw", "bunk", [CN], TUE),
        ("skip dsa friday", "bunk", [DSA], date(2026, 10, 9)),
        ("bunk constitution of india", "bunk", [COI], None),
        ("skip CI", "bunk", [COI], None),
        ("bunking compiler design 12-10", "bunk", [CD], date(2026, 10, 12)),
        ("BUNK EM-III", "bunk", [MATHS], None),
        ("can I skip it", "bunk", [], None),  # "it" is a word, not the subject IT
        ("bunk IT tomorrow", "bunk", [], TUE),  # 2 letters: also a word (A-63)
        ("bunk information technology", "bunk", [IT], None),
        ("bunk OS, operating systems", "bunk", [OS], None),  # same subject once
    ],
)
def test_bunk(
    text: str, kind: str, subjects: list[SubjectChoice], day: date | None
) -> None:  # BOT-11
    intent = parse(text, SUBJECTS, MON)
    if not subjects and day is not None:
        assert intent.kind == "plan" and intent.span == (day, day)
        return
    assert intent.kind == kind
    assert intent.subjects == subjects
    assert intent.ambiguous == []
    assert intent.day == day


def test_shared_acronym_is_ambiguous() -> None:  # BOT-11, SRS §8 "Two subjects share an acronym"
    intent = parse("can I bunk se tomorrow", SUBJECTS, MON)
    assert intent.kind == "bunk"
    assert intent.subjects == []
    assert intent.ambiguous == [[SE, SEC]]
    assert intent.day == TUE


def test_clear_and_ambiguous_together() -> None:  # BOT-11
    intent = parse("skip os and se", SUBJECTS, MON)
    assert intent.subjects == [OS]
    assert intent.ambiguous == [[SE, SEC]]


@pytest.mark.parametrize(
    ("text", "span"),
    [
        ("can I take leave tomorrow", (TUE, TUE)),
        ("leave from 10-10 to 12-10", (date(2026, 10, 10), date(2026, 10, 12))),
        ("plan 8-10 to 9-10", (date(2026, 10, 8), date(2026, 10, 9))),
        ("plan friday", (date(2026, 10, 9), date(2026, 10, 9))),
        ("10-10 to 12-10", (date(2026, 10, 10), date(2026, 10, 12))),  # "Pick dates" reply
        ("tomorrow till fri", (TUE, date(2026, 10, 9))),
        ("12-10", (date(2026, 10, 12), date(2026, 10, 12))),
    ],
)
def test_plans(text: str, span: tuple[date, date]) -> None:  # BOT-11, BOT-08
    intent = parse(text, SUBJECTS, MON)
    assert intent.kind == "plan"
    assert intent.span == span


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("status", "status"),
        ("what's my attendance", "status"),
        ("Attendance pls", "status"),
        ("today", "today"),
        ("what do I have today?", "today"),
        ("plan", "plan"),
        ("bunk", "bunk"),
        ("hello", "unknown"),
        ("", "unknown"),
        ("thanks!", "unknown"),
        ("tomorrow", "unknown"),  # a day with no intent and no digits
        ("os", "unknown"),  # a subject with no intent
    ],
)
def test_intents(text: str, kind: str) -> None:  # BOT-11
    assert parse(text, SUBJECTS, MON).kind == kind


def test_bunk_wins_over_other_intents() -> None:  # BOT-11
    assert parse("check attendance if I bunk os", SUBJECTS, MON).kind == "bunk"
    assert parse("plan to skip os today", SUBJECTS, MON).kind == "bunk"


def test_no_subjects_known_yet() -> None:  # BOT-17: subjects empty before the first sync
    intent = parse("bunk os", [], MON)
    assert intent.kind == "bunk" and intent.subjects == [] and intent.ambiguous == []

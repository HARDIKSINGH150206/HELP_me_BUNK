"""Free-text parser (SRS BOT-11; UI-UX §6.2; A-63).

Pure: `parse(text, subjects, today)` returns what the student asked for. The
caller (services/bot.py) answers it with the same builders as the commands.

Intents: bunk, skip, miss, leave → bunk; status, attendance → status;
today → today; plan → plan. A message with no intent word but with a date
range (`10-10 to 12-10`) is a plan, the answer to /plan's "Pick dates".
Subjects are found by course code, full name, the acronym of the name's
significant words (ignoring "and", "of", "the", "&"), or the short name the
bot shows, case-insensitive. A mention that fits several subjects is
ambiguous: the bot asks with buttons.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Final, Literal

from app.bot import dates
from app.bot.subjects import SubjectChoice

Kind = Literal["bunk", "status", "today", "plan", "unknown"]

_INTENTS: Final[dict[str, Kind]] = {
    **dict.fromkeys(("bunk", "bunking", "skip", "skipping", "miss", "missing", "leave"), "bunk"),
    **dict.fromkeys(("status", "attendance"), "status"),
    "plan": "plan",
}
_PRECEDENCE: Final[tuple[Kind, ...]] = ("bunk", "plan", "status")
# BOT-11: words ignored when building a name's acronym.
ACRONYM_STOPWORDS: Final = frozenset({"and", "of", "the", "&"})
# Short English words never read as a subject, even when a subject's acronym is
# spelled the same ("can I skip it" must not mean a subject called IT).
_NOT_SUBJECTS: Final = frozenset(
    {
        "a", "i", "am", "an", "as", "at", "be", "by", "do", "go", "if", "in", "is", "it",
        "me", "my", "no", "of", "on", "or", "so", "to", "up", "us", "we", "can", "and",
        "the", "for", "all", "any", "day", "days", "class", "classes", "lecture", "lab",
        "from", "till", "until", "next", "this", "week", "today", "tomorrow", "should",
        "will", "what", "how", "many", "much", "safe", "please", "pls", "plz",
    }
)  # fmt: skip
_TOKEN: Final = re.compile(r"[a-z0-9]+(?:[-/.][a-z0-9]+)*|&")


@dataclass(frozen=True)
class Intent:
    kind: Kind
    subjects: list[SubjectChoice] = field(default_factory=list)
    # Each inner list: the subjects one ambiguous mention could mean.
    ambiguous: list[list[SubjectChoice]] = field(default_factory=list)
    day: date | None = None
    span: tuple[date, date] | None = None


def acronym(name: str) -> str:
    """BOT-11: initials of the name's significant words, lower case."""
    words = re.findall(r"[a-z0-9]+|&", name.casefold())
    return "".join(w[0] for w in words if w not in ACRONYM_STOPWORDS)


def _norm(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.casefold())


def _find_span(text: str, today: date) -> tuple[date, date] | None:
    """`<day> to <day>` anywhere in the message."""
    m = re.search(r"(\S+)\s+(?:to|till|until)\s+(\S+)", text, re.IGNORECASE)
    if m is None:
        return None
    first, last = dates.parse_day(m.group(1), today), dates.parse_day(m.group(2), today)
    if first is None or last is None:
        return None
    return dates.parse_range(f"{m.group(1)} to {m.group(2)}", today)


def _mentions(tokens: list[str], subjects: list[SubjectChoice]) -> list[list[SubjectChoice]]:
    """Each subject mention, in message order, as the list of subjects it fits."""
    keys: dict[str, list[SubjectChoice]] = {}
    for s in subjects:
        for key in {_norm(s.course_code), _norm(s.name), acronym(s.name), _norm(s.short)}:
            if len(key) >= 2:
                keys.setdefault(key, []).append(s)
    names = [(s, [w for w in _tokens(s.name)]) for s in subjects]

    found: list[list[SubjectChoice]] = []
    used: set[int] = set()
    # Full names first, longest first, so "operating systems" isn't read as two words.
    for s, words in sorted(names, key=lambda p: -len(p[1])):
        n = len(words)
        for i in range(len(tokens) - n + 1):
            if n > 1 and tokens[i : i + n] == words and not used & set(range(i, i + n)):
                found.append([s])
                used |= set(range(i, i + n))
                break
    for i, token in enumerate(tokens):
        if i in used or token in _NOT_SUBJECTS:
            continue
        hits = keys.get(_norm(token))
        if hits:
            found.append(list(dict.fromkeys(hits)))
            used.add(i)
    # A subject mentioned twice ("OS ... operating systems") counts once.
    out: list[list[SubjectChoice]] = []
    for group in found:
        if group not in out:
            out.append(group)
    return out


def parse(text: str, subjects: list[SubjectChoice], today: date) -> Intent:
    tokens = _tokens(text)
    kinds = {_INTENTS[t] for t in tokens if t in _INTENTS}
    span = _find_span(text, today)
    day = next((d for t in tokens if (d := dates.parse_day(t, today)) is not None), None)
    kind: Kind = next((k for k in _PRECEDENCE if k in kinds), "unknown")

    if kind == "unknown":
        if span is not None:
            return Intent("plan", span=span)
        if "today" in tokens:
            return Intent("today")
        single = dates.parse_range(text, today)
        if single is not None and any(ch.isdigit() for ch in text):
            return Intent("plan", span=single)
        return Intent("unknown")
    if kind == "status":
        return Intent("status")
    if kind == "plan":
        return Intent("plan", span=span or ((day, day) if day is not None else None))

    mentions = _mentions(tokens, subjects)
    clear = [g[0] for g in mentions if len(g) == 1]
    ambiguous = [g for g in mentions if len(g) > 1]
    if not clear and not ambiguous:
        # "can I take leave tomorrow": the whole day (or range) is a plan (PRD F5).
        if span is not None:
            return Intent("plan", span=span)
        if day is not None:
            return Intent("plan", span=(day, day))
        return Intent("bunk")
    return Intent("bunk", subjects=clear, ambiguous=ambiguous, day=day)

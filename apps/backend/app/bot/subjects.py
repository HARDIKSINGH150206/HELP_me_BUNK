"""Matching what a student typed to one of their subjects (SRS BOT-07; UI-UX §6.2).

Pure: the caller passes the student's subjects with the short names the bot shows.
"""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class SubjectChoice:
    subject_id: UUID
    course_code: str
    name: str
    short: str


def _norm(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def match(query: str, subjects: list[SubjectChoice]) -> list[SubjectChoice]:
    """Exact short name, course code or name first; then names starting with the
    query; then names containing it. Empty when nothing matches; several when the
    query is ambiguous."""
    q = _norm(query)
    if not q:
        return []
    exact = [s for s in subjects if q in (_norm(s.short), _norm(s.course_code), _norm(s.name))]
    if exact:
        return exact
    starts = [s for s in subjects if _norm(s.name).startswith(q)]
    if starts:
        return starts
    return [s for s in subjects if len(q) >= 3 and q in _norm(s.name)]

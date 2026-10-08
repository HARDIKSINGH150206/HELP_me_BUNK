"""Attendance calculator (SRS §5, BR-01 to BR-12).

Pure functions, integer arithmetic only, standard library only. Nothing here
imports from the rest of the app (ARCHITECTURE §4). The API and the bot show
these results; nothing else computes attendance.

Notation: P = classes attended, T = classes held, t = target percent,
R = remaining scheduled classes, a = 20t - 1, b = 2001 - 20t.

Counting classes from the ERP calendar (BR-07, BR-08) and the leave-plan
class count k (BR-12) are inputs here: callers pass R and k as integers.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

DEFAULT_TARGET: Final = 75
MIN_TARGET: Final = 50
MAX_TARGET: Final = 95

CANNOT_RECOVER: Final = "CANNOT_RECOVER"


class Status(StrEnum):
    """BR-04."""

    OK = "OK"
    EDGE = "EDGE"
    BELOW = "BELOW"
    NO_CLASSES = "NO_CLASSES"


@dataclass(frozen=True, slots=True)
class Simulation:
    """Result of skipping `skipped` classes (BR-10)."""

    present: int
    total: int
    skipped: int
    display_tenths: int | None
    status: Status
    can_skip_now: int
    must_attend: int
    recovery_possible: bool | None  # None when the remaining count is unknown


@dataclass(frozen=True, slots=True)
class PlanSummary:
    """Leave-plan summary (BR-12, SRS ATT-03)."""

    stay_ok: int
    total_affected: int


# --- Validation ---------------------------------------------------------------------


def _check_int(name: str, value: object) -> int:
    # bool is a subclass of int; reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    return value


def _check_counts(present: object, total: object) -> tuple[int, int]:
    p = _check_int("present", present)
    t = _check_int("total", total)
    if p < 0 or t < 0:
        raise ValueError("present and total must be >= 0")
    if p > t:
        raise ValueError("present must be <= total")
    return p, t


def _check_target(target: object) -> int:
    t = _check_int("target", target)
    if not MIN_TARGET <= t <= MAX_TARGET:
        raise ValueError(f"target must be between {MIN_TARGET} and {MAX_TARGET}")
    return t


def _check_non_negative(name: str, value: object) -> int:
    v = _check_int(name, value)
    if v < 0:
        raise ValueError(f"{name} must be >= 0")
    return v


def _a(target: int) -> int:
    return 20 * target - 1


def _b(target: int) -> int:
    return 2001 - 20 * target


# --- Rules ------------------------------------------------------------------------------


def passes(present: int, total: int, target: int = DEFAULT_TARGET) -> bool:
    """BR-02: T = 0, or 2000·P >= a·T (the % rounded half-up to one decimal is >= t)."""
    p, t = _check_counts(present, total)
    a = _a(_check_target(target))
    return t == 0 or 2000 * p >= a * t


def display_tenths(present: int, total: int) -> int | None:
    """BR-03: the % in tenths, floor((2000·P + T) / (2·T)). None when T = 0 (shown as "—")."""
    p, t = _check_counts(present, total)
    if t == 0:
        return None
    return (2000 * p + t) // (2 * t)


def can_skip_now(present: int, total: int, target: int = DEFAULT_TARGET) -> int:
    """BR-05: max(0, floor((2000·P - a·T) / a))."""
    p, t = _check_counts(present, total)
    a = _a(_check_target(target))
    return max(0, (2000 * p - a * t) // a)


def must_attend(present: int, total: int, target: int = DEFAULT_TARGET) -> int:
    """BR-06: max(0, ceil((a·T - 2000·P) / b)), consecutive classes needed to pass again."""
    p, t = _check_counts(present, total)
    tg = _check_target(target)
    a, b = _a(tg), _b(tg)
    return max(0, -((2000 * p - a * t) // b))


def status(present: int, total: int, target: int = DEFAULT_TARGET) -> Status:
    """BR-04: NO_CLASSES if T = 0; BELOW if it fails BR-02; EDGE if no skips left; else OK."""
    p, t = _check_counts(present, total)
    tg = _check_target(target)
    if t == 0:
        return Status.NO_CLASSES
    if not passes(p, t, tg):
        return Status.BELOW
    if can_skip_now(p, t, tg) == 0:
        return Status.EDGE
    return Status.OK


def enters_alert(previous: Status, current: Status) -> bool:
    """BOT-15: a status alert is due when the status moves into BELOW or EDGE.

    `previous` is the last status alerted (`subjects.alert_state`). No repeat
    while it stays there; leaving and re-entering alerts again. NO_CLASSES never alerts.
    """
    return current in (Status.BELOW, Status.EDGE) and current != previous


def skips_left_semester(
    present: int, total: int, remaining: int, target: int = DEFAULT_TARGET
) -> int | Literal["CANNOT_RECOVER"]:
    """BR-09: v = 2000·(P + R) - a·(T + R).

    CANNOT_RECOVER if v < 0, else min(R, floor(v / 2000)).
    """
    p, t = _check_counts(present, total)
    r = _check_non_negative("remaining", remaining)
    a = _a(_check_target(target))
    v = 2000 * (p + r) - a * (t + r)
    if v < 0:
        return CANNOT_RECOVER
    return min(r, v // 2000)


def simulate(
    present: int,
    total: int,
    skip: int,
    target: int = DEFAULT_TARGET,
    remaining: int | None = None,
) -> Simulation:
    """BR-10: skipping k classes gives (P, T + k); report BR-03/04/05/06 on it.

    Recovery is possible this semester if must_attend <= R - k. With R unknown
    (subject not on the calendar), recovery_possible is None.
    """
    p, t = _check_counts(present, total)
    k = _check_non_negative("skip", skip)
    tg = _check_target(target)
    r = None if remaining is None else _check_non_negative("remaining", remaining)
    if r is not None and k > r:
        raise ValueError("cannot skip more classes than remain")
    new_total = t + k
    need = must_attend(p, new_total, tg)
    return Simulation(
        present=p,
        total=new_total,
        skipped=k,
        display_tenths=display_tenths(p, new_total),
        status=status(p, new_total, tg),
        can_skip_now=can_skip_now(p, new_total, tg),
        must_attend=need,
        recovery_possible=None if r is None else need <= r - k,
    )


def today_marks(
    present: int, total: int, classes_today: int, target: int = DEFAULT_TARGET
) -> list[bool]:
    """BR-11: class c_i (in time order) is safe to skip if skipping c_1..c_i keeps BR-02 true."""
    p, t = _check_counts(present, total)
    n = _check_non_negative("classes_today", classes_today)
    tg = _check_target(target)
    return [passes(p, t + i, tg) for i in range(1, n + 1)]


def summarize(results: Iterable[Simulation]) -> PlanSummary:
    """BR-12 / ATT-03: affected = subjects with at least one class skipped;
    stay_ok = affected subjects whose status after is OK or EDGE."""
    affected = [r for r in results if r.skipped > 0]
    stay = sum(1 for r in affected if r.status in (Status.OK, Status.EDGE))
    return PlanSummary(stay_ok=stay, total_affected=len(affected))


def overall_tenths(subjects: Iterable[tuple[int, int]]) -> int | None:
    """BR-01: overall % (ΣP / ΣT) in tenths, informational only. None when ΣT = 0."""
    total_p = total_t = 0
    for present, total in subjects:
        p, t = _check_counts(present, total)
        total_p += p
        total_t += t
    return display_tenths(total_p, total_t)

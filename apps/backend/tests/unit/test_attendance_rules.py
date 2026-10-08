"""Calculator tests for SRS §5 (BR-01 to BR-12).

Most checks compare the integer formulas against an independent reference:
the percentage rounded half-up to one decimal, computed directly, plus
step-by-step simulation of skipping or attending one class at a time.
"""

from fractions import Fraction

import pytest

from app.attendance.rules import (
    CANNOT_RECOVER,
    DEFAULT_TARGET,
    PlanSummary,
    Status,
    can_skip_now,
    display_tenths,
    enters_alert,
    must_attend,
    overall_tenths,
    passes,
    simulate,
    skips_left_semester,
    status,
    summarize,
    today_marks,
)

TARGETS = range(50, 96, 5)  # every allowed multiple of 5 (ATT-06: 50..95)


# --- Independent reference -----------------------------------------------------


def ref_tenths(p: int, t: int) -> int:
    """Percentage in tenths, rounded half-up, by explicit division and remainder."""
    q, r = divmod(1000 * p, t)
    return q + (1 if 2 * r >= t else 0)


def ref_pass(p: int, t: int, target: int) -> bool:
    return t == 0 or ref_tenths(p, t) >= 10 * target


def ref_can_skip(p: int, t: int, target: int) -> int:
    if not ref_pass(p, t, target):
        return 0
    k = 0
    while ref_pass(p, t + k + 1, target):
        k += 1
    return k


def ref_must_attend(p: int, t: int, target: int) -> int:
    n = 0
    while not ref_pass(p + n, t + n, target):
        n += 1
    return n


def ref_skips_left(p: int, t: int, r: int, target: int) -> int | str:
    if not ref_pass(p + r, t + r, target):
        return CANNOT_RECOVER
    s = 0
    while s < r and ref_pass(p + r - (s + 1), t + r, target):
        s += 1
    return s


def test_reference_rounding_matches_fractions() -> None:  # BR-02, BR-03 (oracle self-check)
    for t in range(1, 120):
        for p in range(t + 1):
            exact = Fraction(1000 * p, t) + Fraction(1, 2)
            assert ref_tenths(p, t) == exact.numerator // exact.denominator


# --- Worked examples (SRS §5 table) ----------------------------------------------


@pytest.mark.parametrize(
    ("p", "t", "tenths", "st", "skip", "attend"),
    [
        (26, 35, 743, Status.BELOW, 0, 1),
        (32, 39, 821, Status.OK, 3, 0),
        (23, 30, 767, Status.EDGE, 0, 0),
        (29, 40, 725, Status.BELOW, 0, 4),
    ],
)
def test_worked_examples(p: int, t: int, tenths: int, st: Status, skip: int, attend: int) -> None:
    # BR-03, BR-04, BR-05, BR-06
    assert display_tenths(p, t) == tenths
    assert status(p, t) is st
    assert can_skip_now(p, t) == skip
    assert must_attend(p, t) == attend


def test_worked_example_skips_left_semester() -> None:  # BR-09
    assert skips_left_semester(26, 35, 10) == 2


# --- Boundaries and edge cases -------------------------------------------------------


@pytest.mark.parametrize(
    ("p", "t", "expected"),
    [
        (1499, 2000, True),  # 74.95% passes
        (1498, 2000, False),  # 74.90% fails
        (7495, 10000, True),  # 74.95% passes
        (7494, 10000, False),  # 74.94% fails
        (30, 40, True),  # 75.0%
        (29, 40, False),  # 72.5%
    ],
)
def test_rounding_boundary(p: int, t: int, expected: bool) -> None:  # BR-02, BR-03
    assert passes(p, t) is expected
    tenths = display_tenths(p, t)
    assert tenths is not None
    assert (tenths >= 750) is expected


def test_boundary_display_shows_75_for_74_95() -> None:  # BR-03
    assert display_tenths(1499, 2000) == 750
    assert display_tenths(7494, 10000) == 749


def test_no_classes_held() -> None:  # BR-02, BR-03, BR-04, BR-05, BR-06
    assert passes(0, 0) is True
    assert display_tenths(0, 0) is None
    assert status(0, 0) is Status.NO_CLASSES
    assert can_skip_now(0, 0) == 0
    assert must_attend(0, 0) == 0


def test_full_attendance() -> None:  # BR-03, BR-04, BR-05
    assert display_tenths(10, 10) == 1000
    assert status(10, 10) is Status.OK
    assert can_skip_now(10, 10) == 3  # 10/13 = 76.9%, 10/14 = 71.4%


@pytest.mark.parametrize("fn", [passes, display_tenths, status, can_skip_now, must_attend])
def test_present_greater_than_total_rejected(fn: object) -> None:  # SRS 6.3 rule 2
    with pytest.raises(ValueError):
        fn(11, 10)  # type: ignore[operator]


@pytest.mark.parametrize(("p", "t"), [(-1, 5), (0, -1)])
def test_negative_counts_rejected(p: int, t: int) -> None:  # SRS 6.3 rule 2
    with pytest.raises(ValueError):
        passes(p, t)


@pytest.mark.parametrize("bad", [1.0, True, "1", None])
def test_non_integers_rejected(bad: object) -> None:  # BR-02 (integers only)
    with pytest.raises(TypeError):
        passes(bad, 10)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        passes(5, 10, bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("target", [49, 96, 0, 100])
def test_target_out_of_range_rejected(target: int) -> None:  # ATT-06
    with pytest.raises(ValueError):
        passes(5, 10, target)


def test_default_target_is_75() -> None:  # BR-02
    assert DEFAULT_TARGET == 75


def test_remaining_zero() -> None:  # BR-09
    assert skips_left_semester(32, 39, 0) == 0
    assert skips_left_semester(26, 35, 0) == CANNOT_RECOVER


def test_cannot_recover() -> None:  # BR-09
    # 10/30 with 3 classes left: even 13/33 = 39.4% is below 75%.
    assert skips_left_semester(10, 30, 3) == CANNOT_RECOVER


def test_target_changes_can_skip() -> None:  # ATT-06, BR-05
    assert can_skip_now(32, 39, 75) == 3
    assert can_skip_now(32, 39, 80) == 1


def test_overall_is_informational_sum() -> None:  # BR-01
    # /status example: 26/35 + 23/30 + 32/39 = 81/104 = 77.9%
    assert overall_tenths([(26, 35), (23, 30), (32, 39)]) == 779
    assert overall_tenths([]) is None
    assert overall_tenths([(0, 0)]) is None


# --- Simulation, today marks, leave plan --------------------------------------------


def test_simulate_examples() -> None:  # ATT-03, BR-10
    dbms = simulate(32, 39, 1)
    assert (dbms.present, dbms.total, dbms.display_tenths) == (32, 40, 800)
    assert dbms.status is Status.OK
    assert dbms.can_skip_now == 2
    assert dbms.must_attend == 0

    os_ = simulate(26, 35, 1)
    assert os_.display_tenths == 722
    assert os_.status is Status.BELOW
    assert os_.must_attend == 4


def test_simulate_plan_examples() -> None:  # BR-10, BR-12 (UI-UX §4.6 / §6.2 examples)
    os_ = simulate(26, 35, 2)
    assert (os_.display_tenths, os_.must_attend) == (703, 7)
    assert simulate(32, 39, 2).display_tenths == 780


def test_simulate_recovery_possible() -> None:  # BR-10
    assert simulate(26, 35, 1, remaining=10).recovery_possible is True  # need 4, 9 left
    assert simulate(26, 35, 1, remaining=4).recovery_possible is False  # need 4, 3 left
    assert simulate(32, 39, 1, remaining=1).recovery_possible is True  # still passing
    assert simulate(26, 35, 1).recovery_possible is None  # schedule unknown


def test_simulate_rejects_more_skips_than_remaining() -> None:  # BR-10
    with pytest.raises(ValueError):
        simulate(26, 35, 3, remaining=2)


def test_semester_examples() -> None:  # BR-09 (UI-UX §6.2 /semester example)
    assert skips_left_semester(32, 39, 18) == 7
    assert skips_left_semester(26, 35, 12) == 2


def test_today_marks_cumulative() -> None:  # ATT-04, BR-11
    assert can_skip_now(24, 31) == 1
    assert today_marks(24, 31, 2) == [True, False]
    assert today_marks(24, 31, 0) == []


def test_summarize_plan() -> None:  # ATT-03, BR-12
    results = [simulate(32, 39, 2), simulate(26, 35, 2), simulate(23, 30, 0)]
    assert summarize(results) == PlanSummary(stay_ok=1, total_affected=2)


# --- Brute-force property test (SRS §5: every P <= T < 80, R < 25, t in 50..95 step 5) --


@pytest.mark.parametrize("target", TARGETS)
def test_property_against_simulation(target: int) -> None:  # BR-02..BR-06, BR-09..BR-11
    for t in range(80):
        for p in range(t + 1):
            ok = ref_pass(p, t, target)
            assert passes(p, t, target) is ok
            assert display_tenths(p, t) == (None if t == 0 else ref_tenths(p, t))

            skip = ref_can_skip(p, t, target)
            attend = ref_must_attend(p, t, target)
            assert can_skip_now(p, t, target) == skip
            assert must_attend(p, t, target) == attend

            expected_status = (
                Status.NO_CLASSES
                if t == 0
                else Status.BELOW
                if not ok
                else Status.EDGE
                if skip == 0
                else Status.OK
            )
            assert status(p, t, target) is expected_status

            assert today_marks(p, t, 4, target) == [ref_pass(p, t + i, target) for i in range(1, 5)]

            for r in range(25):
                assert skips_left_semester(p, t, r, target) == ref_skips_left(p, t, r, target)

            for k in range(4):
                sim = simulate(p, t, k, target=target, remaining=k + 3)
                assert sim.display_tenths == (None if t + k == 0 else ref_tenths(p, t + k))
                assert sim.must_attend == ref_must_attend(p, t + k, target)
                assert sim.recovery_possible is (sim.must_attend <= 3)


@pytest.mark.parametrize(
    ("previous", "current", "alert"),
    [
        (Status.OK, Status.BELOW, True),
        (Status.OK, Status.EDGE, True),
        (Status.EDGE, Status.BELOW, True),
        (Status.BELOW, Status.EDGE, True),
        (Status.NO_CLASSES, Status.BELOW, True),
        (Status.BELOW, Status.BELOW, False),
        (Status.EDGE, Status.EDGE, False),
        (Status.BELOW, Status.OK, False),
        (Status.OK, Status.NO_CLASSES, False),
        (Status.OK, Status.OK, False),
    ],
)
def test_enters_alert(previous: Status, current: Status, alert: bool) -> None:  # BOT-15
    assert enters_alert(previous, current) is alert

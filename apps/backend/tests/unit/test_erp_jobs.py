"""Retry policy pieces of the ERP jobs (SRS SYNC-06)."""

import random

import pytest

from app.erp.errors import (
    CircuitOpen,
    ErpAccountInUse,
    ErpAuthInvalid,
    ErpDataInvalid,
    ErpError,
    ErpForbidden,
    ErpRateLimited,
    ErpSchemaChanged,
    ErpSessionExpired,
    ErpTokenRejected,
    ErpUnavailable,
)
from app.jobs.erp import JITTER, LINK_BACKOFF_S, SYNC_BACKOFF_S, jittered, retryable


def test_backoff_tables() -> None:  # SYNC-06
    assert SYNC_BACKOFF_S == (30, 120, 600)
    assert LINK_BACKOFF_S == (30,)


@pytest.mark.parametrize("seed", range(50))
def test_jitter_stays_within_twenty_percent(seed: int) -> None:  # SYNC-06
    value = jittered(600, random.Random(seed))  # noqa: S311 (jitter, not security)
    assert 600 * (1 - JITTER) <= value <= 600 * (1 + JITTER)


def test_jitter_spreads_retries() -> None:  # SYNC-06
    rng = random.Random(7)  # noqa: S311 (jitter, not security)
    assert len({round(jittered(30, rng), 3) for _ in range(20)}) > 1


@pytest.mark.parametrize(
    ("error", "retry"),
    [
        (ErpUnavailable("attendance_summary", 503), True),
        (ErpRateLimited("attendance_summary", 429), True),
        (ErpAuthInvalid("login", 401), False),
        (ErpForbidden("attendance_summary", 403), False),
        (ErpSchemaChanged("attendance_summary", ["data: missing"]), False),
        (ErpDataInvalid("student_details", "expected 1 row, got 0"), False),
        (ErpSessionExpired("no cached ERP token"), False),
        (ErpTokenRejected("attendance_summary", 401), False),
        (ErpAccountInUse("ERP account linked to another user"), False),
        (CircuitOpen("ERP circuit open"), False),
    ],
)
def test_only_outages_and_rate_limits_retry(error: ErpError, retry: bool) -> None:  # SYNC-06
    assert retryable(error) is retry

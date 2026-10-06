"""ERP circuit breaker on a real Redis (SRS SYNC-08; ARCHITECTURE §9)."""

import asyncio

import pytest
from redis.asyncio import Redis

from app.erp.circuit import (
    FAILURE_THRESHOLD,
    FAILURE_WINDOW_S,
    OPEN_S,
    PROBE_LEASE_S,
    CircuitBreaker,
)
from app.erp.errors import (
    CircuitOpen,
    ErpAuthInvalid,
    ErpError,
    ErpForbidden,
    ErpRateLimited,
    ErpSchemaChanged,
    ErpUnavailable,
)
from tests.integration.conftest import FakeClock

pytestmark = pytest.mark.integration

UNAVAILABLE = ErpUnavailable("attendance_summary", 503)


async def fail(breaker: CircuitBreaker, times: int, error: ErpError | None = UNAVAILABLE) -> None:
    for _ in range(times):
        await breaker.record(error)


async def opened(redis: Redis) -> CircuitBreaker:
    breaker = CircuitBreaker(redis)
    await fail(breaker, FAILURE_THRESHOLD)
    assert await breaker.state() == "open"
    return breaker


async def test_nine_failures_stay_closed(redis: Redis, fake_clock: FakeClock) -> None:  # SYNC-08
    breaker = CircuitBreaker(redis)
    await fail(breaker, FAILURE_THRESHOLD - 1)
    assert await breaker.state() == "closed"
    await breaker.check()


@pytest.mark.parametrize(
    "error", [UNAVAILABLE, ErpRateLimited("login", 429), ErpUnavailable("login")]
)
async def test_ten_failures_in_five_minutes_open(  # SYNC-08
    redis: Redis, fake_clock: FakeClock, error: ErpError
) -> None:
    breaker = CircuitBreaker(redis)
    for _ in range(FAILURE_THRESHOLD):
        await breaker.record(error)
        fake_clock.advance(25)
    assert await breaker.state() == "open"
    with pytest.raises(CircuitOpen) as info:
        await breaker.check()
    assert info.value.code == "CIRCUIT_OPEN"


async def test_failures_outside_the_window_expire(
    redis: Redis, fake_clock: FakeClock
) -> None:  # SYNC-08
    breaker = CircuitBreaker(redis)
    await fail(breaker, FAILURE_THRESHOLD - 1)
    fake_clock.advance(FAILURE_WINDOW_S + 1)
    await fail(breaker, 1)
    assert await breaker.state() == "closed"


@pytest.mark.parametrize(
    "error",
    [None, ErpAuthInvalid("login", 401), ErpForbidden("login", 403), ErpSchemaChanged("login", [])],
)
async def test_other_outcomes_are_not_counted(  # SYNC-08
    redis: Redis, fake_clock: FakeClock, error: ErpError | None
) -> None:
    breaker = CircuitBreaker(redis)
    await fail(breaker, FAILURE_THRESHOLD * 2, error)
    assert await breaker.state() == "closed"


async def test_stays_open_for_ten_minutes(redis: Redis, fake_clock: FakeClock) -> None:  # SYNC-08
    breaker = await opened(redis)
    fake_clock.advance(OPEN_S - 1)
    with pytest.raises(CircuitOpen):
        await breaker.check()
    # Late results from jobs started before it opened change nothing.
    await breaker.record(None)
    await breaker.record(UNAVAILABLE)
    assert await breaker.state() == "open"
    fake_clock.advance(1)
    assert await breaker.state() == "half_open"


async def test_half_open_lets_exactly_one_probe_through(  # SYNC-08
    redis: Redis, fake_clock: FakeClock
) -> None:
    breaker = await opened(redis)
    fake_clock.advance(OPEN_S)
    results = await asyncio.gather(*(breaker.check() for _ in range(5)), return_exceptions=True)
    assert sum(r is None for r in results) == 1
    assert sum(isinstance(r, CircuitOpen) for r in results) == 4


@pytest.mark.parametrize(
    "outcome", [None, ErpAuthInvalid("login", 401), ErpForbidden("login", 403)]
)
async def test_probe_answered_closes(  # SYNC-08
    redis: Redis, fake_clock: FakeClock, outcome: ErpError | None
) -> None:
    breaker = await opened(redis)
    fake_clock.advance(OPEN_S)
    await breaker.check()
    await breaker.record(outcome)
    assert await breaker.state() == "closed"
    await breaker.check()
    # The failure count starts again from zero.
    await fail(breaker, FAILURE_THRESHOLD - 1)
    assert await breaker.state() == "closed"


async def test_probe_failure_reopens_for_ten_minutes(  # SYNC-08
    redis: Redis, fake_clock: FakeClock
) -> None:
    breaker = await opened(redis)
    fake_clock.advance(OPEN_S)
    await breaker.check()
    await breaker.record(ErpRateLimited("attendance_summary", 429))
    assert await breaker.state() == "open"
    fake_clock.advance(OPEN_S - 1)
    with pytest.raises(CircuitOpen):
        await breaker.check()
    fake_clock.advance(1)
    await breaker.check()  # a new probe


async def test_lost_probe_lease_runs_out(redis: Redis, fake_clock: FakeClock) -> None:  # SYNC-08
    breaker = await opened(redis)
    fake_clock.advance(OPEN_S)
    await breaker.check()  # this probe job dies without recording
    fake_clock.advance(PROBE_LEASE_S - 1)
    with pytest.raises(CircuitOpen):
        await breaker.check()
    fake_clock.advance(1)
    await breaker.check()

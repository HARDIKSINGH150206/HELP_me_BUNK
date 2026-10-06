"""Redis-backed ERP circuit breaker shared by every ERP worker (SRS SYNC-08; ARCHITECTURE §9).

Used per job (ARCHITECTURE §8.2 steps 2 and 9): `check()` before any ERP call,
`record()` with the job's outcome afterwards.

- Closed: each ERP_UNAVAILABLE or ERP_RATE_LIMITED outcome is a failure. 10
  failures within 5 minutes open the circuit.
- Open (10 minutes): `check()` raises `CircuitOpen`.
- Half-open: one job at a time holds the probe lease and runs; the others fail
  fast. A counted failure reopens the circuit for another 10 minutes; any other
  outcome means the ERP answered and closes it. If the probe job dies without
  recording, the lease runs out and the next job probes.

Keys (ARCHITECTURE §7): `circuit:erp` is a hash of `opened_at` and
`probe_until`; `circuit:erp:failures` is a sorted set of failure times. Times
come from `clock.now()` and are compared in code; TTLs only clean up (A-38).
"""

import uuid
from typing import Literal

import structlog
from redis.asyncio import Redis

from app.core import clock
from app.core.redis import as_str, reply
from app.erp.errors import CircuitOpen, ErpError, ErpRateLimited, ErpUnavailable

FAILURE_THRESHOLD = 10
FAILURE_WINDOW_S = 5 * 60
OPEN_S = 10 * 60
PROBE_LEASE_S = 120  # as long as the per-user sync lock (ARCHITECTURE §7)

STATE_KEY = "circuit:erp"
FAILURES_KEY = "circuit:erp:failures"

CircuitState = Literal["closed", "open", "half_open"]

# Atomic so two jobs can't both take the half-open probe.
# Returns 1 to let the job run, 0 to fail it fast.
_CHECK = """
local opened = redis.call('HGET', KEYS[1], 'opened_at')
if not opened then return 1 end
local now = tonumber(ARGV[1])
if now < tonumber(opened) + tonumber(ARGV[2]) then return 0 end
local probe_until = redis.call('HGET', KEYS[1], 'probe_until')
if probe_until and now < tonumber(probe_until) then return 0 end
redis.call('HSET', KEYS[1], 'probe_until', tostring(now + tonumber(ARGV[3])))
return 1
"""

log = structlog.get_logger()


def counts_as_failure(error: ErpError | None) -> bool:
    """Only an unavailable, timed-out or rate-limited ERP counts (SYNC-08)."""
    return isinstance(error, ErpUnavailable | ErpRateLimited)


class CircuitBreaker:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def state(self) -> CircuitState:
        opened = await reply(self._redis.hget(STATE_KEY, "opened_at"))
        if opened is None:
            return "closed"
        return "open" if clock.now() < float(as_str(opened)) + OPEN_S else "half_open"

    async def check(self) -> None:
        """Raise `CircuitOpen` unless the circuit is closed or this job takes the probe."""
        allowed = await reply(
            self._redis.eval(
                _CHECK, 1, STATE_KEY, repr(clock.now()), str(OPEN_S), str(PROBE_LEASE_S)
            )
        )
        if not int(allowed):
            raise CircuitOpen("ERP circuit open")

    async def record(self, error: ErpError | None) -> None:
        """Record a finished job's outcome: None for success, else the ERP error it ended with."""
        state = await self.state()
        if not counts_as_failure(error):
            if state == "half_open":
                await self._redis.delete(STATE_KEY, FAILURES_KEY)
                log.info("erp_circuit_closed")
            return
        if state == "open":
            return
        if state == "half_open":
            await self._open("probe_failed")
            return

        now = clock.now()
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zadd(FAILURES_KEY, {f"{now!r}:{uuid.uuid4().hex}": now})
            pipe.zremrangebyscore(FAILURES_KEY, "-inf", now - FAILURE_WINDOW_S)
            pipe.zcard(FAILURES_KEY)
            pipe.expire(FAILURES_KEY, FAILURE_WINDOW_S)
            _, _, failures, _ = await pipe.execute()
        if int(failures) >= FAILURE_THRESHOLD:
            await self._open("failure_threshold")

    async def _open(self, reason: str) -> None:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.hset(STATE_KEY, "opened_at", repr(clock.now()))
            pipe.hdel(STATE_KEY, "probe_until")
            pipe.delete(FAILURES_KEY)
            await pipe.execute()
        # ARCHITECTURE §15 alerts the admin on this event once the bot exists (P6/P8).
        log.warning("erp_circuit_opened", reason=reason, open_s=OPEN_S)

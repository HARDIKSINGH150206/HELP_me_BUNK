"""Read-only view of the ERP circuit breaker's state (SRS SYNC-08, OPS-01; ARCHITECTURE §9).

The breaker itself lives in `app.erp.circuit` and runs only in worker-erp. The
api must not import `app.erp` (CLAUDE.md hard rule 4), so the Redis keys and
the state reading live here and the breaker uses them.
"""

from typing import Final, Literal

from redis.asyncio import Redis

from app.core import clock
from app.core.redis import as_str, reply

STATE_KEY: Final = "circuit:erp"
FAILURES_KEY: Final = "circuit:erp:failures"
OPEN_S: Final = 10 * 60

CircuitState = Literal["closed", "open", "half_open"]


async def circuit_state(redis: Redis) -> CircuitState:
    """Closed with no `opened_at`; open for OPEN_S after it; half-open after that."""
    opened = await reply(redis.hget(STATE_KEY, "opened_at"))
    if opened is None:
        return "closed"
    return "open" if clock.now() < float(as_str(opened)) + OPEN_S else "half_open"

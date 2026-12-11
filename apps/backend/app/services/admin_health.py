"""`GET /admin/health` (SRS OPS-01, AUTHZ-03; ARCHITECTURE §15; UI-UX §4.9; A-56).

Aggregates only: counts and times, never a username, ERP id or attendance
value. Reads `sync_jobs`, `erp_links`, `calendar_entries` and Redis.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.circuit_state import CircuitState, circuit_state
from app.core.queue import CRON_QUEUE, DEFAULT_QUEUE, ERP_QUEUE
from app.core.redis import reply
from app.db.models import CalendarEntry, ErpLink, SyncJob

WINDOW: Final = timedelta(hours=1)
QUEUES: Final = {"erp": ERP_QUEUE, "default": DEFAULT_QUEUE, "cron": CRON_QUEUE}


@dataclass(frozen=True)
class Health:
    queue_depth: dict[str, int]  # jobs waiting per Arq queue
    succeeded_last_hour: int  # ERP jobs (link, refresh, sync) finished in the last hour
    failed_last_hour: int
    success_rate_tenths: int | None  # succeeded / finished, in tenths of a percent
    failures_by_code: dict[str, int]
    sync_p95_ms: int | None  # duration of jobs that succeeded in the last hour
    circuit: CircuitState
    last_schema_changed_at: datetime | None
    linked_users: int
    invalid_links: int
    unmatched_blocks: int  # stored class blocks that match no subject (SRS 6.3 rule 5)


def _pairs[K](rows: Iterable[tuple[K, int]]) -> dict[K, int]:
    # Not dict(result.tuples()): a Result has .keys(), so dict() would treat it as a mapping.
    return {key: count for key, count in rows}


async def _queue_depths(redis: Redis) -> dict[str, int]:
    # An Arq queue is a sorted set of job ids.
    return {name: int(await reply(redis.zcard(key))) for name, key in QUEUES.items()}


async def health(db: AsyncSession, redis: Redis) -> Health:
    since = datetime.fromtimestamp(clock.now(), UTC) - WINDOW
    finished = SyncJob.finished_at >= since

    by_status = _pairs(
        (
            await db.execute(
                select(SyncJob.status, func.count()).where(finished).group_by(SyncJob.status)
            )
        ).tuples()
    )
    succeeded = by_status.get("succeeded", 0)
    failed = by_status.get("failed", 0)
    done = succeeded + failed
    failures = _pairs(
        (
            await db.execute(
                select(SyncJob.error_code, func.count())
                .where(finished, SyncJob.status == "failed", SyncJob.error_code.is_not(None))
                .group_by(SyncJob.error_code)
                .order_by(SyncJob.error_code)
            )
        ).tuples()
    )
    p95_s = await db.scalar(
        select(
            func.percentile_cont(0.95).within_group(
                func.extract("epoch", SyncJob.finished_at - SyncJob.started_at)
            )
        ).where(finished, SyncJob.status == "succeeded", SyncJob.started_at.is_not(None))
    )
    last_schema = await db.scalar(
        select(func.max(SyncJob.finished_at)).where(SyncJob.error_code == "ERP_SCHEMA_CHANGED")
    )
    links = _pairs(
        (await db.execute(select(ErpLink.status, func.count()).group_by(ErpLink.status))).tuples()
    )
    unmatched = await db.scalar(
        select(func.count()).select_from(CalendarEntry).where(CalendarEntry.subject_id.is_(None))
    )
    return Health(
        queue_depth=await _queue_depths(redis),
        succeeded_last_hour=succeeded,
        failed_last_hour=failed,
        success_rate_tenths=None if done == 0 else (1000 * succeeded) // done,
        failures_by_code={str(code): n for code, n in failures.items()},
        sync_p95_ms=None if p95_s is None else round(float(p95_s) * 1000),
        circuit=await circuit_state(redis),
        last_schema_changed_at=last_schema,
        linked_users=links.get("active", 0) + links.get("invalid", 0),
        invalid_links=links.get("invalid", 0),
        unmatched_blocks=unmatched or 0,
    )

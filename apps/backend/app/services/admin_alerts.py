"""Admin alerts through the bot (ARCHITECTURE §15; P8-03; A-79).

Checked every minute by worker-bot (the scheduler queues `check_admin_alerts`) and sent
to `ADMIN_TELEGRAM_CHAT_ID`. Totals only, never a student. The conditions:

- sync failure rate over 20% in the last 15 minutes (at least 5 finished ERP jobs);
- the ERP circuit breaker is open;
- more than 200 jobs waiting in the queues;
- a new ERP_SCHEMA_CHANGED (the ERP changed its data format);
- the database or Redis failing the /ready checks for 3 minutes in a row.

Each kind is sent at most once an hour while it lasts (`alert:sent:<kind>`), so a long
outage is one message an hour, not one a minute.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

import structlog
from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.circuit_state import circuit_state
from app.core.redis import as_str, reply
from app.db.models import SyncJob
from app.services.admin_health import QUEUES

log = structlog.get_logger()

FAILURE_WINDOW: Final = timedelta(minutes=15)
FAILURE_RATE_PERCENT: Final = 20
MIN_FINISHED: Final = 5
QUEUE_LIMIT: Final = 200
READY_MINUTES: Final = 3
REPEAT_S: Final = 3600
SCHEMA_SEEN_KEY: Final = "alert:schema_changed:seen"
READY_FAILS_KEY: Final = "alert:ready:fails"


@dataclass(frozen=True)
class Alert:
    kind: str
    text: str


def sent_key(kind: str) -> str:
    return f"alert:sent:{kind}"


async def _database_checks(db: AsyncSession, redis: Redis) -> list[Alert]:
    alerts: list[Alert] = []
    since = datetime.fromtimestamp(clock.now(), UTC) - FAILURE_WINDOW
    rows = (
        await db.execute(
            select(SyncJob.status, func.count())
            .where(SyncJob.finished_at >= since)
            .group_by(SyncJob.status)
        )
    ).tuples()
    counts = {status: n for status, n in rows}
    failed = counts.get("failed", 0)
    finished = failed + counts.get("succeeded", 0)
    if finished >= MIN_FINISHED and failed * 100 > FAILURE_RATE_PERCENT * finished:
        rate = (failed * 100) // finished
        alerts.append(
            Alert(
                "failure_rate",
                f"⚠️ Sync failures: {rate}% in the last 15 minutes ({failed} of {finished}). "
                "Check /admin.",
            )
        )
    latest = await db.scalar(
        select(func.max(SyncJob.finished_at)).where(SyncJob.error_code == "ERP_SCHEMA_CHANGED")
    )
    if latest is not None:
        seen = await reply(redis.get(SCHEMA_SEEN_KEY))
        stamp = latest.isoformat()
        if seen is None or as_str(seen) < stamp:
            await reply(redis.set(SCHEMA_SEEN_KEY, stamp))
            if seen is not None or latest >= since:
                alerts.append(
                    Alert(
                        "schema_changed",
                        "⚠️ The ERP changed its data format (ERP_SCHEMA_CHANGED). Syncs are "
                        "refused until the parsers are updated; students keep their saved data.",
                    )
                )
    return alerts


async def due(db: AsyncSession, redis: Redis) -> list[Alert]:
    """The alerts whose condition holds now."""
    alerts: list[Alert] = []
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
        await db.rollback()
    if db_ok:
        await reply(redis.delete(READY_FAILS_KEY))
        alerts += await _database_checks(db, redis)
    else:
        fails = int(await reply(redis.incr(READY_FAILS_KEY)))
        await reply(redis.expire(READY_FAILS_KEY, 600))
        if fails >= READY_MINUTES:
            alerts.append(
                Alert(
                    "not_ready",
                    f"🔴 The database has failed the readiness check for {fails} minutes.",
                )
            )
    if (await circuit_state(redis)) == "open":
        alerts.append(
            Alert(
                "circuit_open",
                "🔴 The ERP circuit breaker is open: the ERP keeps failing, so syncs are paused "
                "and retried later.",
            )
        )
    depth = sum([int(await reply(redis.zcard(key))) for key in QUEUES.values()])
    if depth > QUEUE_LIMIT:
        alerts.append(Alert("queue_depth", f"⚠️ {depth} jobs are waiting in the queues."))
    return alerts


async def claim(redis: Redis, alert: Alert) -> bool:
    """True if this kind wasn't sent in the last hour (and marks it sent)."""
    return bool(await reply(redis.set(sent_key(alert.kind), "1", nx=True, ex=REPEAT_S)))

"""Maintenance jobs, run by worker-bot and enqueued by the scheduler (ARCHITECTURE §8.4; A-50)."""

from typing import Any

import structlog

from app.services import retention, sync_jobs

log = structlog.get_logger()


async def expire_stuck_jobs(ctx: dict[str, Any]) -> None:
    count = await sync_jobs.expire_stuck(ctx["sessions"])
    if count:
        log.warning("stuck_jobs_expired", count=count)


async def retention_cleanup(ctx: dict[str, Any]) -> None:  # OPS-03
    removed = await retention.cleanup(ctx["sessions"], ctx["app_redis"])
    log.info(
        "retention_cleanup_done",
        sync_jobs=removed.sync_jobs,
        snapshots=removed.snapshots,
        audit_events=removed.audit_events,
        activity_days=removed.activity_days,
        users=removed.users,
    )

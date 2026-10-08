"""`sync_jobs` status changes made by worker-erp (SRS SYNC-03, SYNC-06; ARCHITECTURE §8.2).

A row is created `queued` by the api (P4-07) or the scheduler (P4-08), with the
same id as its Arq job. The worker moves it to `running`, back to `queued`
while it waits to retry (so the stuck-job sweep, which looks only at `running`,
leaves it alone), and finally to `succeeded` or `failed`.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.db.models import SyncJob

# Not an ERP outcome: a bug in our code. The cause goes to logs and Sentry (A-47).
INTERNAL_ERROR = "INTERNAL_ERROR"
JOB_TIMEOUT = "JOB_TIMEOUT"


@dataclass(frozen=True)
class JobRow:
    kind: str
    attempt: int


def _now() -> datetime:
    return datetime.fromtimestamp(clock.now(), UTC)


async def start(sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID) -> JobRow | None:
    """Mark the job `running`. None if its row is gone (the user was deleted)."""
    async with sessions.begin() as db:
        row = await db.get(SyncJob, job_id, with_for_update=True)
        if row is None:
            return None
        row.status = "running"
        row.started_at = _now()
        row.error_code = None
        return JobRow(kind=row.kind, attempt=row.attempt)


async def requeue(sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID) -> None:
    """Back to `queued` with one more retry spent (SYNC-06)."""
    async with sessions.begin() as db:
        await db.execute(
            update(SyncJob)
            .where(SyncJob.id == job_id)
            .values(status="queued", attempt=SyncJob.attempt + 1)
        )


async def finish(
    sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID, error_code: str | None
) -> None:
    async with sessions.begin() as db:
        await db.execute(
            update(SyncJob)
            .where(SyncJob.id == job_id)
            .values(
                status="failed" if error_code else "succeeded",
                error_code=error_code,
                finished_at=_now(),
            )
        )

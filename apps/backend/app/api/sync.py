"""Manual sync and job status (SRS SYNC-01, SYNC-02, SYNC-03, ERP-08)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel

from app.api.deps import CurrentSession, Db, QueueDep, RedisDep, SettingsDep
from app.core.errors import AppError
from app.services import sync_jobs

router = APIRouter(prefix="/sync", tags=["sync"])


class JobOut(BaseModel):
    job_id: uuid.UUID


class JobStatusOut(BaseModel):
    job_id: uuid.UUID
    kind: str
    status: str
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_sync(
    session: CurrentSession, db: Db, redis: RedisDep, queue: QueueDep, settings: SettingsDep
) -> JobOut:
    job_id = await sync_jobs.request_sync(
        db, redis, queue, settings.ERP_CREDENTIAL_MODE, session.user_id, "manual"
    )
    return JobOut(job_id=job_id)


@router.get("/{job_id}")
async def get_sync(job_id: uuid.UUID, session: CurrentSession, db: Db) -> JobStatusOut:
    job = await sync_jobs.get_job(db, session.user_id, job_id)
    if job is None:
        raise AppError("NOT_FOUND", 404, "Not found.")
    return JobStatusOut(
        job_id=job.job_id,
        kind=job.kind,
        status=job.status,
        error_code=job.error_code,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )

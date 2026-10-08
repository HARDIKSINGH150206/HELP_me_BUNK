"""ERP link, refresh and unlink (SRS ERP-01, ERP-02, ERP-06, ERP-08, ERP-09, ACC-03; A-49)."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import CurrentSession, Db, QueueDep, RedisDep, SettingsDep, client_ip
from app.core.config import CredentialMode
from app.core.errors import AppError
from app.core.security import keyed_hash
from app.services import erp_link

router = APIRouter(prefix="/erp", tags=["erp"])

# SRS 6.2. The password is sealed at once and never stored or logged here.
ErpUsername = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^\S+$")]
ErpPassword = Annotated[str, Field(min_length=1, max_length=128)]


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    erp_username: ErpUsername
    erp_password: ErpPassword
    # Checked by the route so a missing box is CONSENT_REQUIRED, not VALIDATION_ERROR (ERP-01).
    consent: bool = False


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    erp_password: ErpPassword


class JobOut(BaseModel):
    job_id: uuid.UUID


class LinkOut(BaseModel):
    linked: bool
    status: str | None
    last_synced_at: datetime | None
    credential_mode: CredentialMode
    session_expired: bool
    pending_job_id: uuid.UUID | None


@router.get("/link")
async def get_link(
    session: CurrentSession, db: Db, redis: RedisDep, settings: SettingsDep
) -> LinkOut:
    found = await erp_link.status(db, redis, settings.ERP_CREDENTIAL_MODE, session.user_id)
    return LinkOut(
        linked=found.linked,
        status=found.status,
        last_synced_at=found.last_synced_at,
        credential_mode=found.credential_mode,
        session_expired=found.session_expired,
        pending_job_id=found.pending_job_id,
    )


@router.post("/link", status_code=status.HTTP_202_ACCEPTED)
async def link(
    body: LinkIn,
    session: CurrentSession,
    db: Db,
    redis: RedisDep,
    queue: QueueDep,
    settings: SettingsDep,
) -> JobOut:
    if body.consent is not True:
        raise AppError(
            "CONSENT_REQUIRED", 422, "Please agree to the privacy notice.", {"consent": "required"}
        )
    job_id = await erp_link.request_link(
        db, redis, queue, settings, session.user_id, body.erp_username, body.erp_password
    )
    return JobOut(job_id=job_id)


@router.post("/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh(
    body: RefreshIn,
    session: CurrentSession,
    db: Db,
    redis: RedisDep,
    queue: QueueDep,
    settings: SettingsDep,
) -> JobOut:
    job_id = await erp_link.request_refresh(
        db, redis, queue, settings, session.user_id, body.erp_password
    )
    return JobOut(job_id=job_id)


@router.delete("/link", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def unlink(
    session: CurrentSession, request: Request, db: Db, redis: RedisDep, settings: SettingsDep
) -> None:
    ip_hash = keyed_hash(client_ip(request), settings.AUDIT_IP_SALT)
    await erp_link.unlink(db, redis, session.user_id, ip_hash)

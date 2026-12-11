"""Admin routes: health, academic terms and term holidays (SRS OPS-01, OPS-05, OPS-06,
AUTHZ-03; A-35, A-51, A-56).

Every route needs an admin session (AUTHZ-03). Responses hold only
college-wide settings: no usernames, attendance or credentials.
`GET /admin/health` (OPS-01, A-56) shows only aggregates.
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.deps import Db, RedisDep, SettingsDep, client_ip, require_admin
from app.core import clock
from app.core.circuit_state import CircuitState
from app.core.security import keyed_hash
from app.core.sessions import Session
from app.db.models import AcademicTerm, TermHoliday
from app.services import admin_health, terms

router = APIRouter(prefix="/admin", tags=["admin"])

AdminSession = Annotated[Session, Depends(require_admin)]
SemesterNo = Annotated[int, Field(ge=1, le=12)]
# UI-UX §4.9: notes up to 500 characters, holiday names 1-100.
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
HolidayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TermIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    semester_no: SemesterNo
    starts_on: date
    ends_on: date
    notes: Notes | None = None


class TermPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    semester_no: SemesterNo | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    notes: Notes | None = None  # null or "" clears the notes


class HolidayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day: date
    name: HolidayName


class HolidayOut(BaseModel):
    day: date
    name: str


class TermOut(BaseModel):
    id: uuid.UUID
    semester_no: int
    starts_on: date
    ends_on: date
    notes: str | None
    is_current: bool  # today (IST) lies within the term
    holidays: list[HolidayOut]


class HealthOut(BaseModel):
    queue_depth: dict[str, int]  # jobs waiting per queue: erp, default, cron
    succeeded_last_hour: int  # ERP jobs (link, refresh, sync)
    failed_last_hour: int
    success_rate_tenths: int | None  # null when no job finished in the last hour
    failures_by_code: dict[str, int]  # failed jobs in the last hour by error code
    sync_p95_ms: int | None
    circuit: CircuitState
    last_schema_changed_at: datetime | None
    linked_users: int
    invalid_links: int
    unmatched_blocks: int


@router.get("/health")
async def get_health(_admin: AdminSession, db: Db, redis: RedisDep) -> HealthOut:
    h = await admin_health.health(db, redis)
    return HealthOut(
        queue_depth=h.queue_depth,
        succeeded_last_hour=h.succeeded_last_hour,
        failed_last_hour=h.failed_last_hour,
        success_rate_tenths=h.success_rate_tenths,
        failures_by_code=h.failures_by_code,
        sync_p95_ms=h.sync_p95_ms,
        circuit=h.circuit,
        last_schema_changed_at=h.last_schema_changed_at,
        linked_users=h.linked_users,
        invalid_links=h.invalid_links,
        unmatched_blocks=h.unmatched_blocks,
    )


def _out(term: AcademicTerm, holidays: list[TermHoliday], today: date) -> TermOut:
    return TermOut(
        id=term.id,
        semester_no=term.semester_no,
        starts_on=term.starts_on,
        ends_on=term.ends_on,
        notes=term.notes,
        is_current=term.starts_on <= today <= term.ends_on,
        holidays=[HolidayOut(day=h.day, name=h.name) for h in holidays],
    )


def _ip_hash(request: Request, settings: SettingsDep) -> str:
    return keyed_hash(client_ip(request), settings.AUDIT_IP_SALT)


@router.get("/terms")
async def list_terms(_admin: AdminSession, db: Db) -> list[TermOut]:
    today = clock.today_ist()
    return [_out(term, holidays, today) for term, holidays in await terms.list_terms(db)]


@router.post("/terms", status_code=status.HTTP_201_CREATED)
async def create_term(
    body: TermIn, admin: AdminSession, request: Request, db: Db, settings: SettingsDep
) -> TermOut:
    fields = terms.TermFields(
        semester_no=body.semester_no,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
        notes=body.notes or None,
    )
    term = await terms.create_term(db, fields, admin.user_id, _ip_hash(request, settings))
    return _out(term, [], clock.today_ist())


@router.patch("/terms/{term_id}")
async def update_term(
    term_id: uuid.UUID,
    body: TermPatch,
    admin: AdminSession,
    request: Request,
    db: Db,
    settings: SettingsDep,
) -> TermOut:
    changes = terms.TermChanges(
        semester_no=body.semester_no,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
        notes=body.notes or None,
        clear_notes="notes" in body.model_fields_set and not body.notes,
    )
    await terms.update_term(db, term_id, changes, admin.user_id, _ip_hash(request, settings))
    term, holidays = await terms.get_term(db, term_id)
    return _out(term, holidays, clock.today_ist())


@router.delete("/terms/{term_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_term(
    term_id: uuid.UUID, admin: AdminSession, request: Request, db: Db, settings: SettingsDep
) -> None:
    await terms.delete_term(db, term_id, admin.user_id, _ip_hash(request, settings))


@router.post("/terms/{term_id}/holidays", status_code=status.HTTP_201_CREATED)
async def put_holiday(
    term_id: uuid.UUID,
    body: HolidayIn,
    admin: AdminSession,
    request: Request,
    db: Db,
    settings: SettingsDep,
) -> HolidayOut:
    holiday = await terms.put_holiday(
        db, term_id, body.day, body.name, admin.user_id, _ip_hash(request, settings)
    )
    return HolidayOut(day=holiday.day, name=holiday.name)


@router.delete(
    "/terms/{term_id}/holidays/{day}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_holiday(
    term_id: uuid.UUID,
    day: date,
    admin: AdminSession,
    request: Request,
    db: Db,
    settings: SettingsDep,
) -> None:
    await terms.delete_holiday(db, term_id, day, admin.user_id, _ip_hash(request, settings))

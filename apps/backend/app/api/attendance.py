"""Attendance reads and simulation (SRS ATT-01…ATT-03, ATT-05, BR-10, BR-12, BR-15, SYNC-10;
D-10; A-50, A-52, A-53).

The routes only shape what `services.attendance` returns: the web and the bot
display these numbers and never compute them (CLAUDE.md hard rule 3).
Percentages are sent as integer tenths (BR-03) and as the display string.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Body
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import CurrentSession, Db, QueueDep, RedisDep, SettingsDep
from app.attendance.projection import ProjectionStatus
from app.attendance.rules import Status
from app.services import attendance, sync_jobs

router = APIRouter(prefix="/attendance", tags=["attendance"])


def _percent(tenths: int | None) -> str:
    """BR-03: one decimal, or "—" when no classes were held."""
    return "—" if tenths is None else f"{tenths // 10}.{tenths % 10}"


class SubjectOut(BaseModel):
    subject_id: uuid.UUID
    course_code: str
    name: str
    present: int
    total: int
    percent: str
    percent_tenths: int | None
    status: Status
    can_skip_now: int
    must_attend: int


class AttendanceOut(BaseModel):
    target_pct: int
    synced_at: datetime | None
    stale: bool  # BR-15: synced over 6 hours ago
    overall_percent: str  # BR-01: for information only
    overall_tenths: int | None
    syncing_job_id: uuid.UUID | None  # [token_only] an automatic sync to poll (SYNC-10)
    subjects: list[SubjectOut]


class SubjectProjectionOut(BaseModel):
    subject_id: uuid.UUID
    course_code: str
    name: str
    remaining: int | None  # R (BR-08); null when the schedule is unknown
    skips_left_semester: int | Literal["CANNOT_RECOVER"] | None  # BR-09
    schedule_unknown: bool
    estimated: Literal[True] = True  # D-10: every projected number is an estimate


class SemesterOut(BaseModel):
    projection_status: ProjectionStatus
    semester_end: date | None  # the current term's last working day (OPS-07)
    subjects: list[SubjectProjectionOut]


class HistoryPointOut(BaseModel):
    course_code: str
    present: int
    total: int
    percent_tenths: int | None


class HistoryDayOut(BaseModel):
    day: date
    overall_tenths: int | None
    subjects: list[HistoryPointOut]


class HistoryOut(BaseModel):
    since: date
    days: list[HistoryDayOut]


@router.get("")
async def get_attendance(
    session: CurrentSession, db: Db, redis: RedisDep, queue: QueueDep, settings: SettingsDep
) -> AttendanceOut:
    # Before the read: it ends the session's transaction, and it never raises (A-50).
    job_id = await sync_jobs.request_auto_sync(
        db, redis, queue, settings.ERP_CREDENTIAL_MODE, session.user_id, trigger="web_open"
    )
    now = await attendance.current(db, session.user_id)
    return AttendanceOut(
        target_pct=now.target_pct,
        synced_at=now.synced_at,
        stale=now.stale,
        overall_percent=_percent(now.overall_tenths),
        overall_tenths=now.overall_tenths,
        syncing_job_id=job_id,
        subjects=[
            SubjectOut(
                subject_id=s.subject_id,
                course_code=s.course_code,
                name=s.name,
                present=s.present,
                total=s.total,
                percent=_percent(s.percent_tenths),
                percent_tenths=s.percent_tenths,
                status=s.status,
                can_skip_now=s.can_skip_now,
                must_attend=s.must_attend,
            )
            for s in now.subjects
        ],
    )


@router.get("/semester")
async def get_semester(session: CurrentSession, db: Db) -> SemesterOut:
    result = await attendance.semester(db, session.user_id)
    return SemesterOut(
        projection_status=result.projection_status,
        semester_end=result.semester_end,
        subjects=[
            SubjectProjectionOut(
                subject_id=s.subject_id,
                course_code=s.course_code,
                name=s.name,
                remaining=s.remaining,
                skips_left_semester=s.skips_left_semester,
                schedule_unknown=s.schedule_unknown,
            )
            for s in result.subjects
        ],
    )


@router.get("/history")
async def get_history(session: CurrentSession, db: Db) -> HistoryOut:
    result = await attendance.history(db, session.user_id)
    return HistoryOut(
        since=result.since,
        days=[
            HistoryDayOut(
                day=d.day,
                overall_tenths=d.overall_tenths,
                subjects=[
                    HistoryPointOut(
                        course_code=p.course_code,
                        present=p.present,
                        total=p.total,
                        percent_tenths=p.percent_tenths,
                    )
                    for p in d.subjects
                ],
            )
            for d in result.days
        ],
    )


# --- POST /attendance/simulate (ATT-03) --------------------------------------------


class SkipNext(BaseModel):
    """BR-10: skip a subject's next `count` classes."""

    model_config = ConfigDict(extra="forbid")

    subject_id: uuid.UUID
    count: int = Field(ge=1, le=100)


class SkipRange(BaseModel):
    """BR-12: skip every class from `from` to `to` (IST dates, inclusive, at most 31 days)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: date = Field(alias="from")
    to: date


class SimulatedOut(BaseModel):
    subject_id: uuid.UUID
    course_code: str
    name: str
    classes_missed: int
    before_percent: str
    before_tenths: int | None
    after_percent: str
    after_tenths: int | None
    present_after: int
    total_after: int
    status_after: Status
    can_skip_after: int
    must_attend_after: int
    # Can the student get back to the target before the semester ends? Null when
    # the semester projection isn't available: see `projection_status`.
    recovery_possible: bool | None
    estimated: bool  # depends on estimated classes (D-10)


class SubjectRefOut(BaseModel):
    subject_id: uuid.UUID
    course_code: str
    name: str


class SummaryOut(BaseModel):
    stay_ok: int  # affected subjects whose status after is OK or EDGE
    total_affected: int


class SimulateOut(BaseModel):
    projection_status: ProjectionStatus
    semester_end: date | None
    target_pct: int
    results: list[SimulatedOut]
    summary: SummaryOut
    unaffected: list[SubjectRefOut]


@router.post("/simulate")
async def simulate(
    body: Annotated[SkipNext | SkipRange, Body()], session: CurrentSession, db: Db
) -> SimulateOut:
    if isinstance(body, SkipNext):
        result = await attendance.simulate_subject(db, session.user_id, body.subject_id, body.count)
    else:
        result = await attendance.simulate_range(db, session.user_id, body.from_, body.to)
    return SimulateOut(
        projection_status=result.projection_status,
        semester_end=result.semester_end,
        target_pct=result.target_pct,
        results=[
            SimulatedOut(
                subject_id=r.subject_id,
                course_code=r.course_code,
                name=r.name,
                classes_missed=r.classes_missed,
                before_percent=_percent(r.before_tenths),
                before_tenths=r.before_tenths,
                after_percent=_percent(r.after.display_tenths),
                after_tenths=r.after.display_tenths,
                present_after=r.after.present,
                total_after=r.after.total,
                status_after=r.after.status,
                can_skip_after=r.after.can_skip_now,
                must_attend_after=r.after.must_attend,
                recovery_possible=r.after.recovery_possible,
                estimated=r.estimated,
            )
            for r in result.results
        ],
        summary=SummaryOut(
            stay_ok=result.summary.stay_ok, total_affected=result.summary.total_affected
        ),
        unaffected=[
            SubjectRefOut(subject_id=u.subject_id, course_code=u.course_code, name=u.name)
            for u in result.unaffected
        ],
    )

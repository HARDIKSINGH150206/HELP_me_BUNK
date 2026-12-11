"""Calendar routes (SRS ATT-04, BR-11, OPS-06; ARCHITECTURE §12; A-54)."""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import CurrentSession, Db
from app.attendance.rules import Status
from app.services import calendar

router = APIRouter(prefix="/calendar", tags=["calendar"])


class BlockOut(BaseModel):
    starts_at: datetime  # ISO 8601 with the IST offset
    ends_at: datetime
    course_code: str
    subject_id: uuid.UUID | None  # null when the block matches no subject
    name: str | None

    @classmethod
    def of(cls, block: calendar.Block) -> "BlockOut":
        return cls(
            starts_at=block.starts_at,
            ends_at=block.ends_at,
            course_code=block.course_code,
            subject_id=block.subject_id,
            name=block.name,
        )


class TodayBlockOut(BlockOut):
    safe_to_skip: bool | None  # BR-11; null when the block matches no subject
    subject_status: Status | None  # why a class is "attend": BELOW or EDGE


class TodayOut(BaseModel):
    day: date
    holiday: str | None  # set on an ERP or term holiday; `classes` is then empty
    classes: list[TodayBlockOut]


class HolidayOut(BaseModel):
    day: date
    name: str


class CalendarOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    from_: date = Field(alias="from")
    to: date
    classes: list[BlockOut]  # published classes only, never estimates (D-10)
    holidays: list[HolidayOut]


@router.get("/today")
async def get_today(session: CurrentSession, db: Db) -> TodayOut:
    result = await calendar.today(db, session.user_id)
    return TodayOut(
        day=result.day,
        holiday=result.holiday,
        classes=[
            TodayBlockOut(
                **BlockOut.of(c.block).model_dump(),
                safe_to_skip=c.safe_to_skip,
                subject_status=c.subject_status,
            )
            for c in result.classes
        ],
    )


@router.get("")
async def get_calendar(
    session: CurrentSession,
    db: Db,
    first: Annotated[date, Query(alias="from")],
    last: Annotated[date, Query(alias="to")],
) -> CalendarOut:
    result = await calendar.between(db, session.user_id, first, last)
    return CalendarOut(
        from_=result.first,
        to=result.last,
        classes=[BlockOut.of(b) for b in result.classes],
        holidays=[HolidayOut(day=h.day, name=h.name) for h in result.holidays],
    )

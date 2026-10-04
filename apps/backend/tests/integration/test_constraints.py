"""Database rules from ARCHITECTURE §6 that must hold whatever the app does."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Table, delete, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.db.models import (
    AcademicTerm,
    Attendance,
    AttendanceSnapshot,
    AuditEvent,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
    SyncJob,
    TelegramLink,
    TermHoliday,
    User,
    UserActivityDay,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 5, 4, 0, tzinfo=UTC)
TODAY = date(2026, 10, 5)


def _table(model: type[Any]) -> Table:
    table: Table = model.__table__
    return table


async def _user(conn: AsyncConnection, name: str = "student") -> uuid.UUID:
    user_id = uuid.uuid4()
    await conn.execute(
        insert(_table(User)).values(
            id=user_id,
            username=f"{name}-{user_id.hex[:8]}",
            email=f"{user_id.hex}@example.test",
            password_hash="not-a-real-hash",
        )
    )
    return user_id


async def _subject(conn: AsyncConnection, user_id: uuid.UUID, code: str = "CS101") -> uuid.UUID:
    subject_id = uuid.uuid4()
    await conn.execute(
        insert(_table(Subject)).values(
            id=subject_id, user_id=user_id, course_code=code, name="Course", semester_no=3
        )
    )
    return subject_id


async def _rejected(engine: AsyncEngine, statement: Any, *, setup_subject: bool = False) -> None:
    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            user_id = await _user(conn)
            values = {"user_id": user_id}
            if setup_subject:
                values["subject_id"] = await _subject(conn, user_id)
            with pytest.raises(IntegrityError):
                await conn.execute(statement(values))
        finally:
            await trans.rollback()


async def test_target_pct_must_be_50_to_95(engine: AsyncEngine) -> None:  # ARCH §6
    async with engine.connect() as conn:
        trans = await conn.begin()
        with pytest.raises(IntegrityError):
            await conn.execute(
                insert(_table(User)).values(
                    id=uuid.uuid4(),
                    username="low",
                    email="low@example.test",
                    password_hash="x",
                    target_pct=49,
                )
            )
        await trans.rollback()


async def test_username_must_be_lowercase(engine: AsyncEngine) -> None:  # ARCH §6
    async with engine.connect() as conn:
        trans = await conn.begin()
        with pytest.raises(IntegrityError):
            await conn.execute(
                insert(_table(User)).values(
                    id=uuid.uuid4(), username="Student", email="s@example.test", password_hash="x"
                )
            )
        await trans.rollback()


async def test_total_cannot_be_below_present(engine: AsyncEngine) -> None:  # ARCH §6
    await _rejected(
        engine,
        lambda v: insert(_table(Attendance)).values(
            subject_id=v["subject_id"], present=10, total=9, synced_at=NOW
        ),
        setup_subject=True,
    )


async def test_course_code_unique_per_user(engine: AsyncEngine) -> None:  # ARCH §6
    await _rejected(
        engine,
        lambda v: insert(_table(Subject)).values(
            [
                {
                    "id": uuid.uuid4(),
                    "user_id": v["user_id"],
                    "course_code": "CS1",
                    "name": "A",
                    "semester_no": 3,
                },
                {
                    "id": uuid.uuid4(),
                    "user_id": v["user_id"],
                    "course_code": "CS1",
                    "name": "B",
                    "semester_no": 3,
                },
            ]
        ),
    )


async def test_class_must_end_after_it_starts(engine: AsyncEngine) -> None:  # ARCH §6
    await _rejected(
        engine,
        lambda v: insert(_table(CalendarEntry)).values(
            id=uuid.uuid4(),
            user_id=v["user_id"],
            day=TODAY,
            erp_time_table_id="1",
            label="CS101",
            starts_at=NOW,
            ends_at=NOW,
        ),
    )


async def test_sync_job_status_is_one_of_the_known_values(engine: AsyncEngine) -> None:  # ARCH §6
    await _rejected(
        engine,
        lambda v: insert(_table(SyncJob)).values(
            id=uuid.uuid4(), user_id=v["user_id"], kind="sync", trigger="manual", status="done"
        ),
    )


async def test_deleting_a_user_removes_their_data(engine: AsyncEngine) -> None:  # ARCH §6
    async with engine.connect() as conn:
        trans = await conn.begin()
        user_id = await _user(conn)
        subject_id = await _subject(conn, user_id)
        await conn.execute(
            insert(_table(Attendance)).values(
                subject_id=subject_id, present=8, total=10, synced_at=NOW
            )
        )
        await conn.execute(
            insert(_table(ErpLink)).values(
                user_id=user_id,
                erp_username="u",
                erp_user_id=user_id.hex,
                erp_student_id="s",
                status="active",
            )
        )
        await conn.execute(
            insert(_table(TelegramLink)).values(user_id=user_id, chat_id=int(user_id.int % 10**12))
        )
        await conn.execute(
            insert(_table(AttendanceSnapshot)).values(user_id=user_id, day=TODAY, totals=[])
        )
        await conn.execute(
            insert(_table(CalendarEntry)).values(
                id=uuid.uuid4(),
                user_id=user_id,
                day=TODAY,
                subject_id=subject_id,
                erp_time_table_id="1",
                label="CS101",
                starts_at=NOW,
                ends_at=NOW + timedelta(hours=1),
            )
        )
        await conn.execute(insert(_table(Holiday)).values(user_id=user_id, day=TODAY))
        await conn.execute(
            insert(_table(SyncJob)).values(
                id=uuid.uuid4(), user_id=user_id, kind="sync", trigger="manual", status="queued"
            )
        )
        await conn.execute(insert(_table(UserActivityDay)).values(user_id=user_id, day=TODAY))
        audit_id = uuid.uuid4()
        await conn.execute(
            insert(_table(AuditEvent)).values(id=audit_id, user_id=user_id, action="login")
        )

        await conn.execute(delete(_table(User)).where(_table(User).c.id == user_id))

        for model in (
            Subject,
            ErpLink,
            TelegramLink,
            AttendanceSnapshot,
            CalendarEntry,
            Holiday,
            SyncJob,
            UserActivityDay,
        ):
            count = await conn.scalar(
                select(func.count())
                .select_from(_table(model))
                .where(_table(model).c.user_id == user_id)
            )
            assert count == 0, model.__tablename__
        assert (
            await conn.scalar(
                select(func.count())
                .select_from(_table(Attendance))
                .where(_table(Attendance).c.subject_id == subject_id)
            )
            == 0
        )
        # Audit events outlive the user, without the link to them.
        assert (
            await conn.scalar(
                select(_table(AuditEvent).c.user_id).where(_table(AuditEvent).c.id == audit_id)
            )
            is None
        )
        await trans.rollback()


async def test_deleting_a_term_removes_its_holidays(engine: AsyncEngine) -> None:  # ARCH §6
    async with engine.connect() as conn:
        trans = await conn.begin()
        term_id = uuid.uuid4()
        await conn.execute(
            insert(_table(AcademicTerm)).values(
                id=term_id, semester_no=3, starts_on=date(2026, 8, 1), ends_on=date(2026, 12, 15)
            )
        )
        await conn.execute(
            insert(_table(TermHoliday)).values(
                term_id=term_id, day=date(2026, 10, 2), name="Holiday"
            )
        )
        await conn.execute(delete(_table(AcademicTerm)).where(_table(AcademicTerm).c.id == term_id))
        assert (
            await conn.scalar(
                select(func.count())
                .select_from(_table(TermHoliday))
                .where(_table(TermHoliday).c.term_id == term_id)
            )
            == 0
        )
        await trans.rollback()

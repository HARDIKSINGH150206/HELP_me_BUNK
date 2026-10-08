"""The sync integrity pipeline on a real Postgres and Redis (SRS SYNC-04, SYNC-05, 6.3, REL-03).

The ERP is `tools/mock-erp` served in-process (`erp_support.py`); helpers come
from `test_erp_jobs.py`. The clock is 5 Oct 2026, 09:30 IST
(`fake_clock`), inside the fixtures' published weeks. Nothing here calls a real
ERP (CLAUDE.md hard rule 2).
"""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.attendance import rules
from app.db.models import (
    AcademicTerm,
    Attendance,
    AttendanceSnapshot,
    CalendarEntry,
    ErpLink,
    Holiday,
    Subject,
)
from app.erp.errors import ErpSessionExpired
from app.jobs import erp as jobs
from app.services import sync
from tests.integration.conftest import FakeClock
from tests.integration.erp_support import MOCK_ERP, make_ctx
from tests.integration.test_erp_jobs import (
    USERNAME,
    erp_link,
    job,
    new_job,
    new_user,
    ok_calls,
    run_link,
    stats,
)

pytestmark = pytest.mark.integration

FIXTURES = MOCK_ERP.parent / "fixtures"
TODAY = date(2026, 10, 5)  # fake_clock
WINDOW_START = date(2026, 9, 21)  # 14 days before TODAY (BR-08, A-48)


@pytest.fixture
def ctx(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    """[stored] mode, so a sync can log in again after a scenario switch."""
    return make_ctx("stored", sessions, redis, erp_app, monkeypatch)


@pytest.fixture(autouse=True)
def _clock(fake_clock: FakeClock) -> FakeClock:
    return fake_clock


@pytest.fixture
async def term(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[None]:
    """A current term for semester 5, ending 20 Dec; removed after (the table is shared)."""
    term_id = uuid.uuid4()
    async with sessions.begin() as db:
        db.add(
            AcademicTerm(
                id=term_id, semester_no=5, starts_on=date(2026, 8, 1), ends_on=date(2026, 12, 20)
            )
        )
    yield
    async with sessions.begin() as db:
        await db.execute(delete(AcademicTerm).where(AcademicTerm.id == term_id))


def fixture(scenario: str, name: str) -> Any:
    return json.loads((FIXTURES / scenario / name).read_text())


def expected_attendance(scenario: str) -> dict[str, tuple[int, int]]:
    rows = fixture(scenario, "attendance-summary.json")["data"]["details"]
    return {r["course_code"].strip(): (r["present"], r["total"]) for r in rows}


def expected_classes(scenario: str, months: list[str]) -> set[tuple[date, str]]:
    """Active classes, one per (day, time_table_id) (BR-07), counted independently."""
    out: set[tuple[date, str]] = set()
    for month in months:
        for day in fixture(scenario, f"calendar-month-{month}.json")["data"]:
            for e in day:
                if e.get("holiday_name") is None and e["active"]:
                    out.add((date.fromisoformat(e["date_of_class"]), str(e["time_table_id"])))
    return out


async def use_scenario(admin: httpx.AsyncClient, scenario: str) -> None:
    """The mock binds a scenario at login, so its tokens are expired too: the
    next sync gets a 401 and logs in again ([stored], ERP-11)."""
    (await admin.post("/__admin/users", json={USERNAME: scenario})).raise_for_status()
    (await admin.post("/__admin/expire-tokens")).raise_for_status()


async def link_user(ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    user_id = await new_user(sessions)
    job_id = await new_job(sessions, user_id)
    await run_link(ctx, user_id, job_id)
    assert (await job(sessions, job_id)).status == "succeeded"
    return user_id


async def run_sync(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> tuple[str, str | None]:
    job_id = await new_job(sessions, user_id, kind="sync")
    await jobs.sync_user(ctx, str(job_id), str(user_id))
    row = await job(sessions, job_id)
    return row.status, row.error_code


async def direct_sync(ctx: dict[str, Any], user_id: uuid.UUID) -> sync.SyncResult:
    return await sync.sync(ctx["sessions"], ctx["creds"], ctx["client"], user_id)


async def attendance(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> dict[str, tuple[int, int]]:
    async with sessions() as db:
        rows = await db.execute(
            select(Subject.course_code, Attendance.present, Attendance.total)
            .join(Attendance, Attendance.subject_id == Subject.id)
            .where(Subject.user_id == user_id)
        )
    return {code: (p, t) for code, p, t in rows.tuples()}


async def calendar(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> list[CalendarEntry]:
    async with sessions() as db:
        rows = await db.scalars(select(CalendarEntry).where(CalendarEntry.user_id == user_id))
    return list(rows)


async def holidays(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> set[date]:
    async with sessions() as db:
        return set(await db.scalars(select(Holiday.day).where(Holiday.user_id == user_id)))


async def stored_state(sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID) -> Any:
    """Everything a sync writes except `erp_links`, for before/after comparisons."""
    async with sessions() as db:
        snapshots = list(
            (
                await db.execute(
                    select(AttendanceSnapshot.day, AttendanceSnapshot.totals).where(
                        AttendanceSnapshot.user_id == user_id
                    )
                )
            ).tuples()
        )
    entries = sorted(
        (e.day, e.erp_time_table_id, e.label, e.subject_id, e.starts_at, e.ends_at)
        for e in await calendar(sessions, user_id)
    )
    return (
        await attendance(sessions, user_id),
        entries,
        sorted(await holidays(sessions, user_id)),
        snapshots,
    )


# ---- SYNC-04: what a sync writes ----------------------------------------------------


async def test_link_writes_subjects_attendance_calendar_holidays_and_snapshot(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # SYNC-04, BR-07, SRS 6.3 rule 5
    user_id = await link_user(ctx, sessions)

    expected = expected_attendance("normal")
    assert await attendance(sessions, user_id) == expected  # course codes trimmed
    entries = await calendar(sessions, user_id)
    assert {(e.day, e.erp_time_table_id) for e in entries} == expected_classes(
        "normal", ["2026-09", "2026-10"]
    )
    assert all(e.ends_at > e.starts_at for e in entries)
    async with sessions() as db:
        subject_ids = dict(
            list((await db.execute(select(Subject.course_code, Subject.id))).tuples())
        )
        snapshot = await db.get(AttendanceSnapshot, (user_id, TODAY))
        link = await db.get(ErpLink, user_id)
    for e in entries:
        assert e.subject_id == subject_ids.get(e.label)
    assert await holidays(sessions, user_id) == {date(2026, 10, 2)}
    assert snapshot is not None
    assert snapshot.totals == [
        {"course_code": code, "present": p, "total": t} for code, (p, t) in sorted(expected.items())
    ]
    assert link is not None and link.last_ok_at is not None
    assert (link.anomaly_hash, link.anomaly_count, link.semester_no) == (None, 0, 5)


async def test_a_fault_after_the_first_write_leaves_the_previous_data(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # SYNC-04, REL-03
    user_id = await link_user(ctx, sessions)
    before = await stored_state(sessions, user_id)
    link_before = await erp_link(sessions, user_id)
    await use_scenario(admin, "below-75")

    def failing_insert(table: Any) -> Any:
        if table is CalendarEntry:  # subjects and attendance are already written
            raise RuntimeError("injected fault")
        return pg_insert(table)

    monkeypatch.setattr(sync, "insert", failing_insert)
    assert await run_sync(ctx, sessions, user_id) == ("failed", "INTERNAL_ERROR")

    assert await stored_state(sessions, user_id) == before
    link_after = await erp_link(sessions, user_id)
    assert link_before is not None and link_after is not None
    assert link_after.last_ok_at == link_before.last_ok_at


# ---- SYNC-05: data that fails validation is not written -----------------------------


@pytest.mark.parametrize(
    ("scenario", "code"),
    [("invalid-data", "ERP_DATA_INVALID"), ("changed-shape", "ERP_SCHEMA_CHANGED")],
)
async def test_bad_erp_data_changes_nothing(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    scenario: str,
    code: str,
) -> None:  # SYNC-05, REL-03, SRS 6.3 rules 1-2
    user_id = await link_user(ctx, sessions)
    before = await stored_state(sessions, user_id)
    await use_scenario(admin, scenario)

    assert await run_sync(ctx, sessions, user_id) == ("failed", code)
    assert await stored_state(sessions, user_id) == before
    link = await erp_link(sessions, user_id)
    assert link is not None and (link.anomaly_hash, link.anomaly_count) == (None, 0)


async def test_bad_data_on_link_stores_no_link(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], admin: httpx.AsyncClient
) -> None:  # SYNC-05, A-21
    await use_scenario(admin, "invalid-data")
    user_id = await new_user(sessions)
    job_id = await new_job(sessions, user_id)
    await run_link(ctx, user_id, job_id)

    assert (await job(sessions, job_id)).error_code == "ERP_DATA_INVALID"
    assert await erp_link(sessions, user_id) is None
    assert await attendance(sessions, user_id) == {}


# ---- SRS 6.3 rule 4: anomalies against the previous sync ----------------------------


async def make_previous_total_higher(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, code: str, by: int
) -> None:
    """Raise a stored T so the next normal payload looks like a drop of `by`."""
    async with sessions.begin() as db:
        subject_id = await db.scalar(
            select(Subject.id).where(Subject.user_id == user_id, Subject.course_code == code)
        )
        await db.execute(
            update(Attendance)
            .where(Attendance.subject_id == subject_id)
            .values(total=Attendance.total + by)
        )


async def test_the_same_anomaly_is_rejected_twice_then_accepted(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # SRS 6.3 rule 4, SYNC-05
    user_id = await link_user(ctx, sessions)
    await make_previous_total_higher(sessions, user_id, "BCS501", 6)
    before = await stored_state(sessions, user_id)

    for count in (1, 2):
        assert await run_sync(ctx, sessions, user_id) == ("failed", "ERP_DATA_INVALID")
        link = await erp_link(sessions, user_id)
        assert link is not None and link.anomaly_count == count and link.anomaly_hash
        assert await stored_state(sessions, user_id) == before  # the counters are the only write

    assert await run_sync(ctx, sessions, user_id) == ("succeeded", None)
    link = await erp_link(sessions, user_id)
    assert link is not None and (link.anomaly_hash, link.anomaly_count) == (None, 0)
    assert await attendance(sessions, user_id) == expected_attendance("normal")


async def test_a_drop_of_five_is_not_an_anomaly(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # SRS 6.3 rule 4
    user_id = await link_user(ctx, sessions)
    await make_previous_total_higher(sessions, user_id, "BCS501", 5)
    assert await run_sync(ctx, sessions, user_id) == ("succeeded", None)


async def test_a_different_anomaly_restarts_the_count(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], admin: httpx.AsyncClient
) -> None:  # SRS 6.3 rule 4
    user_id = await link_user(ctx, sessions)
    await make_previous_total_higher(sessions, user_id, "BCS501", 6)
    assert await run_sync(ctx, sessions, user_id) == ("failed", "ERP_DATA_INVALID")
    first = await erp_link(sessions, user_id)

    await use_scenario(admin, "below-75")  # still anomalous, different counts
    assert await run_sync(ctx, sessions, user_id) == ("failed", "ERP_DATA_INVALID")
    second = await erp_link(sessions, user_id)
    assert first is not None and second is not None
    assert second.anomaly_count == 1 and second.anomaly_hash != first.anomaly_hash


async def test_a_new_semester_skips_rule_4_and_drops_stale_subjects(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], admin: httpx.AsyncClient
) -> None:  # SRS 6.3 rule 4, A-33
    user_id = await link_user(ctx, sessions)
    await make_previous_total_higher(sessions, user_id, "BCS501", 50)
    await use_scenario(admin, "new-semester")

    assert await run_sync(ctx, sessions, user_id) == ("succeeded", None)
    assert await attendance(sessions, user_id) == expected_attendance("new-semester")
    link = await erp_link(sessions, user_id)
    assert link is not None and link.semester_no == 6
    async with sessions() as db:
        semesters = set(
            await db.scalars(select(Subject.semester_no).where(Subject.user_id == user_id))
        )
    assert semesters == {6}


# ---- Student reference and calendar months (A-33, A-36, A-48) ----------------------


async def test_calendar_calls_reuse_the_refreshed_reference(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], admin: httpx.AsyncClient
) -> None:  # A-33, A-48
    user_id = await link_user(ctx, sessions)
    async with sessions.begin() as db:
        await db.execute(
            update(ErpLink).where(ErpLink.user_id == user_id).values(erp_student_id="999")
        )
    before = await stats(admin)

    assert await run_sync(ctx, sessions, user_id) == ("succeeded", None)
    calls = ok_calls(await stats(admin)) - ok_calls(before)
    # One refresh; the calendar months use the id it returned, so none of them 404s.
    assert calls == {"student_details": 1, "attendance": 1, "calendar_month": 2}
    link = await erp_link(sessions, user_id)
    assert link is not None and link.erp_student_id != "999"


@pytest.mark.usefixtures("term")
async def test_holiday_only_months_are_fetched_to_the_term_end(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession], admin: httpx.AsyncClient
) -> None:  # ARCHITECTURE §8.2 step 4, OPS-07
    before = await stats(admin)
    user_id = await link_user(ctx, sessions)

    calls = ok_calls(await stats(admin)) - ok_calls(before)
    assert calls["calendar_month"] == 4  # Sep, Oct; Nov and Dec for holidays only
    assert await holidays(sessions, user_id) == {
        date(2026, 10, 2),
        date(2026, 11, 1),
        date(2026, 11, 9),
        date(2026, 12, 25),
    }
    assert {e.day.month for e in await calendar(sessions, user_id)} == {9, 10}


async def test_the_pattern_window_is_refreshed_and_older_days_only_gain_missing_rows(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # A-48, SRS 6.3 rule 5
    user_id = await link_user(ctx, sessions)
    entries = sorted(await calendar(sessions, user_id), key=lambda e: (e.day, e.starts_at))
    frozen = [e for e in entries if e.day < WINDOW_START]
    removed, edited = frozen[0], frozen[1]
    recent = next(e for e in entries if WINDOW_START <= e.day < TODAY)
    async with sessions.begin() as db:
        await db.execute(delete(CalendarEntry).where(CalendarEntry.id == removed.id))
        # A row older than the window that the ERP now sends differently is kept;
        # one inside the window is refreshed from the ERP.
        for row in (edited, recent):
            await db.execute(
                update(CalendarEntry)
                .where(CalendarEntry.id == row.id)
                .values(label="OLDCODE", subject_id=None)
            )
        # A future row the ERP no longer sends is removed.
        await db.execute(
            insert(CalendarEntry).values(
                id=uuid.uuid4(),
                user_id=user_id,
                day=date(2026, 10, 20),
                erp_time_table_id="999999",
                label="GONE",
                starts_at=edited.starts_at.replace(day=20, month=10),
                ends_at=edited.ends_at.replace(day=20, month=10),
            )
        )

    assert await run_sync(ctx, sessions, user_id) == ("succeeded", None)
    after = {(e.day, e.erp_time_table_id): e for e in await calendar(sessions, user_id)}
    assert (removed.day, removed.erp_time_table_id) in after
    assert after[(edited.day, edited.erp_time_table_id)].label == "OLDCODE"
    refreshed = after[(recent.day, recent.erp_time_table_id)]
    assert (refreshed.label, refreshed.subject_id) == (recent.label, recent.subject_id)
    assert (date(2026, 10, 20), "999999") not in after
    assert set(after) == expected_classes("normal", ["2026-09", "2026-10"])


async def test_unmatched_blocks_are_stored_and_matched_later(
    ctx: dict[str, Any], sessions: async_sessionmaker[AsyncSession]
) -> None:  # SRS 6.3 rule 5
    user_id = await link_user(ctx, sessions)
    entry = next(e for e in await calendar(sessions, user_id) if e.day < TODAY)
    async with sessions.begin() as db:
        await db.execute(
            update(CalendarEntry).where(CalendarEntry.id == entry.id).values(subject_id=None)
        )
        await db.execute(
            insert(CalendarEntry).values(
                id=uuid.uuid4(),
                user_id=user_id,
                day=date(2026, 9, 1),
                erp_time_table_id="888888",
                label="NOSUCHCODE",
                starts_at=entry.starts_at,
                ends_at=entry.ends_at,
            )
        )

    assert await run_sync(ctx, sessions, user_id) == ("succeeded", None)
    after = {e.erp_time_table_id + e.day.isoformat(): e for e in await calendar(sessions, user_id)}
    assert after[entry.erp_time_table_id + entry.day.isoformat()].subject_id == entry.subject_id
    assert after["888888" + "2026-09-01"].subject_id is None


# ---- Races --------------------------------------------------------------------------


async def test_unlink_during_the_erp_calls_writes_nothing(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # SRS §7 (sync and unlink race)
    user_id = await link_user(ctx, sessions)
    before = await stored_state(sessions, user_id)
    await use_scenario(admin, "below-75")
    real_fetch = sync._fetch

    async def fetch_then_unlink(*args: Any) -> sync.Fetched:
        fetched = await real_fetch(*args)
        async with sessions.begin() as db:
            await db.execute(delete(ErpLink).where(ErpLink.user_id == user_id))
        return fetched

    monkeypatch.setattr(sync, "_fetch", fetch_then_unlink)
    with pytest.raises(ErpSessionExpired):
        await direct_sync(ctx, user_id)
    assert await stored_state(sessions, user_id) == before


# ---- Alert state (BOT-15 groundwork) -------------------------------------------------


def alerting(scenario: str) -> set[str]:
    return {
        code
        for code, (p, t) in expected_attendance(scenario).items()
        if rules.status(p, t) in (rules.Status.BELOW, rules.Status.EDGE)
    }


async def alerted_codes(
    sessions: async_sessionmaker[AsyncSession], result: sync.SyncResult
) -> set[str]:
    async with sessions() as db:
        ids = [a.subject_id for a in result.alerts]
        return set(await db.scalars(select(Subject.course_code).where(Subject.id.in_(ids))))


async def test_alerts_fire_once_per_entry_into_below_or_edge(
    ctx: dict[str, Any],
    sessions: async_sessionmaker[AsyncSession],
    admin: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:  # BOT-15, BOT-18
    user_id = await link_user(ctx, sessions)
    await use_scenario(admin, "below-75")
    newly = alerting("below-75") - alerting("normal")
    assert newly  # the fixture moves at least one subject into BELOW or EDGE

    first = await direct_sync(ctx, user_id)
    assert await alerted_codes(sessions, first) >= newly
    assert first.synced_at.timestamp() == fake_clock.now()

    second = await direct_sync(ctx, user_id)
    assert second.alerts == []  # same state: no repeat

    await use_scenario(admin, "normal")
    await direct_sync(ctx, user_id)
    await use_scenario(admin, "below-75")
    again = await direct_sync(ctx, user_id)
    assert await alerted_codes(sessions, again) >= newly  # left and re-entered

    async with sessions() as db:
        states = dict(
            list(
                (
                    await db.execute(
                        select(Subject.course_code, Subject.alert_state).where(
                            Subject.user_id == user_id
                        )
                    )
                ).tuples()
            )
        )
    for code, (p, t) in expected_attendance("below-75").items():
        assert states[code] == rules.status(p, t).value

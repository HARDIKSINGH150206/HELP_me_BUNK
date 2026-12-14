"""Bot replies built from the same services the API uses (SRS BOT-06, BOT-09, BOT-17;
UI-UX §6.2, §8).

Every number comes from `services/attendance.py` and `services/calendar.py`, which
call `app/attendance/` (CLAUDE.md hard rule 3): this module only lays them out.
Each builder returns the messages to send, in order; a reply longer than 25 lines
is split by status (UI-UX §6.3).
"""

import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attendance import rules
from app.attendance.projection import ProjectionStatus
from app.bot import templates as t
from app.core import clock
from app.core.errors import AppError
from app.db.models import User
from app.services import attendance, calendar

_STATUS_LABEL = {
    rules.Status.BELOW: "🔴 BELOW",
    rules.Status.EDGE: "🟡 EDGE ",
    rules.Status.OK: "🟢 OK   ",
    rules.Status.NO_CLASSES: "⚪ NONE ",
}


def day_label(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def updated_at(synced_at: datetime, now: datetime) -> str:
    """`10:30 AM`, `7:12 PM yesterday` or `Mon 5 Oct, 7:12 PM` (IST)."""
    local = synced_at.astimezone(clock.IST)
    time = t.time_ist(local.hour, local.minute)
    if local.date() == now.date():
        return time
    if local.date() == now.date() - timedelta(days=1):
        return f"{time} yesterday"
    return f"{day_label(local.date())}, {time}"


def stale_line(synced_at: datetime, now: datetime) -> str:
    hours = int((now - synced_at).total_seconds() // 3600)
    age = t.plural(hours, "hour") if hours < 48 else t.plural(hours // 24, "day")
    return f"⚠️ This data is {age} old. Tap 🔄 Sync to refresh."


def _hint(s: attendance.SubjectNow) -> str:
    if s.status is rules.Status.BELOW:
        return f"attend {s.must_attend} more"
    if s.status is rules.Status.EDGE:
        return "no skips left"
    if s.status is rules.Status.OK:
        return f"can skip {s.can_skip_now}"
    return "no classes yet"


async def _target(db: AsyncSession, user_id: uuid.UUID) -> int:
    target = await db.scalar(select(User.target_pct).where(User.id == user_id))
    return rules.DEFAULT_TARGET if target is None else target


async def current_or_next_step(
    db: AsyncSession, user_id: uuid.UUID, web_url: str
) -> tuple[attendance.Current, datetime] | str:
    """The current attendance and its sync time, or the BOT-17 next step when there is
    nothing to show."""
    try:
        cur = await attendance.current(db, user_id)
    except AppError as exc:
        if exc.code == "ERP_NOT_LINKED":
            return t.erp_not_linked(web_url)
        raise
    if cur.synced_at is None:
        return t.first_sync_running()
    if not cur.subjects:
        return t.no_subjects()
    return cur, cur.synced_at


async def status(db: AsyncSession, user_id: uuid.UUID, web_url: str) -> list[str]:
    """`/status` (BOT-06): the same data as `GET /attendance`."""
    ready = await current_or_next_step(db, user_id, web_url)
    if isinstance(ready, str):
        return [ready]
    cur, synced_at = ready
    now = clock.now_ist()
    names = t.short_names((s.course_code, s.name) for s in cur.subjects)
    width = max(len(names[s.course_code]) for s in cur.subjects)
    rows = [
        (
            s.status,
            f"{_STATUS_LABEL[s.status]}  {t.esc(names[s.course_code]).ljust(width)}  "
            f"{t.pct(s.percent_tenths):>6}  {s.present}/{s.total}  {_hint(s)}",
        )
        for s in cur.subjects
    ]
    head = [f"Attendance · updated {updated_at(synced_at, now)}"]
    if cur.stale:
        head.insert(0, stale_line(synced_at, now))
    tail = f"Overall {t.pct(cur.overall_tenths)} (for information only)"

    if len(head) + 1 + len(rows) + 2 <= t.MAX_LINES:
        return ["\n".join([*head, "", t.pre(r for _, r in rows), "", tail])]
    # Too long for one message: one message per status, in the API's order.
    messages: list[str] = []
    for status_ in _STATUS_LABEL:
        group = [r for st, r in rows if st is status_]
        for i in range(0, len(group), t.MAX_LINES - 4):
            chunk = group[i : i + t.MAX_LINES - 4]
            prefix = "\n".join(head) + "\n\n" if not messages else ""
            messages.append(prefix + t.pre(chunk))
    messages[-1] += "\n\n" + tail
    return messages


async def today(db: AsyncSession, user_id: uuid.UUID, web_url: str) -> list[str]:
    """`/today` (BOT-05; BR-11 marks from `services/calendar.today`)."""
    ready = await current_or_next_step(db, user_id, web_url)
    if isinstance(ready, str):
        return [ready]
    cur, synced_at = ready
    day = await calendar.today(db, user_id)
    header = f"Today · {day_label(day.day)}"
    if day.holiday is not None:
        return [f"No classes today: {t.esc(day.holiday)}."]
    if not day.classes:
        return ["No classes today."]
    target = await _target(db, user_id)
    names = t.short_names(
        (c.block.course_code, c.block.name or c.block.course_code) for c in day.classes
    )
    width = max(len(names[c.block.course_code]) for c in day.classes)
    lines = []
    for c in day.classes:
        if c.safe_to_skip is None:
            mark = ""
        elif c.safe_to_skip:
            mark = "✅ safe to skip"
        elif c.subject_status is rules.Status.BELOW:
            mark = f"❌ attend (below {target}%)"
        else:
            mark = "❌ attend (no skips left)"
        start = c.block.starts_at.astimezone(clock.IST)
        name = t.esc(names[c.block.course_code]).ljust(width)
        lines.append(f"{start:%H:%M}  {name}  {mark}".rstrip())
    stale = [stale_line(synced_at, clock.now_ist()), ""] if cur.stale else []
    return ["\n".join([*stale, header, "", t.pre(lines)])]


async def semester(db: AsyncSession, user_id: uuid.UUID, web_url: str) -> list[str]:
    """`/semester` (BOT-09): ATT-02."""
    ready = await current_or_next_step(db, user_id, web_url)
    if isinstance(ready, str):
        return [ready]
    sem = await attendance.semester(db, user_id)
    if sem.projection_status is ProjectionStatus.TERM_NOT_SET:
        return [t.term_not_set()]
    if sem.projection_status is ProjectionStatus.NOT_ENOUGH_TIMETABLE_DATA:
        return [t.not_enough_timetable()]
    if not sem.subjects:
        return [t.no_subjects()]
    target = await _target(db, user_id)
    names = t.short_names((s.course_code, s.name) for s in sem.subjects)
    width = max(len(names[s.course_code]) for s in sem.subjects)
    lines = []
    for s in sem.subjects:
        name = t.esc(names[s.course_code]).ljust(width)
        if s.remaining is None:
            lines.append(f"{name}  not on the timetable yet")
            continue
        left = f"about {t.plural(s.remaining, 'class', 'classes')} left"
        if s.skips_left_semester == "CANNOT_RECOVER":
            lines.append(f"{name}  {left} · ⚠️ can't reach {target}% even attending all")
        else:
            lines.append(f"{name}  {left} · can skip about {s.skips_left_semester}")
    end = sem.semester_end
    header = (
        f"Until semester end ({end.day} {end:%b}) · estimated from your weekly timetable"
        if end is not None
        else "Until semester end · estimated from your weekly timetable"
    )
    return ["\n".join([header, "", t.pre(lines)])]

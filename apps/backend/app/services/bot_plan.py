"""`/bunk` and `/plan` replies (SRS BOT-07, BOT-08, ATT-03; UI-UX §6.2; A-61).

Results come from `services/attendance.simulate_subject` / `simulate_range`, the
same code as `POST /attendance/simulate`; this module only lays them out.
"""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.attendance import rules
from app.attendance.projection import ProjectionStatus
from app.bot import dates, parser
from app.bot import templates as t
from app.bot.subjects import SubjectChoice, match
from app.core import clock
from app.core.errors import AppError
from app.services import attendance
from app.services.bot_replies import current_or_next_step, day_label

Keyboard = dict[str, Any] | None


@dataclass(frozen=True)
class Out:
    """One message; `keyboard` None means the persistent menu (BOT-05)."""

    text: str
    keyboard: Keyboard = None


_EMOJI = {
    rules.Status.OK: "🟢",
    rules.Status.EDGE: "🟡",
    rules.Status.BELOW: "🔴",
    rules.Status.NO_CLASSES: "⚪",
}


def _choices(cur: attendance.Current) -> list[SubjectChoice]:
    names = t.short_names((s.course_code, s.name) for s in cur.subjects)
    return [
        SubjectChoice(s.subject_id, s.course_code, s.name, names[s.course_code])
        for s in sorted(cur.subjects, key=lambda s: names[s.course_code].casefold())
    ]


async def choices_for(db: AsyncSession, user_id: uuid.UUID) -> list[SubjectChoice]:
    """The student's subjects with the short names the bot shows; empty before the
    first sync or without an ERP link (the builders then give the BOT-17 step)."""
    try:
        cur = await attendance.current(db, user_id)
    except AppError:
        return []
    return _choices(cur)


def _bunk_data(subject_id: uuid.UUID, day: date | None) -> str:
    return f"bk:{subject_id.hex}" + (f":{day:%Y%m%d}" if day is not None else "")


def parse_bunk_data(data: str) -> tuple[uuid.UUID, date | None] | None:
    parts = data.split(":")
    if parts[0] != "bk" or len(parts) not in (2, 3):
        return None
    try:
        subject_id = uuid.UUID(hex=parts[1])
        day = None
        if len(parts) == 3:
            p = parts[2]
            day = date(int(p[:4]), int(p[4:6]), int(p[6:8]))
    except ValueError:
        return None
    return subject_id, day


def _picker(choices: list[SubjectChoice], day: date | None) -> dict[str, Any]:
    return t.inline(t.pairs([(c.short, _bunk_data(c.subject_id, day)) for c in choices]))


async def _ready(db: AsyncSession, user_id: uuid.UUID, web_url: str) -> attendance.Current | Out:
    ready = await current_or_next_step(db, user_id, web_url)
    return Out(ready) if isinstance(ready, str) else ready[0]


async def bunk_command(db: AsyncSession, user_id: uuid.UUID, web_url: str, arg: str) -> list[Out]:
    """`/bunk` and `/bunk <subject> [today|tomorrow|<weekday>|<dd-mm>]` (BOT-07)."""
    cur = await _ready(db, user_id, web_url)
    if isinstance(cur, Out):
        return [cur]
    choices = _choices(cur)
    words = arg.split()
    if not words:
        return [Out(t.which_subject(), _picker(choices, None))]
    day = dates.parse_day(words[-1], clock.now_ist().date()) if len(words) > 1 else None
    query = " ".join(words[:-1] if day is not None else words)
    found = match(query, choices)
    if not found:
        return [Out(t.unknown_subject(query), _picker(choices, day))]
    if len(found) > 1:
        return [Out(t.which_one(), _picker(found, day))]
    return await bunk_result(db, user_id, web_url, found[0].subject_id, day)


async def subject_picker(db: AsyncSession, user_id: uuid.UUID, web_url: str) -> list[Out]:
    """The [Another subject] button."""
    return await bunk_command(db, user_id, web_url, "")


async def bunk_result(
    db: AsyncSession, user_id: uuid.UUID, web_url: str, subject_id: uuid.UUID, day: date | None
) -> list[Out]:
    """ATT-03 for one subject: its next class, or all its classes on `day`."""
    cur = await _ready(db, user_id, web_url)
    if isinstance(cur, Out):
        return [cur]
    choice = next((c for c in _choices(cur) if c.subject_id == subject_id), None)
    before = next((s for s in cur.subjects if s.subject_id == subject_id), None)
    if choice is None or before is None:
        return [Out("That subject is no longer on your list. Tap 🎯 Bunk to pick again.")]
    today = clock.now_ist().date()
    tomorrow = today + timedelta(days=1)
    buttons = t.inline(
        [
            [
                ("Tomorrow's classes", _bunk_data(subject_id, tomorrow)),
                ("Another subject", "bkl"),
            ]
        ]
    )
    name = t.esc(choice.short)
    try:
        if day is None:
            sim = await attendance.simulate_subject(db, user_id, subject_id, 1)
        else:
            sim = await attendance.simulate_range(db, user_id, day, day)
    except AppError as exc:
        if exc.code != "VALIDATION_ERROR":
            raise
        return [Out(t.esc(exc.message), buttons)]
    result = next((r for r in sim.results if r.subject_id == subject_id), None)
    if result is None:  # only a day can have none: simulate_subject always returns it
        on = f" on {day_label(day)}" if day is not None else ""
        return [Out(f"No {name} classes{on}.", buttons)]

    after = result.after
    k = result.classes_missed
    when = ""
    if day is not None:
        when = f" on {day_label(day)}" + (f" ({k} classes)" if k > 1 else "")
    change = (
        f"{t.pct(result.before_tenths)} → {t.pct(after.display_tenths)} "
        f"({after.present}/{after.total})"
    )
    target = sim.target_pct
    if after.status in (rules.Status.OK, rules.Status.EDGE, rules.Status.NO_CLASSES):
        lines = [f"✅ Safe to skip {name}{when}.", change]
        lines.append(
            f"You can still skip {after.can_skip_now} more after this."
            if after.can_skip_now > 0
            else "No skips left after this."
        )
    else:
        why = (
            f"It's already below {target}%."
            if before.status is rules.Status.BELOW
            else f"It would take you below {target}%."
        )
        classes = (
            f"next {name} class"
            if after.must_attend == 1
            else f"next {after.must_attend} {name} classes"
        )
        lines = [
            f"❌ Not safe to skip {name}{when}. {why}",
            change,
            f"You'd then need to attend the {classes} to get back to {target}%.",
        ]
        if after.recovery_possible is False:
            lines.append("That's more classes than are left this semester.")
    return [Out("\n".join(lines), buttons)]


def plan_picker() -> list[Out]:
    """`/plan` (BOT-08)."""
    presets = [(label, f"pl:{key}") for key, label in dates.PLAN_PRESETS.items()]
    rows = [*t.pairs(presets), [("Pick dates", "pl:pick")]]
    return [Out(t.which_days(), t.inline(rows))]


async def plan_preset(db: AsyncSession, user_id: uuid.UUID, web_url: str, preset: str) -> list[Out]:
    if preset == "pick":
        return [Out(t.pick_dates())]
    span = dates.preset_range(preset, clock.now_ist().date())
    if span is None:
        return plan_picker()
    return await plan_result(db, user_id, web_url, *span)


async def plan_command(db: AsyncSession, user_id: uuid.UUID, web_url: str, arg: str) -> list[Out]:
    """`/plan` or `/plan 10-10 to 12-10`."""
    if not arg.strip():
        return plan_picker()
    span = dates.parse_range(arg, clock.now_ist().date())
    if span is None:
        return [Out(t.pick_dates())]
    return await plan_result(db, user_id, web_url, *span)


def _span(first: date, last: date) -> str:
    return day_label(first) if first == last else f"{day_label(first)} \u2013 {day_label(last)}"


async def plan_result(
    db: AsyncSession, user_id: uuid.UUID, web_url: str, first: date, last: date
) -> list[Out]:
    """ATT-03 range result (BOT-08, BR-12)."""
    cur = await _ready(db, user_id, web_url)
    if isinstance(cur, Out):
        return [cur]
    try:
        sim = await attendance.simulate_range(db, user_id, first, last)
    except AppError as exc:
        if exc.code != "VALIDATION_ERROR":
            raise
        return [Out(t.esc(exc.message))]
    header = f"Plan: {_span(first, last)}"
    if not sim.results:
        return [Out(f"{header}\nNo classes on these days.")]
    names = t.short_names(
        [(r.course_code, r.name) for r in sim.results]
        + [(u.course_code, u.name) for u in sim.unaffected]
    )
    width = max(len(names[r.course_code]) for r in sim.results)
    rows = []
    for r in sim.results:
        a = r.after
        if a.status is rules.Status.BELOW:
            hint = (
                "can't recover" if a.recovery_possible is False else f"attend {a.must_attend} after"
            )
        else:
            hint = a.status.value
        name = t.esc(names[r.course_code]).ljust(width)
        rows.append(
            f"{_EMOJI[a.status]} {name}  miss {r.classes_missed}  "
            f"{t.pct(r.before_tenths)} → {t.pct(a.display_tenths)}  {hint}"
        )
    s = sim.summary
    lines = [
        header,
        f"{s.stay_ok} of {t.plural(s.total_affected, 'subject')} stay above {sim.target_pct}%.",
        "",
        t.pre(rows),
    ]
    if sim.unaffected:
        lines += [
            "",
            "No classes: " + ", ".join(t.esc(names[u.course_code]) for u in sim.unaffected),
        ]
    if sim.projection_status is ProjectionStatus.TERM_NOT_SET:
        lines += ["", f"Recovery: {t.term_not_set()}"]
    elif sim.projection_status is ProjectionStatus.NOT_ENOUGH_TIMETABLE_DATA:
        lines += ["", f"Recovery: {t.not_enough_timetable()}"]
    return [Out("\n".join(lines))]


async def free_bunk(
    db: AsyncSession, user_id: uuid.UUID, web_url: str, intent: parser.Intent
) -> list[Out]:
    """A free-text bunk question (BOT-11; UI-UX §6.2): one block per subject, covering
    that subject's classes on the day named, or its next class; then a "Which one did
    you mean?" for each ambiguous mention."""
    if not intent.subjects and not intent.ambiguous:
        cur = await _ready(db, user_id, web_url)
        if isinstance(cur, Out):
            return [cur]
        return [Out(t.which_subject(), _picker(_choices(cur), intent.day))]
    out: list[Out] = []
    for subject in intent.subjects:
        out += await bunk_result(db, user_id, web_url, subject.subject_id, intent.day)
    for group in intent.ambiguous:
        out.append(Out(t.which_one(), _picker(group, intent.day)))
    return out

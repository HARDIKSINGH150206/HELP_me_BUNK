"""Bot message text and keyboards (UI-UX §6; SRS BOT-05).

Messages are sent in HTML parse mode (A-60). Everything that comes from the ERP
or a user (subject and holiday names) goes through `esc`; our own copy contains
no `<`, `>` or `&` except the tags we mean. Formatting only: every number here
was computed in `app/attendance/` (CLAUDE.md hard rule 3).
"""

import html
import re
from collections.abc import Iterable
from typing import Any, Final

# --- Persistent menu (UI-UX §6.1) -----------------------------------------------------

MENU_ROWS: Final = (
    ("📊 Status", "📅 Today"),
    ("🎯 Bunk", "🗓 Plan"),
    ("📈 Semester", "🔄 Sync"),
)
# Button labels are understood exactly like the commands (UI-UX §6.1).
MENU_COMMANDS: Final = {
    "📊 Status": "/status",
    "📅 Today": "/today",
    "🎯 Bunk": "/bunk",
    "🗓 Plan": "/plan",
    "📈 Semester": "/semester",
    "🔄 Sync": "/sync",
}


def menu() -> dict[str, Any]:
    """The reply keyboard every linked-chat reply ends with (BOT-05)."""
    return {
        "keyboard": [[{"text": label} for label in row] for row in MENU_ROWS],
        "resize_keyboard": True,
        "is_persistent": True,
    }


# --- Helpers ------------------------------------------------------------------------------

MAX_LINES: Final = 25  # UI-UX §6.3
_STOPWORDS: Final = frozenset({"of", "and", "&", "in", "the", "to", "for", "with", "a", "an", "on"})
_SUFFIX: Final = re.compile(r"^(?:[IVX]+|\d+)$")
SHORT_MAX: Final = 10


def esc(value: str) -> str:
    return html.escape(value, quote=False)


def pct(tenths: int | None) -> str:
    """`743` → `74.3%`; None (no classes yet) → `-`."""
    return "-" if tenths is None else f"{tenths // 10}.{tenths % 10}%"


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _acronym(name: str) -> str:
    words = [w for w in re.split(r"[\s/,\-]+", name) if w]
    suffix = words.pop() if len(words) > 1 and _SUFFIX.match(words[-1]) else None
    letters = "".join(
        w[0].upper() for w in words if w.casefold() not in _STOPWORDS and w[0].isalnum()
    )
    return f"{letters}-{suffix}" if suffix else letters


def short_names(subjects: Iterable[tuple[str, str]]) -> dict[str, str]:
    """`{course_code: short name}` (UI-UX §6.3): the name if it is 10 characters or
    fewer, else its acronym; the course code when the acronym is too short or two
    subjects would share it."""
    pairs = list(subjects)
    first = {code: (name if len(name) <= SHORT_MAX else _acronym(name)) for code, name in pairs}
    seen: dict[str, int] = {}
    for short in first.values():
        seen[short.casefold()] = seen.get(short.casefold(), 0) + 1
    return {
        code: (short if len(short) >= 2 and seen[short.casefold()] == 1 else code)
        for code, short in first.items()
    }


def time_ist(hour: int, minute: int) -> str:
    """`14, 5` → `2:05 PM`."""
    suffix = "AM" if hour < 12 else "PM"
    return f"{(hour % 12) or 12}:{minute:02d} {suffix}"


def pre(lines: Iterable[str]) -> str:
    return "<pre>" + "\n".join(lines) + "</pre>"


# --- Fixed messages ---------------------------------------------------------------------


def unlinked(web_url: str) -> str:
    """BOT-12: the only reply an unlinked chat gets."""
    return (
        "Hi! To use this bot, link it from the web app: Settings → Connect Telegram. "
        f"{esc(web_url)}"
    )


def linked() -> str:
    """BOT-02: `/start <code>` worked."""
    return "Connected! This chat is now linked to your account. Your attendance answers come here."


def link_invalid(web_url: str) -> str:
    """BOT-01: the code is unknown, expired (10 minutes) or already used."""
    return (
        "This link has expired or was already used. Get a new one from the web app: "
        f"Settings → Connect Telegram. {esc(web_url)}"
    )


def already_linked() -> str:
    """`/start` without a code from a chat that is already linked."""
    return "This chat is already linked to your account."


def help_text() -> str:
    """`/help` (BOT-05; A-60)."""
    return "\n".join(
        (
            "Here's what I can do:",
            "",
            "📊 Status: attendance for each subject",
            "📅 Today: today's classes and which are safe to skip",
            "🎯 Bunk: can I skip a subject's next class",
            "🗓 Plan: what happens if I take days off",
            "📈 Semester: classes and skips left this semester",
            "🔄 Sync: refresh from the ERP",
            "/settings: alerts, morning briefing, disconnect",
            "",
            'You can also ask things like "can I bunk OS today".',
        )
    )


def not_understood() -> str:
    """UI-UX §6.2."""
    return 'I didn\'t get that. Try "can I bunk OS today", or tap a button below.'


# UI-UX §8, bot column (BOT-17).
def erp_not_linked(web_url: str) -> str:
    return f"Link your ERP account on the web first. {esc(web_url)}"


def first_sync_running() -> str:
    return "Your first sync is running. I'll message you when it's done."


def no_subjects() -> str:
    return "No subjects found for this semester yet."


def term_not_set() -> str:
    return "Semester dates not set yet."


def not_enough_timetable() -> str:
    return "Not enough timetable data yet."


def internal_error() -> str:
    return "Something went wrong on our side. Please try again."


# --- Inline keyboards (BOT-07, BOT-08; A-61) ----------------------------------------------
# callback_data is at most 64 bytes: `bk:<subject hex>[:<yyyymmdd>]`, `bkl`, `pl:<preset>`.

BUTTON_TTL_S: Final = 24 * 3600  # UI-UX §6.3


def inline(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def pairs[T](items: list[T]) -> list[list[T]]:
    """Two buttons per row (UI-UX §6.2)."""
    return [items[i : i + 2] for i in range(0, len(items), 2)]


def which_subject() -> str:
    return "Which subject?"


def which_one() -> str:
    """UI-UX §6.2 "Ambiguous subject"."""
    return "Which one did you mean?"


def unknown_subject(query: str) -> str:
    return f'I couldn\'t find a subject called "{esc(query)}". Pick one:'


def which_days() -> str:
    return "Which days?"


def pick_dates() -> str:
    """UI-UX §6.2 "Pick dates"."""
    return "Send dates like <code>10-10 to 12-10</code>."


def button_expired() -> str:
    """UI-UX §6.3."""
    return "This button has expired, tap Status"


# --- /sync and its follow-up (BOT-10; UI-UX §6.2, §8; A-62) -------------------------------


def syncing() -> str:
    return "🔄 Syncing… I'll message you when it's done."


def refresh_on_web(web_url: str) -> dict[str, Any]:
    """The **Refresh on web** button (UI-UX §2.4, §8)."""
    return {"inline_keyboard": [[{"text": "Refresh on web", "url": web_url}]]}


def status_button() -> dict[str, Any]:
    return inline([[("Status", "st")]])


_ERP_DOWN = (
    "The college ERP isn't responding. Showing your last saved data. We'll retry automatically."
)
FAILURES: Final = {
    "ERP_SESSION_EXPIRED": "Your ERP session expired. Enter your ERP password to refresh.",
    "ERP_UNAVAILABLE": _ERP_DOWN,
    "CIRCUIT_OPEN": _ERP_DOWN,
    "ERP_RATE_LIMITED": _ERP_DOWN,
    "ERP_SCHEMA_CHANGED": (
        "We couldn't read the ERP's data this time. Your saved data is unchanged, "
        "and we've been alerted."
    ),
    "ERP_DATA_INVALID": (
        "We couldn't read the ERP's data this time. Your saved data is unchanged, "
        "and we've been alerted."
    ),
    "ERP_FORBIDDEN": "The ERP refused access. We've been alerted.",
    "JOB_TIMEOUT": "That took too long. Please try again in a few minutes.",
}


def sync_failed(code: str | None, web_url: str) -> str:
    """UI-UX §8, bot column, for a sync's error code."""
    if code == "ERP_AUTH_INVALID":
        return f"Your ERP password has changed. Re-link your ERP account. {esc(web_url)}"
    return FAILURES.get(code or "", internal_error())


def sync_done(time: str, changes: list[str]) -> str:
    """`Updated 10:42 AM. Changed: OS 74.3% → 75.0%.` (UI-UX §6.2)."""
    if not changes:
        return f"Updated {time}. No changes."
    return f"Updated {time}. Changed: {', '.join(changes)}."


# --- /settings (BOT-19; UI-UX §6.2) ----------------------------------------------------------


def settings_text(alerts_on: bool, briefing_on: bool) -> str:
    on = {True: "on", False: "off"}
    return f"Settings\n\nAlerts: {on[alerts_on]}\nMorning briefing (07:30): {on[briefing_on]}"


def settings_keyboard(alerts_on: bool, briefing_on: bool) -> dict[str, Any]:
    alerts = "Turn alerts off" if alerts_on else "Turn alerts on"
    briefing = "Turn briefing off" if briefing_on else "Turn briefing on"
    return inline(
        [
            [(alerts, "set:alerts"), (briefing, "set:brief")],
            [("Disconnect Telegram", "set:disc")],
        ]
    )


def disconnect_confirm() -> str:
    return (
        "Disconnect Telegram? You'll stop getting messages here until you connect again "
        "from the web app."
    )


def disconnect_keyboard() -> dict[str, Any]:
    return inline([[("Yes, disconnect", "set:disc:yes"), ("Cancel", "set:disc:no")]])


def disconnected() -> str:
    return "Disconnected. To connect again: web app → Settings → Connect Telegram."


# --- Alerts and briefing (BOT-15, BOT-16, BOT-18; UI-UX §6.2) -------------------------------


def alert_below(
    name: str, percent: str, present: int, total: int, must: int, target: int, time: str
) -> str:
    classes = "class" if must == 1 else "classes"
    return (
        f"🔴 {esc(name)} dropped below {target}% ({percent}, {present}/{total}).\n"
        f"Attend the next {must} {esc(name)} {classes} to get back above {target}%.\n"
        f"Updated {time}."
    )


def alert_edge(name: str, percent: str, present: int, total: int, target: int, time: str) -> str:
    return (
        f"🟡 No skips left in {esc(name)} ({percent}, {present}/{total}).\n"
        f"Missing the next class takes you below {target}%.\n"
        f"Updated {time}."
    )


def briefing(time: str, today_block: str) -> str:
    return f"Good morning. Data updated {time}.\n\n{today_block}"


# --- Guards (BOT-13, BOT-14; UI-UX §6.2, §8) ---------------------------------------------------


def password_warning() -> str:
    """BOT-13."""
    return (
        "⚠️ It looks like you sent a password. Please delete that message. "
        "I never need your password here."
    )


def slow_down() -> str:
    """BOT-14; UI-UX §8 `RATE_LIMITED`, bot column."""
    return "Slow down a little. Try again in a bit."

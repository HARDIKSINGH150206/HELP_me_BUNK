"""Build the mock ERP fixtures (task P1-07; docs/ERP-CONTRACT.md §5).

Every value here is made up. Nothing comes from a real ERP response
(CLAUDE.md hard rules 1 and 2). Following the sanitizing rules, each file
keeps only the `data`/`status`/`success` wrapper and the fields the contract
marks "read", with the exact names, types and nesting of §3.

The fake student is in semester 5, which started on Tue 1 Sep 2026. "Today"
is Mon 5 Oct 2026. Classes are published up to Sat 10 Oct (the current
week), and later months hold holidays only (§3.6, probe run 3). Each
subject's `total` equals its active class blocks before today; `build()`
checks this (except in `invalid-data`).

    python3 tools/mock-erp/fixtures/generate.py           # write every scenario
    python3 tools/mock-erp/fixtures/generate.py --check   # exit 1 if a file differs

Standard library only, so it runs without the backend venv.
"""

import argparse
import calendar
import copy
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

TERM_START = date(2026, 9, 1)
TODAY = date(2026, 10, 5)
LAST_PUBLISHED = date(2026, 10, 10)  # Saturday of the current week
MONTHS = [(2026, 9), (2026, 10), (2026, 11), (2026, 12)]

TOKEN = "mock-erp-token-0001"  # noqa: S105 (deliberately fake)
USER_ID = 101
STUDENT_ID = 2001

# Course codes in the ERP's format. The ERP pads some with a trailing space
# (§3.6); BCS502 is padded everywhere, so trimming is always exercised.
COURSES = {
    "BCS501": "Software Engineering and Project Management",
    "BCS502 ": "Computer Networks",
    "BCS503": "Theory of Computation",
    "BCSL504": "Web Technology Lab",
    "BCS515C": "Unix System Programming",
    "BRMK557": "Research Methodology and IPR",
}
# (present, total) per course in the normal scenario: every subject OK.
NORMAL_ATTENDANCE = {
    "BCS501": (20, 23),
    "BCS502 ": (11, 13),
    "BCS503": (15, 18),
    "BCSL504": (5, 5),
    "BCS515C": (15, 18),
    "BRMK557": (13, 15),
}

# Weekly timetable: weekday (Mon = 0) -> (time_table_id, course_code, start, end).
# A time_table_id is one weekly slot, reused every week.
WEEK: dict[int, list[tuple[int, str, str, str]]] = {
    0: [
        (11, "BCS501", "09:00", "10:00"),
        (12, "BCS502 ", "10:00", "11:00"),
        (13, "BCS503", "11:15", "12:15"),
        (14, "BCS515C", "14:00", "15:00"),
    ],
    1: [
        (21, "BCS502 ", "09:00", "10:00"),
        (22, "BCS503", "10:00", "11:00"),
        (23, "BRMK557", "11:15", "12:15"),
        (24, "BCS501", "14:00", "15:00"),
    ],
    2: [
        (31, "BCSL504", "09:00", "12:15"),
        (32, "BCS501", "14:00", "15:00"),
        (33, "BCS503", "15:00", "16:00"),
    ],
    3: [
        (41, "BCS503", "09:00", "10:00"),
        (42, "BCS501", "10:00", "11:00"),
        (43, "BCS515C", "11:15", "12:15"),
        (44, "BRMK557", "14:00", "15:00"),
    ],
    4: [
        (51, "BCS502 ", "09:00", "10:00"),
        (52, "BCS515C", "10:00", "11:00"),
        (53, "BCS501", "11:15", "12:15"),
    ],
    5: [
        (61, "BCS515C", "09:00", "10:00"),
        (62, "BRMK557", "10:00", "11:00"),
        # Not in the attendance summary: stored with no subject (SRS 6.3 rule 5).
        (63, "BNSK559", "11:15", "12:15"),
    ],
}

HOLIDAYS = {
    date(2026, 10, 2): "Gandhi Jayanti",
    date(2026, 11, 1): "Kannada Rajyotsava",
    date(2026, 11, 9): "Deepavali",
    date(2026, 12, 25): "Christmas",
}
CANCELLED = {(date(2026, 9, 15), 22)}  # (date, time_table_id) sent with active = false

Entry = dict[str, Any]


def wrap(data: Any) -> dict[str, Any]:
    return {"data": data, "status": 200, "success": True}


def class_entry(
    day: date, tt_id: int, code: str, start: str, end: str, active: bool = True
) -> Entry:
    return {
        "course_code": code,
        "date_of_class": day.isoformat(),
        "start_time": start,
        "end_time": end,
        "time_table_id": tt_id,
        "active": active,
    }


def holiday_entry(name: str) -> Entry:
    return {"holiday_name": name}


def days(start: date, end: date) -> list[date]:
    return [start + timedelta(n) for n in range((end - start).days + 1)]


def calendar_days(
    week: dict[int, list[tuple[int, str, str, str]]],
    holidays: dict[date, str],
    term_start: date = TERM_START,
    last_published: date = LAST_PUBLISHED,
) -> dict[date, list[Entry]]:
    """Every day's entries: classes from term start to the last published day; holidays anywhere."""
    out: dict[date, list[Entry]] = {}
    first, last = date(*MONTHS[0], 1), date(*MONTHS[-1], calendar.monthrange(*MONTHS[-1])[1])
    for day in days(first, last):
        entries: list[Entry] = []
        if day in holidays:
            entries.append(holiday_entry(holidays[day]))
        elif term_start <= day <= last_published:
            for tt_id, code, start, end in week.get(day.weekday(), []):
                active = (day, tt_id) not in CANCELLED
                entries.append(class_entry(day, tt_id, code, start, end, active))
        out[day] = entries
    return out


def month_files(by_day: dict[date, list[Entry]]) -> dict[str, Any]:
    """`data` has one element per day of the month; index i is day i + 1 (§3.6)."""
    files = {}
    for year, month in MONTHS:
        n = calendar.monthrange(year, month)[1]
        data = [by_day.get(date(year, month, d), []) for d in range(1, n + 1)]
        files[f"calendar-month-{year}-{month:02d}.json"] = wrap(data)
    return files


def attendance(summary: dict[str, tuple[int, int]], names: dict[str, str]) -> dict[str, Any]:
    details = [
        {"course_code": code, "course_name": names[code], "present": p, "total": t}
        for code, (p, t) in summary.items()
    ]
    return wrap({"details": details})


def held(by_day: dict[date, list[Entry]]) -> dict[str, int]:
    """Distinct active (time_table_id, date) blocks before TODAY per trimmed code (BR-07)."""
    blocks = {
        (e["course_code"].strip(), e["time_table_id"], e["date_of_class"])
        for day, entries in by_day.items()
        if day < TODAY
        for e in entries
        if e.get("active")
    }
    counts: dict[str, int] = {}
    for code, _, _ in blocks:
        counts[code] = counts.get(code, 0) + 1
    return counts


def scenario(
    summary: dict[str, tuple[int, int]] = NORMAL_ATTENDANCE,
    names: dict[str, str] = COURSES,
    by_day: dict[date, list[Entry]] | None = None,
    semester: int = 5,
) -> dict[str, Any]:
    by_day = by_day if by_day is not None else calendar_days(WEEK, HOLIDAYS)
    counts = held(by_day)
    for code, (present, total) in summary.items():
        if present <= total:  # invalid-data breaks this on purpose
            if total != counts.get(code.strip(), 0):
                raise ValueError(f"{code.strip()}: total {total} != calendar blocks {counts}")
    return {
        "authenticate.json": wrap({"token": TOKEN, "userId": USER_ID}),
        "student-details.json": wrap([{"id": STUDENT_ID, "current_sem": semester}]),
        "attendance-summary.json": attendance(summary, names),
        **month_files(by_day),
    }


def build() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {"normal": scenario()}

    # BCS503 BELOW (12/18 = 66.7%); BCS502 EDGE (10/13 = 76.9%: passes, can skip 0).
    out["below-75"] = scenario({**NORMAL_ATTENDANCE, "BCS503": (12, 18), "BCS502 ": (10, 13)})

    # Wednesday's lab sent as three hourly entries of one block (same time_table_id:
    # 1 class), plus one exact duplicate; Friday has two separate BCS502 blocks (2 classes).
    labs_week = copy.deepcopy(WEEK)
    labs_week[2][0:1] = [
        (31, "BCSL504", "09:00", "10:00"),
        (31, "BCSL504", "10:00", "11:00"),
        (31, "BCSL504", "11:15", "12:15"),
        (31, "BCSL504", "11:15", "12:15"),
    ]
    labs_week[4].append((54, "BCS502 ", "14:00", "15:00"))
    out["labs"] = scenario(
        {**NORMAL_ATTENDANCE, "BCS502 ": (14, 17)}, by_day=calendar_days(labs_week, HOLIDAYS)
    )

    # A past holiday inside the 14-day pattern window, and a published holiday week
    # ahead. A multi-day holiday is listed under every day it covers (open question
    # 4 in ERP-CONTRACT §4: the fixture assumes yes).
    holiday_week = {
        **HOLIDAYS,
        date(2026, 9, 28): "Founders' Day",
        **{d: "Dasara Vacation" for d in days(date(2026, 10, 19), date(2026, 10, 24))},
    }
    out["holiday-week"] = scenario(
        {
            **NORMAL_ATTENDANCE,
            "BCS501": (19, 22),
            "BCS502 ": (10, 12),
            "BCS503": (14, 17),
            "BCS515C": (14, 17),
        },
        by_day=calendar_days(WEEK, holiday_week),
    )

    # Semester 6 began on Mon 28 Sep with a new course list; one week held so far.
    # The calendar still shows semester 5's classes up to Sat 26 Sep: their codes
    # match no current subject, inside the 14-day pattern window.
    sem6_names = {
        "BCS601": "Cloud Computing",
        "BCS602 ": "Machine Learning",
        "BCS603": "Compiler Design",
        "BCSL606": "Machine Learning Lab",
    }
    sem6_week = {
        0: [(71, "BCS601", "09:00", "10:00"), (72, "BCS602 ", "10:00", "11:00")],
        1: [(73, "BCS603", "09:00", "10:00"), (74, "BCS601", "10:00", "11:00")],
        2: [(75, "BCSL606", "09:00", "12:15")],
        3: [(76, "BCS602 ", "09:00", "10:00"), (77, "BCS603", "10:00", "11:00")],
        4: [(78, "BCS601", "09:00", "10:00"), (79, "BCS602 ", "10:00", "11:00")],
    }
    sem5_by_day = calendar_days(WEEK, HOLIDAYS, last_published=date(2026, 9, 26))
    sem6_by_day = calendar_days(sem6_week, HOLIDAYS, term_start=date(2026, 9, 28))
    sem6_by_day = {d: sem5_by_day[d] or sem6_by_day[d] for d in sem6_by_day}
    out["new-semester"] = scenario(
        {"BCS601": (2, 2), "BCS602 ": (1, 2), "BCS603": (2, 2), "BCSL606": (1, 1)},
        sem6_names,
        sem6_by_day,
        semester=6,
    )

    # A subject with no classes held (NO_CLASSES) and none on the calendar, so its
    # remaining classes are unknown too (BR-08 schedule_unknown).
    zero_names = {**COURSES, "BCS586": "Mini Project"}
    out["zero-classes"] = scenario({**NORMAL_ATTENDANCE, "BCS586": (0, 0)}, zero_names)

    # `present` renamed: the parser must fail with ERP_SCHEMA_CHANGED.
    changed = scenario()
    for row in changed["attendance-summary.json"]["data"]["details"]:
        row["attended"] = row.pop("present")
    out["changed-shape"] = changed

    # present > total: validation must fail with ERP_DATA_INVALID.
    out["invalid-data"] = scenario({**NORMAL_ATTENDANCE, "BCS503": (19, 18)})
    return out


def render(value: Any, indent: int = 0) -> str:
    """JSON with flat objects and scalar lists on one line, so a file reads one entry per line."""
    pad, inner = "  " * indent, "  " * (indent + 1)

    def flat(v: Any) -> bool:
        return not isinstance(v, (dict, list)) or not v

    if isinstance(value, dict) and value and not all(flat(v) for v in value.values()):
        items = [f"{inner}{json.dumps(k)}: {render(v, indent + 1)}" for k, v in value.items()]
        return "{\n" + ",\n".join(items) + f"\n{pad}}}"
    if isinstance(value, list) and value and not all(flat(v) for v in value):
        items = [f"{inner}{render(v, indent + 1)}" for v in value]
        return "[\n" + ",\n".join(items) + f"\n{pad}]"
    return json.dumps(value, ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="compare, don't write")
    args = parser.parse_args()

    stale = []
    for name, files in build().items():
        for filename, content in files.items():
            path = HERE / name / filename
            text = render(content) + "\n"
            if args.check:
                if not path.exists() or path.read_text() != text:
                    stale.append(path.relative_to(HERE))
            else:
                path.parent.mkdir(exist_ok=True)
                path.write_text(text)
    if stale:
        print("Out of date (run generate.py):", *stale, sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

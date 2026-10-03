# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx"]
# ///
"""ERP structure probe (task P1-05; see docs/ERP-CONTRACT.md).

Run by hand by the owner, with their own ERP account only (CLAUDE.md hard
rule 2). It follows the ERP call chain:

    1. POST {auth}/api/authenticate                         -> token, user_id
    2. GET  {api}/api/student/getStudentDetailsBasedOnAuidAndStrudentId?auid={auid}
                                                            -> student_id, semester
    3. GET  {api}/api/student/{student_id}/attendance/{semester}   (attendance summary)
    4. GET  {api}/api/academic/students/{student_id}/courses
    5. GET  {api}/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile
                 ?student_id={student_id}&year={YYYY}&month={M}
    6. GET  {api}/api/academic/timetable/{student_id}?date={YYYY-MM-DD}

and prints ONLY structure: field names, types, nesting and array lengths.
It never prints values, the token, IDs, the auid or filled-in URLs. Review
the output before copying anything into docs/ERP-CONTRACT.md.

If the login asks for a CAPTCHA, OTP or device verification, the probe stops.
Do not try to get around it; record it under decision D-07.

Usage:

    uv run tools/erp-probe/probe.py --contact <url or email for the User-Agent>

student_id and semester are read from `data[].id` and `data[].current_sem`
(docs/ERP-CONTRACT.md §3.2). If the ERP moves them, the probe lists candidate
field names; pass --student-id-field / --semester-field with the path as printed.

After step 5 the probe also fetches the next --future-months N months
(default 3) and prints only, per month, how many class and holiday entries
it found (an entry is a holiday if `holiday_name` is present).

Token lifetime (P1-06): re-call the courses endpoint every 15 minutes until a 401:

    uv run tools/erp-probe/probe.py --contact <...> --token-lifetime
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

VERSION = "0.2"
DEFAULT_AUTH_URL = "https://system-ap-south-1-lb.acerp.api.backend.acharyaerptech.in"
DEFAULT_API_URL = "https://system-ap-south-1.student.api.backend.acharyaerptech.in"
CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 20.0
DELAY_BETWEEN_CALLS_S = 1.0
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

LOGIN_PATH = "/api/authenticate"
DETAILS_PATH = "/api/student/getStudentDetailsBasedOnAuidAndStrudentId"
SUMMARY_PATH = "/api/student/{student_id}/attendance/{semester}"
COURSES_PATH = "/api/academic/students/{student_id}/courses"
MONTH_PATH = "/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile"
DAY_PATH = "/api/academic/timetable/{student_id}"

# Field names tried when no --*-field flag is given (compared lowercase, without "_").
TOKEN_NAMES = ("token", "accesstoken", "jwt", "idtoken", "authtoken")
USER_ID_NAMES = ("userid", "uid")
STUDENT_ID_NAMES = ("studentid", "stdid")
SEMESTER_NAMES = ("semester", "currentsemester", "currentsem", "sem", "semesterno")

# Field names that suggest the login wants an extra verification step (D-07).
VERIFICATION_WORDS = ("captcha", "otp", "mfa", "2fa", "twofactor", "two_factor",
                      "verify", "verification", "challenge", "device")

# A dict key is shown only if it looks like a field name. Anything else (IDs,
# roll numbers, course codes, names used as keys) is hidden.
SAFE_KEY = re.compile(r"^[A-Za-z_][A-Za-z_-]*[0-9]{0,2}$")
DIGIT_KEY = re.compile(r"^[0-9]+$")

STRING_HINTS = (
    (re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"), "datetime"),
    (re.compile(r"^\d{4}-\d{2}-\d{2}$"), "date YYYY-MM-DD"),
    (re.compile(r"^\d{1,2}[-/]\d{1,2}[-/]\d{4}$"), "date DD-MM-YYYY"),
    (re.compile(r"^\d{1,2}:\d{2}(:\d{2})?\s?([AaPp][Mm])?$"), "time"),
    (re.compile(r"^-?\d+(\.\d+)?$"), "numeric"),
)


# --- Structure extraction (never keeps a value) ----------------------------------

@dataclass
class Shape:
    types: set[str] = field(default_factory=set)
    min_len: int | None = None
    max_len: int | None = None
    items: Shape | None = None
    fields: dict[str, Shape] = field(default_factory=dict)
    objects: int = 0        # how many objects were merged into this shape
    present: int = 0        # how many parent objects had this field
    hidden_keys: int = 0    # most hidden keys seen in one object


def display_key(key: str) -> str:
    if DIGIT_KEY.match(key):
        return f"<{len(key)}-digit number key>"
    if len(key) <= 40 and SAFE_KEY.match(key):
        return key
    return "<hidden key>"


def string_type(value: str) -> str:
    if value == "":
        return "string (empty)"
    for pattern, hint in STRING_HINTS:
        if pattern.match(value):
            return f"string ({hint})"
    return "string"


def observe(shape: Shape, value: Any) -> None:
    """Merge the structure of `value` into `shape`. Values are discarded."""
    if value is None:
        shape.types.add("null")
    elif isinstance(value, bool):
        shape.types.add("bool")
    elif isinstance(value, int):
        shape.types.add("int")
    elif isinstance(value, float):
        shape.types.add("float")
    elif isinstance(value, str):
        shape.types.add(string_type(value))
    elif isinstance(value, list):
        shape.types.add("array")
        n = len(value)
        shape.min_len = n if shape.min_len is None else min(shape.min_len, n)
        shape.max_len = n if shape.max_len is None else max(shape.max_len, n)
        for item in value:
            if shape.items is None:
                shape.items = Shape()
            observe(shape.items, item)
    elif isinstance(value, dict):
        shape.types.add("object")
        shape.objects += 1
        hidden = 0
        seen: set[str] = set()
        for key, child_value in value.items():
            name = display_key(str(key))
            if name.startswith("<"):
                hidden += 1
            child = shape.fields.setdefault(name, Shape())
            if name not in seen:
                child.present += 1
                seen.add(name)
            observe(child, child_value)
        shape.hidden_keys = max(shape.hidden_keys, hidden)
    else:
        shape.types.add(type(value).__name__)


def shape_of(value: Any) -> Shape:
    shape = Shape()
    observe(shape, value)
    return shape


def describe(shape: Shape) -> str:
    parts = []
    for t in sorted(shape.types):
        if t == "array":
            if shape.min_len == shape.max_len:
                parts.append(f"array[len {shape.min_len}]")
            else:
                parts.append(f"array[len {shape.min_len}-{shape.max_len}]")
        else:
            parts.append(t)
    return " | ".join(parts)


def render(shape: Shape, name: str = "<root>", indent: int = 0,
           parent_objects: int | None = None) -> list[str]:
    note = ""
    if parent_objects is not None and shape.present < parent_objects:
        note = f"  (optional: in {shape.present} of {parent_objects})"
    if shape.hidden_keys:
        note += f"  ({shape.hidden_keys} key names hidden)"
    lines = [f"{'  ' * indent}{name}: {describe(shape)}{note}"]
    for key in sorted(shape.fields):
        lines += render(shape.fields[key], key, indent + 1, shape.objects)
    if shape.items is not None:
        lines += render(shape.items, "[]", indent + 1)
    elif "array" in shape.types:
        lines.append(f"{'  ' * (indent + 1)}[]: (always empty; element type unknown)")
    return lines


def field_names(shape: Shape) -> set[str]:
    names = set(shape.fields)
    for child in shape.fields.values():
        names |= field_names(child)
    if shape.items is not None:
        names |= field_names(shape.items)
    return names


# --- Finding values by field name (values stay in memory, never printed) ---------

def _norm(name: str) -> str:
    return name.lower().replace("_", "").replace("-", "")


def scalar_fields(data: Any, path: str = "") -> list[tuple[str, str, Any]]:
    """All scalar (str/int) leaves as (display path, raw key, value)."""
    out: list[tuple[str, str, Any]] = []
    if isinstance(data, dict):
        for key, value in data.items():
            p = f"{path}.{display_key(str(key))}" if path else display_key(str(key))
            if isinstance(value, (dict, list)):
                out += scalar_fields(value, p)
            elif isinstance(value, (str, int)) and not isinstance(value, bool):
                out.append((p, str(key), value))
    elif isinstance(data, list):
        for item in data:
            out += scalar_fields(item, f"{path}[]")
    return out


def get_dotted(data: Any, path: str) -> Any:
    """Read a dotted path as the probe prints it, e.g. "data[].studentId" ([] = first
    element), or with explicit list indexes, e.g. "data.0.studentId"."""
    for part in path.replace("[]", ".0").split("."):
        if isinstance(data, list) and part.isdigit() and int(part) < len(data):
            data = data[int(part)]
        elif isinstance(data, dict) and part in data:
            data = data[part]
        else:
            return None
    return data


def pick(data: Any, label: str, flag: str | None, names: tuple[str, ...]) -> str | None:
    """Find one scalar by --flag (dotted path or field name) or by known names.

    Prints only which field was used, never the value."""
    if data is None:
        return None
    if flag and ("." in flag or "[]" in flag):
        value = get_dotted(data, flag)
        found = [(flag, flag, value)] if isinstance(value, (str, int)) and value != "" else []
    else:
        wanted = (_norm(flag),) if flag else names
        found = [f for f in scalar_fields(data) if _norm(f[1]) in wanted and f[2] != ""]
    paths = sorted({f[0] for f in found})
    if not found:
        print(f"   {label}: no matching field found"
              + (f" for --{label.replace('_', '-')}-field '{flag}'" if flag else ""))
        return None
    if len(paths) > 1:
        print(f"   {label}: several candidate fields ({', '.join(paths)}); "
              f"choose one with --{label.replace('_', '-')}-field <dotted path>")
        return None
    print(f"   {label}: using field `{paths[0]}`")
    return str(found[0][2])


# --- HTTP ---------------------------------------------------------------------------

def print_response(label: str, resp: httpx.Response) -> Any:
    """Print status, content type, header names and JSON structure. Returns the
    parsed JSON (kept in memory only) or None."""
    ctype = resp.headers.get("content-type", "").split(";")[0] or "none"
    print(f"\n== {label} → HTTP {resp.status_code}, {ctype}, {len(resp.content)} bytes")
    print(f"   header names: {', '.join(sorted(resp.headers.keys()))}")
    try:
        data = resp.json()
    except ValueError:
        print("   body is not JSON (not shown)")
        return None
    print("\n".join("   " + line for line in render(shape_of(data))))
    return data


def call(client: httpx.Client, method: str, url: str, label: str, **kwargs: Any) -> httpx.Response | None:
    try:
        return client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        # Exception text can contain the full URL (with IDs or the auid); print the type only.
        print(f"\n== {label} failed: {type(exc).__name__}")
        return None


def fill(template: str, **values: str) -> str:
    return template.format(**{k: quote(v, safe="") for k, v in values.items()})


@dataclass
class Ids:
    token: str | None = None
    user_id: str | None = None
    student_id: str | None = None
    semester: str | None = None


def login(client: httpx.Client, args: argparse.Namespace) -> tuple[Ids, str]:
    """Step 1. Returns the IDs found and the auid; nothing here is printed."""
    username = getpass.getpass("ERP username (hidden): ")
    password = getpass.getpass("ERP password (hidden): ")
    auid = getpass.getpass("auid / roll number (hidden; Enter = same as username): ") \
        if args.ask_auid else ""
    auid = auid or username
    body = {args.login_user_field: username, args.login_pass_field: password}
    label = f"1. POST {{auth}}{LOGIN_PATH}"
    url = args.auth_url + LOGIN_PATH
    resp = (call(client, "POST", url, label, data=body) if args.login_form
            else call(client, "POST", url, label, json=body))
    del username, password, body
    if resp is None:
        sys.exit(1)

    data = print_response(label, resp)
    print(f"   cookies set: {len(client.cookies)}")
    names = {n.lower() for n in field_names(shape_of(data))} if data is not None else set()
    asks_verification = sorted(n for n in names if any(w in n for w in VERIFICATION_WORDS))

    if resp.status_code in (401, 403):
        print(f"\nLogin rejected with HTTP {resp.status_code}. "
              "Record this status and the structure above as the wrong-credentials case.")
        sys.exit(2)

    ids = Ids()
    ids.token = pick(data, "token", args.token_field, TOKEN_NAMES)
    ids.user_id = pick(data, "user_id", args.user_id_field, USER_ID_NAMES)

    if ids.token is None and asks_verification:
        print("\nThe login response mentions extra verification "
              f"({', '.join(asks_verification)}). Stopping: do not bypass it. "
              "Record this under decision D-07.")
        sys.exit(3)
    if asks_verification:
        print(f"\nNote: field names suggest verification ({', '.join(asks_verification)}). "
              "Check whether the ERP asks for more than a password (D-07).")
    if ids.token is None and not args.cookie_auth:
        print("\nNo token found. Re-run with --token-field <dotted path>"
              + (", or --cookie-auth since cookies were set." if len(client.cookies) else ".")
              + (" The body was not JSON, which may be a login page (D-07)." if data is None else ""))
        sys.exit(4)
    return ids, auid


def student_details(client: httpx.Client, args: argparse.Namespace, ids: Ids, auid: str) -> None:
    """Step 2: read student_id and semester. Prints field names only."""
    label = f"2. GET {{api}}{DETAILS_PATH}?auid={{auid}}"
    resp = call(client, "GET", args.api_url + DETAILS_PATH, label, params={"auid": auid})
    if resp is None:
        return
    data = print_response(label, resp)
    hint_auth(resp)
    ids.student_id = pick(data, "student_id", args.student_id_field, STUDENT_ID_NAMES)
    if ids.student_id is None:
        list_id_candidates(data, "student_id")
    ids.semester = pick(data, "semester", args.semester_field, SEMESTER_NAMES)


def list_id_candidates(data: Any, label: str) -> None:
    """Print the names (never values) of fields that could hold an ID, and the flag to use."""
    if data is None:
        return
    candidates = sorted({p for p, key, _ in scalar_fields(data) if "id" in _norm(key)})
    flag = f"--{label.replace('_', '-')}-field"
    print(f"   {label}: candidate fields: "
          + (", ".join(candidates) if candidates else "(none with 'id' in the name)")
          + f". Re-run with {flag} <path as printed, or field name>.")


def hint_auth(resp: httpx.Response) -> None:
    if resp.status_code in (401, 403):
        print("   Data call rejected. The auth header may not be 'Authorization: Bearer'; "
              "try --auth-scheme or --cookie-auth.")


def get_step(client: httpx.Client, label: str, url: str, params: dict[str, str] | None = None) -> None:
    time.sleep(DELAY_BETWEEN_CALLS_S)
    resp = call(client, "GET", url, label, params=params)
    if resp is not None:
        print_response(label, resp)
        hint_auth(resp)


def data_calls(client: httpx.Client, args: argparse.Namespace, ids: Ids) -> None:
    """Steps 3-6. Labels use templates; filled-in URLs are never printed."""
    if ids.student_id is None:
        print("\nSteps 3-6 skipped: no student_id.")
        return
    sid = ids.student_id
    if ids.semester is None:
        print("\n== 3. attendance summary skipped: needs semester")
    else:
        path = fill(SUMMARY_PATH, student_id=sid, semester=ids.semester)
        get_step(client, "3. GET {api}" + SUMMARY_PATH, args.api_url + path)

    get_step(client, "4. GET {api}" + COURSES_PATH, args.api_url + fill(COURSES_PATH, student_id=sid))

    year, month = args.month
    get_step(client, f"5. GET {{api}}{MONTH_PATH}?student_id={{student_id}}&year={year}&month={month}",
             args.api_url + MONTH_PATH,
             params={"student_id": sid, "year": str(year), "month": str(month)})

    future_months(client, args, sid)

    get_step(client, f"6. GET {{api}}{DAY_PATH}?date={args.date}",
             args.api_url + fill(DAY_PATH, student_id=sid), params={"date": args.date})


def count_entries(data: Any) -> tuple[int, int] | None:
    """Count class and holiday entries in a calendar month response (ERP-CONTRACT §3.6).

    `data` is an array of days, each an array of entries. Returns None if the
    shape is different. Only counts leave this function."""
    days = data.get("data") if isinstance(data, dict) else None
    if not isinstance(days, list):
        return None
    classes = holidays = 0
    for day in days:
        if day is None:
            continue
        if not isinstance(day, list):
            return None
        for entry in day:
            if not isinstance(entry, dict):
                return None
            if entry.get("holiday_name") is not None:
                holidays += 1
            else:
                classes += 1
    return classes, holidays


def next_months(year: int, month: int, n: int) -> list[tuple[int, int]]:
    out = []
    for _ in range(n):
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        out.append((year, month))
    return out


def future_months(client: httpx.Client, args: argparse.Namespace, sid: str) -> None:
    """Fetch the next N months after --month and print only entry counts per month."""
    if args.future_months == 0:
        return
    print(f"\n== 5b. next {args.future_months} month(s): counts only")
    start_year, start_month = args.month
    for year, month in next_months(start_year, start_month, args.future_months):
        time.sleep(DELAY_BETWEEN_CALLS_S)
        resp = call(client, "GET", args.api_url + MONTH_PATH, f"{year}-{month:02d}",
                    params={"student_id": sid, "year": str(year), "month": str(month)})
        if resp is None:
            continue
        try:
            counts = count_entries(resp.json())
        except ValueError:
            counts = None
        if counts is None:
            print(f"   {year}-{month:02d}: HTTP {resp.status_code}, unexpected shape (not counted)")
        else:
            print(f"   {year}-{month:02d}: HTTP {resp.status_code}, "
                  f"{counts[0]} class entries, {counts[1]} holiday entries")


def minutes(seconds: float) -> str:
    return f"{seconds / 60:.0f} min"


def token_lifetime(client: httpx.Client, args: argparse.Namespace, ids: Ids, start: float) -> None:
    """P1-06: re-call courses every --interval seconds until a 401."""
    if ids.student_id is None:
        sys.exit("--token-lifetime needs student_id from step 2.")
    url = args.api_url + fill(COURSES_PATH, student_id=ids.student_id)
    last_ok: float | None = None
    print(f"\nToken lifetime: GET {{api}}{COURSES_PATH} every {args.interval // 60} min, "
          f"for up to {args.max_hours:g} h. Ctrl+C stops and prints the result.")
    try:
        while True:
            elapsed = time.monotonic() - start
            resp = call(client, "GET", url, "courses")
            status = resp.status_code if resp is not None else "error"
            print(f"   {time.strftime('%H:%M')}  +{minutes(elapsed)} since login  HTTP {status}",
                  flush=True)
            if resp is not None and resp.status_code == 401:
                if last_ok is None:
                    print("\nFirst call already returned 401; the token never worked here.")
                else:
                    print(f"\nToken lifetime is between {minutes(last_ok)} and {minutes(elapsed)}. "
                          "Set ERP_TOKEN_TTL_SECONDS to the lower bound minus 5 minutes.")
                return
            if resp is not None and 200 <= resp.status_code < 300:
                last_ok = elapsed
            if elapsed + args.interval > args.max_hours * 3600:
                print(f"\nNo 401 within {args.max_hours:g} h; lifetime is at least "
                      f"{minutes(last_ok or 0)}.")
                return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print(f"\nStopped. Last success at +{minutes(last_ok or 0)}; no 401 seen yet.")


# --- Entry point ------------------------------------------------------------------------

def parse_month(value: str) -> tuple[int, int]:
    try:
        d = dt.datetime.strptime(value, "%Y-%m")
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use YYYY-MM") from exc
    return d.year, d.month


def parse_args() -> argparse.Namespace:
    today = dt.datetime.now(IST).date()
    p = argparse.ArgumentParser(description="Print the structure of ERP responses (never values).")
    p.add_argument("--contact", required=True,
                   help="contact URL or email put in the User-Agent, as ERP-CONTRACT.md requires")
    p.add_argument("--auth-url", default=os.environ.get("ERP_AUTH_URL", DEFAULT_AUTH_URL))
    p.add_argument("--api-url", default=os.environ.get("ERP_API_URL", DEFAULT_API_URL))
    p.add_argument("--ask-auid", action="store_true",
                   help="ask for the auid separately (default: same as the username)")
    p.add_argument("--login-user-field", default="username")
    p.add_argument("--login-pass-field", default="password")
    p.add_argument("--login-form", action="store_true", help="send the login as a form, not JSON")
    p.add_argument("--token-field", help="field name or dotted path of the token in the login JSON")
    p.add_argument("--user-id-field", help="field name or dotted path of the user ID")
    p.add_argument("--student-id-field", default="data[].id",
                   help="field name or path as printed in student details (default: data[].id)")
    p.add_argument("--semester-field", default="data[].current_sem",
                   help="field name or path as printed in student details "
                        "(default: data[].current_sem)")
    p.add_argument("--auth-scheme", default="Bearer")
    p.add_argument("--cookie-auth", action="store_true",
                   help="authenticate with the login cookies instead of a token header")
    p.add_argument("--month", type=parse_month, default=(today.year, today.month),
                   help="month for the calendar call, YYYY-MM (default: this month, IST)")
    p.add_argument("--future-months", type=int, default=3,
                   help="also fetch the next N months after --month and print only "
                        "class/holiday entry counts per month (default 3, 0 = off)")
    p.add_argument("--date", default=today.isoformat(),
                   help="day for the timetable call, YYYY-MM-DD (default: today, IST)")
    p.add_argument("--token-lifetime", action="store_true",
                   help="re-call courses every --interval seconds until it returns 401")
    p.add_argument("--interval", type=int, default=900, help="seconds between calls (default 900)")
    p.add_argument("--max-hours", type=float, default=24.0)
    p.add_argument("--allow-http", action="store_true", help="allow http:// (only for tools/mock-erp)")
    args = p.parse_args()
    for name in ("auth_url", "api_url"):
        url = getattr(args, name)
        if not url.startswith("https://") and not args.allow_http:
            p.error(f"--{name.replace('_', '-')} must use https:// "
                    "(use --allow-http only for the mock ERP)")
        setattr(args, name, url.rstrip("/"))
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", args.date):
        p.error("--date must be YYYY-MM-DD")
    if not 0 <= args.future_months <= 12:
        p.error("--future-months must be between 0 and 12")
    if args.interval < 60:
        p.error("--interval must be at least 60 seconds")
    return args


def main() -> None:
    args = parse_args()
    # httpx logs full URLs (with IDs and the auid) at INFO; keep its loggers quiet.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    user_agent = f"HELP-me-BUNK-erp-probe/{VERSION} (+{args.contact})"
    timeout = httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
    print("Structure only: no values, tokens, IDs or the auid are printed. "
          "Review before committing anything.")
    with httpx.Client(timeout=timeout, verify=True, follow_redirects=False,
                      headers={"User-Agent": user_agent}) as client:
        start = time.monotonic()
        ids, auid = login(client, args)
        if ids.token is not None and not args.cookie_auth:
            client.headers["Authorization"] = f"{args.auth_scheme} {ids.token}"
        ids.token = None
        time.sleep(DELAY_BETWEEN_CALLS_S)
        student_details(client, args, ids, auid)
        del auid
        if args.token_lifetime:
            token_lifetime(client, args, ids, start)
        else:
            data_calls(client, args, ids)


if __name__ == "__main__":
    main()

# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx"]
# ///
"""ERP structure probe (task P1-05).

Run by hand by the owner, with their own ERP account only (CLAUDE.md hard
rule 2). It logs in, calls the endpoints you name, and prints ONLY the JSON
structure: field names, types, nesting and array lengths. It never prints
values, tokens, IDs or response bodies. Review the output before copying
anything into docs/ERP-CONTRACT.md.

If the login asks for a CAPTCHA, OTP or device verification, the probe stops.
Do not try to get around it; record it under decision D-07.

Usage (structure of the login response plus each endpoint):

    uv run tools/erp-probe/probe.py --base-url https://<erp host> \
        --contact <url or email for the User-Agent> \
        /api/academic/students/{userId}/studentAttendance \
        /api/academic/students/{userId}/courses

Token lifetime (P1-06): re-call one endpoint every 15 minutes until a 401:

    uv run tools/erp-probe/probe.py --base-url https://<erp host> \
        --contact <...> --token-lifetime /api/academic/students/{userId}/courses

`{userId}` in a path is replaced with the user ID from the login response
(see --user-id-field); the ID itself is never printed. The pre-update login
shape (POST /api/authenticate, JSON username/password, "token", "userId") is
the default and is unverified; override it with the --login-* flags.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

VERSION = "0.1"
CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 20.0
DELAY_BETWEEN_CALLS_S = 1.0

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


# --- Structure extraction (never keeps a value) ------------------------------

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
                parts.append(f"array[len {shape.min_len}–{shape.max_len}]")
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


def get_path(data: Any, path: str) -> Any:
    """Read a dotted path such as "data.token" from parsed JSON."""
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


# --- HTTP ----------------------------------------------------------------------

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


def call(client: httpx.Client, method: str, path: str, **kwargs: Any) -> httpx.Response | None:
    try:
        return client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        # The exception text can contain the full URL (with the user ID); print the type only.
        print(f"\n== {method} request failed: {type(exc).__name__}")
        return None


def login(client: httpx.Client, args: argparse.Namespace) -> tuple[str | None, str | None]:
    """Log in. Returns (token, user_id); both stay in memory and are never printed."""
    username = getpass.getpass("ERP username (hidden): ")
    password = getpass.getpass("ERP password (hidden): ")
    body = {args.login_user_field: username, args.login_pass_field: password}
    if args.login_form:
        resp = call(client, "POST", args.login_path, data=body)
    else:
        resp = call(client, "POST", args.login_path, json=body)
    del username, password, body

    if resp is None:
        sys.exit(1)
    data = print_response(f"POST {args.login_path}", resp)
    print(f"   cookies set: {len(client.cookies)}")

    names = {n.lower() for n in field_names(shape_of(data))} if data is not None else set()
    asks_verification = sorted(n for n in names if any(w in n for w in VERIFICATION_WORDS))

    if resp.status_code in (401, 403):
        print(f"\nLogin rejected with HTTP {resp.status_code}. "
              "Record this status and the structure above as the wrong-credentials case.")
        sys.exit(2)

    token = get_path(data, args.token_field)
    user_id = get_path(data, args.user_id_field)
    token = token if isinstance(token, str) and token else None
    user_id = str(user_id) if isinstance(user_id, (str, int)) and str(user_id) else None

    if token is None and asks_verification:
        print("\nThe login response mentions extra verification "
              f"({', '.join(asks_verification)}). Stopping: do not bypass it. "
              "Record this under decision D-07.")
        sys.exit(3)
    if asks_verification:
        print(f"\nNote: field names suggest verification ({', '.join(asks_verification)}). "
              "Check whether the ERP is asking for more than a password (D-07).")
    if token is None and not args.cookie_auth:
        hints = sorted(n for n in names if any(w in n for w in ("token", "jwt", "access", "auth")))
        print(f"\nNo string at --token-field '{args.token_field}'."
              + (f" Candidate field names: {', '.join(hints)}." if hints else "")
              + (" Cookies were set; try --cookie-auth." if len(client.cookies) else "")
              + (" The body was not JSON, which may be a login page (D-07)." if data is None else ""))
        sys.exit(4)
    if user_id is None:
        print(f"\nNo user ID at --user-id-field '{args.user_id_field}'; "
              "paths containing {userId} will be skipped.")
    return token, user_id


def resolve(path: str, user_id: str | None) -> str | None:
    if "{userId}" not in path:
        return path
    if user_id is None:
        return None
    return path.replace("{userId}", quote(user_id, safe=""))


# --- Modes -----------------------------------------------------------------------

def probe_endpoints(client: httpx.Client, paths: list[str], user_id: str | None) -> None:
    for path in paths:
        real = resolve(path, user_id)
        if real is None:
            print(f"\n== GET {path} skipped (no user ID)")
            continue
        time.sleep(DELAY_BETWEEN_CALLS_S)
        resp = call(client, "GET", real)
        if resp is not None:
            print_response(f"GET {path}", resp)  # label uses the template, not the real ID


def minutes(seconds: float) -> str:
    return f"{seconds / 60:.0f} min"


def token_lifetime(client: httpx.Client, path: str, user_id: str | None,
                   interval_s: int, max_hours: float) -> None:
    real = resolve(path, user_id)
    if real is None:
        sys.exit(f"{path} needs {{userId}}, but the login gave no user ID.")
    start = time.monotonic()
    last_ok: float | None = None
    print(f"\nToken lifetime: GET {path} every {interval_s // 60} min, "
          f"for up to {max_hours:g} h. Ctrl+C stops and prints the result.")
    try:
        while True:
            elapsed = time.monotonic() - start
            resp = call(client, "GET", real)
            status = resp.status_code if resp is not None else "error"
            print(f"   {time.strftime('%H:%M')}  +{minutes(elapsed)}  HTTP {status}", flush=True)
            if resp is not None and resp.status_code == 401:
                if last_ok is None:
                    print("\nFirst call already returned 401; the token never worked for this path.")
                else:
                    print(f"\nToken lifetime is between {minutes(last_ok)} and {minutes(elapsed)}. "
                          "Set ERP_TOKEN_TTL_SECONDS to the lower bound minus 5 minutes.")
                return
            if resp is not None and 200 <= resp.status_code < 300:
                last_ok = elapsed
            if elapsed + interval_s > max_hours * 3600:
                print(f"\nNo 401 within {max_hours:g} h; lifetime is at least "
                      f"{minutes(last_ok or 0)}.")
                return
            time.sleep(interval_s)
    except KeyboardInterrupt:
        print(f"\nStopped. Last success at +{minutes(last_ok or 0)}; no 401 seen yet.")


# --- Entry point -------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Print the JSON structure of ERP responses (never values).")
    p.add_argument("paths", nargs="*", help="GET paths to probe; {userId} is filled from the login")
    p.add_argument("--base-url", default=os.environ.get("ERP_BASE_URL"),
                   help="ERP base URL (default: $ERP_BASE_URL)")
    p.add_argument("--contact", required=True,
                   help="contact URL or email put in the User-Agent, as ERP-CONTRACT.md requires")
    p.add_argument("--login-path", default="/api/authenticate")
    p.add_argument("--login-user-field", default="username")
    p.add_argument("--login-pass-field", default="password")
    p.add_argument("--login-form", action="store_true", help="send the login as a form, not JSON")
    p.add_argument("--token-field", default="token", help="dotted path to the token in the login JSON")
    p.add_argument("--user-id-field", default="userId", help="dotted path to the user ID in the login JSON")
    p.add_argument("--auth-scheme", default="Bearer")
    p.add_argument("--cookie-auth", action="store_true",
                   help="authenticate with the login cookies instead of a token header")
    p.add_argument("--token-lifetime", metavar="PATH",
                   help="re-call PATH every --interval seconds until it returns 401")
    p.add_argument("--interval", type=int, default=900, help="seconds between calls (default 900)")
    p.add_argument("--max-hours", type=float, default=24.0)
    p.add_argument("--allow-http", action="store_true", help="allow http:// (only for tools/mock-erp)")
    args = p.parse_args()
    if not args.base_url:
        p.error("--base-url or ERP_BASE_URL is required")
    if not args.base_url.startswith("https://") and not args.allow_http:
        p.error("the base URL must use https:// (use --allow-http only for the mock ERP)")
    if not args.paths and not args.token_lifetime:
        p.error("give at least one path, or --token-lifetime PATH")
    if args.interval < 60:
        p.error("--interval must be at least 60 seconds")
    return args


def main() -> None:
    args = parse_args()
    user_agent = f"HELP-me-BUNK-erp-probe/{VERSION} (+{args.contact})"
    timeout = httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
    print("Structure only: no values, tokens or IDs are printed. Review before committing anything.")
    with httpx.Client(base_url=args.base_url, timeout=timeout, verify=True,
                      follow_redirects=False, headers={"User-Agent": user_agent}) as client:
        token, user_id = login(client, args)
        if token is not None and not args.cookie_auth:
            client.headers["Authorization"] = f"{args.auth_scheme} {token}"
        del token
        if args.token_lifetime:
            token_lifetime(client, args.token_lifetime, user_id, args.interval, args.max_hours)
        else:
            probe_endpoints(client, args.paths, user_id)


if __name__ == "__main__":
    main()

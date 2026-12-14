"""Sentry for the api and the workers, with scrubbing (SRS SEC-04; ARCHITECTURE §15; A-78).

Off when `SENTRY_DSN_API` is empty (dev). When on, nothing a student typed or the ERP
returned may reach Sentry:

- no request bodies, cookies, query strings or headers other than a safe few, and no
  local variables in stack frames (they would hold passwords and tokens);
- every key matching the log redaction pattern (password, token, cookie, secret,
  authorization, erp_*) or holding attendance values is dropped, at any depth;
- breadcrumb URLs lose their path and query, so a Telegram URL (`/bot<token>/…`) or an
  ERP URL with `auid=` never leaves;
- exception messages are dropped: only the type and where it was raised are sent, as
  the logs do (A-47), because a message can quote any value the code was holding.
"""

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import sentry_sdk
from sentry_sdk.integrations.arq import ArqIntegration
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration

from app.core.logging import SENSITIVE_KEY

RELEASE = "helpmebunk@0.1.0"  # keep in step with pyproject.toml
# Attendance values (SEC-04) and identifiers we never send, on top of SENSITIVE_KEY.
_DATA_KEY = re.compile(
    r"^(present|total|percent|percent_tenths|overall_tenths|before_tenths|after_tenths|"
    r"text|data|body|query_string|cookies|chat_id|username|email|ip_address)$",
    re.IGNORECASE,
)
_SAFE_HEADERS = frozenset({"user-agent", "content-type", "content-length", "x-request-id"})
FILTERED = "[Filtered]"


def _scrub(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: (FILTERED if _sensitive(str(k)) else _scrub(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(v) for v in value]
    return value


def _sensitive(key: str) -> bool:
    return bool(SENSITIVE_KEY.search(key) or _DATA_KEY.match(key))


def _bare_url(url: str) -> str:
    """Scheme and host only: paths can hold the bot token, queries the auid."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.netloc else FILTERED


def scrub_event(event: dict[str, Any], _hint: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """`before_send`: strip everything SEC-04 forbids. Pure, so it is unit-tested."""
    request = event.get("request")
    if isinstance(request, dict):
        headers = request.get("headers") or {}
        event["request"] = {
            "method": request.get("method"),
            "url": _bare_url(str(request.get("url", ""))) + _path_only(request.get("url")),
            "headers": {k: v for k, v in headers.items() if str(k).lower() in _SAFE_HEADERS},
        }
    event.pop("user", None)
    for exc in (event.get("exception") or {}).get("values") or []:
        if "value" in exc:
            exc["value"] = FILTERED
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    if "logentry" in event:
        event["logentry"] = {"message": FILTERED}
    crumbs = event.get("breadcrumbs")
    if isinstance(crumbs, dict):
        for crumb in crumbs.get("values") or []:
            data = crumb.get("data")
            if isinstance(data, dict) and "url" in data:
                data["url"] = _bare_url(str(data["url"]))
            crumb["data"] = _scrub(crumb.get("data") or {})
    for key in ("extra", "contexts", "tags"):
        if key in event:
            event[key] = _scrub(event[key])
    return event


def _path_only(url: Any) -> str:
    """The route path for our own api (no query): `/api/v1/attendance`. Telegram's
    webhook path holds no secret (the secret is a header, which is dropped)."""
    if not isinstance(url, str):
        return ""
    path = urlsplit(url).path
    return path if path.startswith("/api/") else ""


def init_sentry(dsn: str, environment: str, component: str) -> bool:
    """Start Sentry for one process (`api`, `worker-erp`, `worker-bot`, `scheduler`).
    Returns False, and does nothing, when the DSN is empty."""
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=RELEASE,
        # Collect nothing about the student or the request beyond the safe headers;
        # scrub_event removes the rest again in case a default changes.
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "allowlist", "terms": sorted(_SAFE_HEADERS)}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "stack_frame_variables": False,
            "database_query_data": False,
            "queues": False,
        },
        max_request_body_size="never",
        max_breadcrumbs=30,
        traces_sample_rate=0.0,
        before_send=scrub_event,  # type: ignore[arg-type]
        integrations=[
            StarletteIntegration(),
            FastApiIntegration(),
            ArqIntegration(),
            # Errors only; log lines are already JSON on stdout (ARCHITECTURE §15).
            LoggingIntegration(event_level=None),
        ],
    )
    sentry_sdk.set_tag("component", component)
    return True

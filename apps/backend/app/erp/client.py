"""HTTP client for the ERP endpoints the sync reads (ERP-CONTRACT §3; ARCHITECTURE §9).

One `httpx.AsyncClient` per ERP worker process (`make_http_client`): 5 s connect
and 20 s read timeouts, TLS verified, no redirects, and an honest User-Agent
with no copied browser headers. `ErpClient` maps every HTTP result to a typed
error from `errors.py` and parses 2xx bodies with `parsers.py`.

The auid travels as a query parameter and the token as a header, so neither a
URL nor an httpx exception may reach a log or an exception chain (CLAUDE.md
hard rule 6). Logs name the endpoint, never the URL. Mapped errors are raised
outside the `except` block that caught the httpx error, so they carry no
`__context__`.
"""

import logging
import time
from typing import Literal

import httpx
import structlog

from app.erp.errors import (
    ErpAuthInvalid,
    ErpForbidden,
    ErpHttpError,
    ErpNotFound,
    ErpRateLimited,
    ErpTokenRejected,
    ErpUnavailable,
    ErpUnexpectedStatus,
)
from app.erp.models import CalendarMonth, Login, StudentDetails, SubjectAttendance
from app.erp.parsers import (
    parse_attendance,
    parse_calendar_month,
    parse_login,
    parse_student_details,
)

APP_VERSION = "0.1.0"  # keep in step with pyproject.toml
TIMEOUT = httpx.Timeout(20.0, connect=5.0)

# httpx logs "HTTP Request: GET <full URL>" at INFO, and the URL can hold the auid.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

log = structlog.get_logger()


def user_agent(contact_url: str) -> str:
    """`HELP-me-BUNK/<version> (+<contact URL>)`; the contact URL is APP_ORIGIN (A-44)."""
    return f"HELP-me-BUNK/{APP_VERSION} (+{contact_url})"


def make_http_client(
    agent: str, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=False,
        verify=True,
        headers={"User-Agent": agent, "Accept": "application/json"},
        transport=transport,
    )


def _status_error(endpoint: str, status: int, *, login: bool) -> ErpHttpError:
    """The typed error for a non-2xx status (ARCHITECTURE §9)."""
    if status == 401:
        return ErpAuthInvalid(endpoint, status) if login else ErpTokenRejected(endpoint, status)
    if status == 403:
        return ErpForbidden(endpoint, status)
    if status == 404 and not login:
        return ErpNotFound(endpoint, status)
    if status == 429:
        return ErpRateLimited(endpoint, status)
    if 400 <= status < 500:
        return ErpUnexpectedStatus(endpoint, status)
    return ErpUnavailable(endpoint, status)  # 5xx, 3xx, 1xx


class ErpClient:
    def __init__(self, http: httpx.AsyncClient, auth_url: str, api_url: str) -> None:
        self._http = http
        self._auth_url = auth_url.rstrip("/")
        self._api_url = api_url.rstrip("/")

    async def login(self, username: str, password: str) -> Login:
        """§3.1. A 401 is ERP_AUTH_INVALID."""
        body = await self._send(
            "login",
            "POST",
            f"{self._auth_url}/api/authenticate",
            json={"username": username, "password": password},
        )
        return parse_login(body)

    async def get_student_details(self, token: str, auid: str) -> StudentDetails:
        """§3.2 ("Strudent" is the ERP's spelling)."""
        body = await self._send(
            "student_details",
            "GET",
            f"{self._api_url}/api/student/getStudentDetailsBasedOnAuidAndStrudentId",
            token=token,
            params={"auid": auid},
        )
        return parse_student_details(body)

    async def get_attendance(
        self, token: str, student_id: int, semester: int
    ) -> list[SubjectAttendance]:
        """§3.3: every subject's present and total for the semester."""
        body = await self._send(
            "attendance_summary",
            "GET",
            f"{self._api_url}/api/student/{student_id}/attendance/{semester}",
            token=token,
        )
        return parse_attendance(body)

    async def get_calendar_month(
        self, token: str, student_id: int, year: int, month: int
    ) -> CalendarMonth:
        """§3.6: one month of classes and holidays (`month` without a leading zero)."""
        body = await self._send(
            "calendar_month",
            "GET",
            f"{self._api_url}/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile",
            token=token,
            params={"student_id": student_id, "year": year, "month": month},
        )
        return parse_calendar_month(body, year, month)

    async def _send(
        self,
        endpoint: str,
        method: Literal["GET", "POST"],
        url: str,
        *,
        token: str | None = None,
        params: dict[str, str | int] | None = None,
        json: dict[str, str] | None = None,
    ) -> bytes:
        """The response body of a 2xx, or a typed error. `endpoint` is the name logged."""
        headers = {"Authorization": f"Bearer {token}"} if token is not None else None
        started = time.monotonic()
        status: int | None = None
        failure: str | None = None
        try:
            response = await self._http.request(
                method, url, params=params, json=json, headers=headers
            )
            status = response.status_code
        except httpx.RequestError as exc:  # timeouts, connect, TLS, protocol, decoding errors
            failure = type(exc).__name__

        elapsed_ms = round((time.monotonic() - started) * 1000)
        error: ErpHttpError | None = None
        if status is None:
            error = ErpUnavailable(endpoint)
        elif not 200 <= status < 300:
            error = _status_error(endpoint, status, login=token is None)

        outcome = failure or (error.code if error is not None else "ok")
        log.info(
            "erp_request", endpoint=endpoint, status=status, duration_ms=elapsed_ms, outcome=outcome
        )
        if error is not None:
            raise error
        return response.content

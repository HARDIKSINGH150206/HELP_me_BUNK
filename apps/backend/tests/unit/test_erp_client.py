"""ErpClient over httpx.MockTransport (ARCHITECTURE §9; P4-01's live mock ERP is used from P4-09).

Bodies come from the synthetic `normal` fixtures (A-43). Nothing here calls a
real ERP (CLAUDE.md hard rule 2).
"""

import json
import logging
from collections.abc import Awaitable, Callable
from itertools import count
from pathlib import Path

import httpx
import pytest

from app.core.logging import configure_logging
from app.erp.client import TIMEOUT, ErpClient, make_http_client, user_agent
from app.erp.errors import (
    ErpAuthInvalid,
    ErpError,
    ErpForbidden,
    ErpNotFound,
    ErpRateLimited,
    ErpSchemaChanged,
    ErpStudentNotFound,
    ErpTokenRejected,
    ErpUnavailable,
    ErpUnexpectedStatus,
)
from app.erp.models import StudentDetails, SubjectAttendance

FIXTURES = Path(__file__).resolve().parents[4] / "tools" / "mock-erp" / "fixtures" / "normal"
AUTH = "http://erp-auth.test"
API = "http://erp-api.test/"
AGENT = user_agent("https://app.example")
# Stand in for an auid and a token: neither may reach an error or a log line.
AUID = "AUIDSENTINEL4821"
TOKEN = "token-sentinel-9930"

Handler = Callable[[httpx.Request], httpx.Response]


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def client(handler: Handler) -> ErpClient:
    http = make_http_client(AGENT, transport=httpx.MockTransport(handler))
    return ErpClient(http, AUTH, API)


def respond(status: int, body: bytes = b"{}") -> Handler:
    return lambda _req: httpx.Response(status, content=body)


def raise_(exc: type[httpx.RequestError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc(f"failed for {request.url}", request=request)

    return handler


async def call(c: ErpClient, endpoint: str) -> object:
    match endpoint:
        case "login":
            return await c.login("TEST0001", "pw-sentinel")
        case "student_details":
            return await c.get_student_details(TOKEN, AUID)
        case "attendance_summary":
            return await c.get_attendance(TOKEN, 2001, 5)
        case _:
            return await c.get_calendar_month(TOKEN, 2001, 2026, 10)


DATA_ENDPOINTS = ["student_details", "attendance_summary", "calendar_month"]
ALL_ENDPOINTS = ["login", *DATA_ENDPOINTS]


def test_user_agent_is_honest() -> None:  # ARCHITECTURE §9, A-45
    assert AGENT == "HELP-me-BUNK/0.1.0 (+https://app.example)"


def test_http_client_settings() -> None:  # ARCHITECTURE §9
    http = make_http_client(AGENT)
    assert http.timeout == TIMEOUT
    assert (TIMEOUT.connect, TIMEOUT.read) == (5.0, 20.0)
    assert http.follow_redirects is False


async def test_login_request_and_result() -> None:  # ERP-CONTRACT §3.1
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=fixture("authenticate.json"))

    login = await client(handler).login("TEST0001", "pw-sentinel")
    assert (login.token, login.user_id) == ("mock-erp-token-0001", 101)
    (req,) = seen
    assert (req.method, str(req.url)) == ("POST", f"{AUTH}/api/authenticate")
    assert json.loads(req.content) == {"username": "TEST0001", "password": "pw-sentinel"}
    assert "authorization" not in req.headers
    assert req.headers["user-agent"] == AGENT


async def test_data_requests() -> None:  # ERP-CONTRACT §3.2, §3.3, §3.6
    seen: list[httpx.Request] = []
    bodies = {
        "/api/student/getStudentDetailsBasedOnAuidAndStrudentId": "student-details.json",
        "/api/student/2001/attendance/5": "attendance-summary.json",
        "/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile": "calendar-month-2026-10.json",
    }

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=fixture(bodies[req.url.path]))

    c = client(handler)
    student = await c.get_student_details(TOKEN, AUID)
    subjects = await c.get_attendance(TOKEN, 2001, 5)
    month = await c.get_calendar_month(TOKEN, 2001, 2026, 10)

    assert (student.id, student.current_sem) == (2001, 5)
    assert len(subjects) == 6
    assert (month.year, month.month) == (2026, 10)
    assert dict(seen[0].url.params) == {"auid": AUID}
    assert dict(seen[2].url.params) == {"student_id": "2001", "year": "2026", "month": "10"}
    for req in seen:
        assert req.method == "GET"
        assert req.url.host == "erp-api.test"
        assert req.headers["authorization"] == f"Bearer {TOKEN}"
        # Ours only, plus what httpx always sends; no copied browser headers.
        assert set(req.headers) <= {
            "host", "accept", "accept-encoding", "connection", "user-agent", "authorization"
        }  # fmt: skip


@pytest.mark.parametrize(
    ("endpoint", "status", "expected"),
    [
        ("login", 401, ErpAuthInvalid),
        *[(e, 401, ErpTokenRejected) for e in DATA_ENDPOINTS],
        *[(e, 403, ErpForbidden) for e in ALL_ENDPOINTS],
        *[(e, 404, ErpNotFound) for e in DATA_ENDPOINTS],
        ("login", 404, ErpUnexpectedStatus),
        *[(e, 429, ErpRateLimited) for e in ALL_ENDPOINTS],
        *[(e, s, ErpUnavailable) for e in ALL_ENDPOINTS for s in (500, 502, 503, 302)],
        *[(e, s, ErpUnexpectedStatus) for e in ALL_ENDPOINTS for s in (400, 405, 422)],
    ],
)
async def test_status_mapping(  # ARCHITECTURE §9, ERP-10, ERP-11, A-45
    endpoint: str, status: int, expected: type[Exception]
) -> None:
    with pytest.raises(expected) as info:
        await call(client(respond(status)), endpoint)
    assert type(info.value) is expected
    assert getattr(info.value, "endpoint", None) == endpoint


async def test_wrong_password_body_is_not_needed() -> None:  # ERP-10; ERP-CONTRACT §3.1
    # The real ERP's 401 body: three strings, not the data wrapper (values made up).
    body = json.dumps(
        {
            "details": "uri=/api/authenticate",
            "message": "Mock ERP: wrong username or password",
            "timestamp": "2026-10-05T04:00:00.000Z",
        }
    ).encode()
    with pytest.raises(ErpAuthInvalid) as info:
        await call(client(respond(401, body)), "login")
    assert "wrong username" not in str(info.value)


@pytest.mark.parametrize(
    ("expected", "code"),
    [
        (ErpAuthInvalid, "ERP_AUTH_INVALID"),
        (ErpTokenRejected, "ERP_SESSION_EXPIRED"),
        (ErpForbidden, "ERP_FORBIDDEN"),
        (ErpStudentNotFound, "ERP_SCHEMA_CHANGED"),
        (ErpRateLimited, "ERP_RATE_LIMITED"),
        (ErpUnavailable, "ERP_UNAVAILABLE"),
        (ErpUnexpectedStatus, "ERP_SCHEMA_CHANGED"),
    ],
)
def test_every_error_has_a_job_code(expected: type[ErpError], code: str) -> None:  # SRS §4
    assert expected.code == code


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectTimeout,
        httpx.ReadTimeout,
        httpx.ConnectError,
        httpx.RemoteProtocolError,
        httpx.DecodingError,
    ],
)
@pytest.mark.parametrize("endpoint", ALL_ENDPOINTS)
async def test_transport_failures_are_unavailable(  # ARCHITECTURE §9, SYNC-08
    endpoint: str, exc: type[httpx.RequestError]
) -> None:
    with pytest.raises(ErpUnavailable) as info:
        await call(client(raise_(exc)), endpoint)
    assert info.value.status is None


@pytest.mark.parametrize("endpoint", ALL_ENDPOINTS)
async def test_changed_shape_is_schema_changed(endpoint: str) -> None:  # SYNC-05
    with pytest.raises(ErpSchemaChanged):
        await call(client(respond(200, b'{"data": {"renamed": 1}}')), endpoint)


@pytest.mark.parametrize(
    "handler",
    [
        respond(500),
        respond(401),
        respond(404),
        raise_(httpx.ConnectError),
        raise_(httpx.ReadTimeout),
    ],
)
async def test_errors_and_logs_never_carry_the_url(  # CLAUDE.md rule 6
    handler: Handler, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()
    with pytest.raises((ErpError, ErpNotFound)) as info:
        await client(handler).get_student_details(TOKEN, AUID)
    exc = info.value
    assert exc.__cause__ is None
    assert exc.__context__ is None
    out = capsys.readouterr().out
    for secret in (AUID, TOKEN, "erp-api.test"):
        assert secret not in str(exc)
        assert secret not in out
    line = json.loads(out.strip().splitlines()[-1])
    assert line["event"] == "erp_request"
    assert line["endpoint"] == "student_details"


async def test_success_is_logged_without_ids(capsys: pytest.CaptureFixture[str]) -> None:  # rule 6
    configure_logging()
    await client(respond(200, fixture("attendance-summary.json"))).get_attendance(TOKEN, 2001, 5)
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert {k: line[k] for k in ("event", "endpoint", "status", "outcome")} == {
        "event": "erp_request",
        "endpoint": "attendance_summary",
        "status": 200,
        "outcome": "ok",
    }
    assert set(line) == {"event", "endpoint", "status", "duration_ms", "outcome", "level", "ts"}


def test_httpx_does_not_log_urls() -> None:  # CLAUDE.md rule 6
    # httpx logs "HTTP Request: GET <full URL>" at INFO.
    for name in ("httpx", "httpcore"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING


def test_first_404_has_no_job_code() -> None:  # A-33, A-45
    # Only a 404 after a refetch may end a job, as ERP_SCHEMA_CHANGED.
    assert not issubclass(ErpNotFound, ErpError)


STALE = StudentDetails(id=1999, current_sem=4)
DETAILS_PATH = "/api/student/getStudentDetailsBasedOnAuidAndStrudentId"


def refresh_client(attendance_404s: int) -> tuple[ErpClient, list[str]]:
    """Student details answer 2001/5; the attendance call 404s the first N times."""
    paths: list[str] = []
    misses = count()

    def handler(req: httpx.Request) -> httpx.Response:
        paths.append(req.url.path)
        if req.url.path == DETAILS_PATH:
            return httpx.Response(200, content=fixture("student-details.json"))
        if next(misses) < attendance_404s:
            return httpx.Response(404)
        return httpx.Response(200, content=fixture("attendance-summary.json"))

    return client(handler), paths


def attendance(c: ErpClient) -> Callable[[StudentDetails], Awaitable[list[SubjectAttendance]]]:
    return lambda s: c.get_attendance(TOKEN, s.id, s.current_sem)


async def test_stored_reference_used_when_it_works() -> None:  # A-33
    c, paths = refresh_client(0)
    current = StudentDetails(id=2001, current_sem=5)
    subjects, used = await c.with_student_refresh(TOKEN, AUID, current, attendance(c))
    assert len(subjects) == 6
    assert used == current
    assert paths == ["/api/student/2001/attendance/5"]


async def test_404_refetches_details_once_and_retries() -> None:  # A-33, A-45
    c, paths = refresh_client(1)
    subjects, used = await c.with_student_refresh(TOKEN, AUID, STALE, attendance(c))
    assert len(subjects) == 6
    assert (used.id, used.current_sem) == (2001, 5)  # the caller stores the new reference
    assert paths == [
        "/api/student/1999/attendance/4",
        DETAILS_PATH,
        "/api/student/2001/attendance/5",
    ]


async def test_second_404_is_student_not_found() -> None:  # A-33, A-45
    c, paths = refresh_client(2)
    with pytest.raises(ErpStudentNotFound) as info:
        await c.with_student_refresh(TOKEN, AUID, STALE, attendance(c))
    assert info.value.code == "ERP_SCHEMA_CHANGED"
    assert info.value.endpoint == "attendance_summary"
    assert (info.value.__cause__, info.value.__context__) == (None, None)
    assert paths.count(DETAILS_PATH) == 1  # refetched once, not in a loop


async def test_no_stored_reference_fetches_details_first() -> None:  # A-33
    c, paths = refresh_client(0)
    _, used = await c.with_student_refresh(TOKEN, AUID, None, attendance(c))
    assert (used.id, used.current_sem) == (2001, 5)
    assert paths == [DETAILS_PATH, "/api/student/2001/attendance/5"]


async def test_404_with_fresh_details_does_not_refetch_again() -> None:  # A-33, A-45
    c, paths = refresh_client(1)
    with pytest.raises(ErpStudentNotFound):
        await c.with_student_refresh(TOKEN, AUID, None, attendance(c))
    assert paths.count(DETAILS_PATH) == 1


@pytest.mark.parametrize(("status", "expected"), [(401, ErpTokenRejected), (503, ErpUnavailable)])
async def test_other_errors_pass_through_without_refetch(  # A-33
    status: int, expected: type[ErpError]
) -> None:
    paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        paths.append(req.url.path)
        return httpx.Response(status)

    c = client(handler)
    with pytest.raises(expected):
        await c.with_student_refresh(TOKEN, AUID, STALE, attendance(c))
    assert DETAILS_PATH not in paths

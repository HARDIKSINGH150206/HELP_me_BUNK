"""Mock ERP for dev and tests (task P4-01; ARCHITECTURE §17; DECISIONS A-44).

Serves the synthetic fixtures in `fixtures/` (P1-07) on the ERP-CONTRACT §3
paths. Both ERP hosts (`ERP_AUTH_URL`, `ERP_API_URL`) point at this one app.
Tests and scripts use this, never the real ERP (CLAUDE.md hard rule 2).

ERP routes (every body is wrapped as `{data, status, success}`, except a wrong
password: 401 `{details, message, timestamp}`, as the real ERP sends it):

    POST /api/authenticate                                          authenticate
    GET  /api/student/getStudentDetailsBasedOnAuidAndStrudentId     student_details
    GET  /api/student/{student_id}/attendance/{semester}            attendance
    GET  /api/academic/timeTableDetailsOfStudentOrEmployeeForMobile calendar_month

Login succeeds with password `mock-password` and any username. Data routes
need `Authorization: Bearer {token}` from that login. Each username gets the
default scenario (`normal`) unless `/__admin/users` maps it to another one.

Admin API, for tests and manual drills (dev only; the port binds to localhost):

    POST /__admin/config         {default_scenario?, token_ttl_s?, fault?}
                                 fault = {kind: "status"|"slow", status?, delay_s?,
                                          target?: "all"|"auth"|"data"|<route name>,
                                          times?: next N matching requests}
    POST /__admin/users          {"<username>": "<scenario>", ...}
    POST /__admin/expire-tokens  every issued token stops working
    GET  /__admin/stats          requests per route and status, in-flight, max concurrent
    POST /__admin/reset          back to the defaults

A changed response shape is the `changed-shape` scenario; instant token
expiry is `token_ttl_s: 0`. Logs carry the method, route name and status
only: no tokens, usernames or query strings.
"""

import asyncio
import calendar
import copy
import json
import logging
import secrets
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MOCK_PASSWORD = "mock-password"  # noqa: S105 (the mock's fixed, fake password)
DEFAULT_SCENARIO = "normal"
# Placeholder until P1-06 measures the real lifetime.
DEFAULT_TOKEN_TTL_S = 3600.0
RETRY_AFTER_S = 30
AUTH_ROUTES = frozenset({"authenticate"})
ERP_ROUTES = frozenset({"authenticate", "student_details", "attendance", "calendar_month"})

# uvicorn configures this logger, so the lines show in `docker compose logs mock-erp`.
log = logging.getLogger("uvicorn.error")

Json = dict[str, Any]


def wrap(data: Any, status: int = 200, success: bool = True) -> Json:
    return {"data": data, "status": status, "success": success}


def login_rejected_body() -> Json:
    """A wrong-password body in the shape the real ERP sends (ERP-CONTRACT §3.1):
    three strings, `timestamp` in ISO 8601. The values are made up."""
    now = datetime.now(UTC).isoformat(timespec="milliseconds")
    return {
        "details": "uri=/api/authenticate",
        "message": "Mock ERP: wrong username or password",
        "timestamp": now,
    }


class ErpError(Exception):
    """An ERP-style error response: the wrapper with `data: null`, or `body`."""

    def __init__(
        self, status: int, headers: dict[str, str] | None = None, body: Json | None = None
    ) -> None:
        super().__init__(status)
        self.status = status
        self.headers = headers
        self.body = body


class Fault(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["status", "slow"]
    status: Literal[401, 403, 404, 429, 500, 502, 503] = 503
    delay_s: float = Field(default=0.0, ge=0, le=120)
    target: str = "all"
    times: int | None = Field(default=None, ge=1)


class ConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_scenario: str | None = None
    token_ttl_s: float | None = Field(default=None, ge=0)
    fault: Fault | None = None


@dataclass
class Session:
    username: str
    scenario: str
    issued_at: float


@dataclass
class State:
    default_scenario: str = DEFAULT_SCENARIO
    token_ttl_s: float = DEFAULT_TOKEN_TTL_S
    fault: Fault | None = None
    users: dict[str, str] = field(default_factory=dict)
    tokens: dict[str, Session] = field(default_factory=dict)
    requests: Counter[tuple[str, int]] = field(default_factory=Counter)
    in_flight: int = 0
    max_concurrent: int = 0


def load_fixtures(root: Path) -> dict[str, dict[str, Json]]:
    """{scenario: {filename: parsed JSON}} for every scenario folder."""
    return {
        folder.name: {f.name: json.loads(f.read_text()) for f in sorted(folder.glob("*.json"))}
        for folder in sorted(p for p in root.iterdir() if p.is_dir())
    }


def create_app(fixtures_dir: Path = FIXTURES) -> FastAPI:
    fixtures = load_fixtures(fixtures_dir)
    if DEFAULT_SCENARIO not in fixtures:
        raise RuntimeError(f"no '{DEFAULT_SCENARIO}' scenario in {fixtures_dir}")
    state = State()
    app = FastAPI(title="mock-erp", docs_url=None, redoc_url=None, openapi_url=None)

    def scenario_of(name: str) -> str:
        if name not in fixtures:
            raise StarletteHTTPException(422, f"unknown scenario {name!r}")
        return name

    def fixture(scenario: str, filename: str) -> Json:
        return copy.deepcopy(fixtures[scenario][filename])

    # ---- ERP routes ------------------------------------------------------------

    async def guard(request: Request) -> AsyncIterator[None]:
        """Counts concurrency and applies the configured fault to ERP routes."""
        route = request.scope["route"].name
        state.in_flight += 1
        state.max_concurrent = max(state.max_concurrent, state.in_flight)
        try:
            fault = state.fault
            if fault is not None and _matches(fault.target, route):
                if fault.times is not None:
                    fault.times -= 1
                    if fault.times == 0:
                        state.fault = None
                if fault.kind == "slow":
                    await asyncio.sleep(fault.delay_s)
                else:
                    headers = {"Retry-After": str(RETRY_AFTER_S)} if fault.status == 429 else None
                    raise ErpError(fault.status, headers)
            yield
        finally:
            state.in_flight -= 1

    def session(authorization: Annotated[str | None, Header()] = None) -> Session:
        scheme, _, token = (authorization or "").partition(" ")
        s = state.tokens.get(token) if scheme == "Bearer" else None
        if s is None or time.time() >= s.issued_at + state.token_ttl_s:
            raise ErpError(401)
        return s

    Guard = Depends(guard)
    CurrentSession = Annotated[Session, Depends(session)]

    class LoginIn(BaseModel):
        username: str
        password: str

    @app.post("/api/authenticate", name="authenticate", dependencies=[Guard])
    async def authenticate(body: LoginIn) -> Json:
        if body.password != MOCK_PASSWORD:
            raise ErpError(401, body=login_rejected_body())
        scenario = state.users.get(body.username, state.default_scenario)
        token = secrets.token_urlsafe(24)
        state.tokens[token] = Session(body.username, scenario, time.time())
        out = fixture(scenario, "authenticate.json")
        out["data"]["token"] = token
        return out

    @app.get(
        "/api/student/getStudentDetailsBasedOnAuidAndStrudentId",
        name="student_details",
        dependencies=[Guard],
    )
    async def student_details(s: CurrentSession, auid: str = "") -> Json:
        out = fixture(s.scenario, "student-details.json")
        if auid != s.username:  # the login username is the auid (ERP-CONTRACT §2)
            out["data"] = []
        return out

    def check_student(s: Session, student_id: int, semester: int | None = None) -> None:
        details = fixtures[s.scenario]["student-details.json"]["data"][0]
        if student_id != details["id"] or semester not in (None, details["current_sem"]):
            raise ErpError(404)

    @app.get(
        "/api/student/{student_id}/attendance/{semester}", name="attendance", dependencies=[Guard]
    )
    async def attendance(s: CurrentSession, student_id: int, semester: int) -> Json:
        check_student(s, student_id, semester)
        return fixture(s.scenario, "attendance-summary.json")

    @app.get(
        "/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile",
        name="calendar_month",
        dependencies=[Guard],
    )
    async def calendar_month(
        s: CurrentSession,
        student_id: int,
        year: Annotated[int, Query(ge=2000, le=2100)],
        month: Annotated[int, Query(ge=1, le=12)],
    ) -> Json:
        check_student(s, student_id)
        filename = f"calendar-month-{year}-{month:02d}.json"
        if filename in fixtures[s.scenario]:
            return fixture(s.scenario, filename)
        # Nothing published that month: one empty list per day (ERP-CONTRACT §3.6).
        return wrap([[] for _ in range(calendar.monthrange(year, month)[1])])

    # ---- Admin and health --------------------------------------------------------

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/__admin/config")
    async def configure(body: ConfigIn) -> Json:
        if body.default_scenario is not None:
            state.default_scenario = scenario_of(body.default_scenario)
        if body.token_ttl_s is not None:
            state.token_ttl_s = body.token_ttl_s
        if body.fault is not None:
            if not (
                body.fault.target in ("all", "auth", "data") or body.fault.target in ERP_ROUTES
            ):
                raise StarletteHTTPException(422, f"unknown fault target {body.fault.target!r}")
            state.fault = body.fault
        return _config(state)

    @app.post("/__admin/users")
    async def map_users(body: dict[str, str]) -> Json:
        state.users.update({user: scenario_of(name) for user, name in body.items()})
        return {"users": len(state.users)}

    @app.post("/__admin/expire-tokens")
    async def expire_tokens() -> Json:
        expired = len(state.tokens)
        state.tokens.clear()
        return {"expired": expired}

    @app.get("/__admin/stats")
    async def stats() -> Json:
        by_route: dict[str, dict[str, int]] = {}
        for (route, status), n in sorted(state.requests.items()):
            by_route.setdefault(route, {})[str(status)] = n
        return {
            "requests": by_route,
            "in_flight": state.in_flight,
            "max_concurrent": state.max_concurrent,
            "scenarios": sorted(fixtures),
            **_config(state),
        }

    @app.post("/__admin/reset")
    async def reset() -> Json:
        fresh = State()
        for f in fields(State):
            setattr(state, f.name, getattr(fresh, f.name))
        return _config(state)

    # ---- Errors, request counting and logs ----------------------------------------

    @app.exception_handler(ErpError)
    async def erp_error(_: Request, exc: Exception) -> Response:
        if not isinstance(exc, ErpError):
            raise exc
        body = exc.body if exc.body is not None else wrap(None, exc.status, False)
        return JSONResponse(body, status_code=exc.status, headers=exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: Exception) -> Response:
        if not isinstance(exc, StarletteHTTPException):
            raise exc
        return JSONResponse(
            {**wrap(None, exc.status_code, False), "detail": exc.detail},
            status_code=exc.status_code,
        )

    @app.middleware("http")
    async def count_and_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        route = request.scope.get("route")
        name = route.name if route is not None else "unmatched"
        if name in ERP_ROUTES:
            state.requests[(name, response.status_code)] += 1
        log.info("%s %s %s", request.method, name, response.status_code)
        return response

    return app


def _matches(target: str, route: str) -> bool:
    if target == "all":
        return True
    if target == "auth":
        return route in AUTH_ROUTES
    if target == "data":
        return route not in AUTH_ROUTES
    return target == route


def _config(state: State) -> Json:
    return {
        "default_scenario": state.default_scenario,
        "token_ttl_s": state.token_ttl_s,
        "fault": state.fault.model_dump() if state.fault else None,
        "users": dict(state.users),
    }


app = create_app()

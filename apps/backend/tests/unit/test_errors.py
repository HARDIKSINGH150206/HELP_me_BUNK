from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from pydantic import BaseModel

from app.core.errors import AppError
from app.main import create_app
from tests.conftest import FAKE_ENV

SECRET_DETAIL = "db password is hunter2"


class Body(BaseModel):
    name: str
    count: int


def _app_with_test_routes() -> FastAPI:
    app = create_app()
    router = APIRouter()

    @router.post("/echo")
    async def echo(body: Body) -> Body:
        return body

    @router.get("/conflict")
    async def conflict() -> None:
        raise AppError("USERNAME_TAKEN", 409, "That username is taken.", {"username": "taken"})

    @router.get("/limited")
    async def limited() -> None:
        raise AppError("RATE_LIMITED", 429, "Too many attempts.", headers={"Retry-After": "60"})

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError(SECRET_DETAIL)

    app.include_router(router, prefix="/test")
    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    # raise_app_exceptions=False: we want the 500 response, as a real client would get it.
    transport = httpx.ASGITransport(app=_app_with_test_routes(), raise_app_exceptions=False)
    # Same-origin, as the SPA would send it (AUTH-11).
    headers = {"Origin": FAKE_ENV["APP_ORIGIN"]}
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as c:
        yield c


async def test_unknown_route_is_not_found(client: httpx.AsyncClient) -> None:  # SRS §4
    resp = await client.get("/api/v1/nope")
    assert resp.status_code == 404
    assert resp.json() == {"error": {"code": "NOT_FOUND", "message": "Not found."}}


async def test_wrong_method_is_not_found(client: httpx.AsyncClient) -> None:  # SRS §4
    resp = await client.delete("/api/v1/health")
    assert resp.status_code == 405
    assert resp.json()["error"]["code"] == "NOT_FOUND"


async def test_validation_error_shape(client: httpx.AsyncClient) -> None:  # SRS §4
    resp = await client.post("/test/echo", json={"name": "a", "count": "many"})
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["fields"] == {"count": "int_parsing"}


async def test_app_error_passes_through(client: httpx.AsyncClient) -> None:  # SRS §4
    resp = await client.get("/test/conflict")
    assert resp.status_code == 409
    assert resp.json() == {
        "error": {
            "code": "USERNAME_TAKEN",
            "message": "That username is taken.",
            "fields": {"username": "taken"},
        }
    }


async def test_app_error_headers(client: httpx.AsyncClient) -> None:  # SRS §4 (Retry-After)
    resp = await client.get("/test/limited")
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == "60"


async def test_unhandled_exception_hides_details(client: httpx.AsyncClient) -> None:  # SRS §4
    resp = await client.get("/test/boom")
    assert resp.status_code == 500
    assert resp.json() == {
        "error": {"code": "INTERNAL_ERROR", "message": "Something went wrong. Please try again."}
    }
    assert SECRET_DETAIL not in resp.text
    assert "Traceback" not in resp.text

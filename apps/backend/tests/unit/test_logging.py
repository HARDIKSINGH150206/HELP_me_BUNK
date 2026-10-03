import json

import httpx
import pytest
import structlog

from app.core.logging import configure_logging, redact_sensitive
from app.main import create_app


def test_redaction_drops_sensitive_keys() -> None:  # SEC-04 (partial), rule 6
    event = {
        "event": "login",
        "user_id": "u1",
        "password": "p",
        "session_token": "t",
        "Cookie": "c",
        "client_secret": "s",
        "Authorization": "a",
        "erp_username": "e",
        "nested": {"ok": 1, "access_token": "t", "items": [{"password": "p", "keep": 2}]},
    }
    out = redact_sensitive(None, "info", event)
    assert out == {
        "event": "login",
        "user_id": "u1",
        "nested": {"ok": 1, "items": [{"keep": 2}]},
    }


def test_redaction_in_rendered_logs(capsys: pytest.CaptureFixture[str]) -> None:  # SEC-04 (partial)
    configure_logging()
    structlog.get_logger().info("probe", password="hunter2", erp_password="x", count=3)
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["event"] == "probe"
    assert line["count"] == 3
    assert "hunter2" not in json.dumps(line)
    assert "password" not in line and "erp_password" not in line


async def test_request_id_is_echoed() -> None:  # ARCHITECTURE §15
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        given = await c.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
        generated = await c.get("/api/v1/health")
    assert given.headers["x-request-id"] == "abc-123"
    assert len(generated.headers["x-request-id"]) == 32


async def test_unsafe_request_id_is_replaced() -> None:  # ARCHITECTURE §15 (no log injection)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        resp = await c.get("/api/v1/health", headers={"X-Request-ID": "bad id\nwith newline"})
    assert resp.headers["x-request-id"] != "bad id\nwith newline"

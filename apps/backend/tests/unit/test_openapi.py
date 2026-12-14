"""P5-06: the exported OpenAPI schema matches the running app and the committed file."""

from pathlib import Path

import pytest

from app.main import create_app, openapi_schema
from scripts.openapi import render

COMMITTED = Path(__file__).resolve().parents[3] / "web" / "src" / "api" / "openapi.json"


def test_export_matches_the_app_the_api_serves() -> None:  # ARCH §12
    # The exporter builds a bare app; this proves it has the same routes and models
    # as create_app(), so the frontend types describe what production serves.
    assert openapi_schema() == create_app().openapi()


def test_export_needs_no_settings(monkeypatch: pytest.MonkeyPatch) -> None:  # ARCH §12
    for key in ("SESSION_SECRET", "DATABASE_URL", "REDIS_URL", "ERP_SEAL_PUBLIC_KEY"):
        monkeypatch.delenv(key, raising=False)
    assert "/api/v1/attendance" in openapi_schema()["paths"]


def test_committed_schema_is_up_to_date() -> None:  # P5-06
    assert COMMITTED.read_text(encoding="utf-8") == render(), "run `make types` and commit"


def test_schema_covers_every_documented_route() -> None:  # ARCH §12
    paths = set(openapi_schema()["paths"])
    documented = {
        "/me", "/me/settings", "/me/export",
        "/erp/link", "/erp/refresh",
        "/attendance", "/attendance/history", "/attendance/semester", "/attendance/simulate",
        "/calendar", "/calendar/today",
        "/sync", "/sync/{job_id}",
        "/admin/health", "/admin/terms", "/admin/terms/{term_id}",
        "/health", "/ready",
    }  # fmt: skip
    assert {f"/api/v1{p}" for p in documented} <= paths

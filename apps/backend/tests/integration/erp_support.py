"""Mock ERP fixtures shared by the ERP integration tests (re-exported by conftest.py).

The ERP is `tools/mock-erp` served in-process over `httpx.ASGITransport`, with
its admin API injecting faults. Nothing here calls a real ERP or the network
(CLAUDE.md hard rule 2).
"""

import importlib.util
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import CredentialMode, get_worker_erp_settings
from app.db.models import ErpLink
from app.erp.circuit import CircuitBreaker
from app.erp.client import ErpClient, make_http_client, user_agent
from app.erp.credentials import make_credential_provider

MOCK_ERP = Path(__file__).resolve().parents[4] / "tools" / "mock-erp" / "main.py"


def _load_mock_erp() -> Any:
    spec = importlib.util.spec_from_file_location("mock_erp_main", MOCK_ERP)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mock_erp = _load_mock_erp()


@pytest.fixture
def erp_app() -> FastAPI:
    app: FastAPI = mock_erp.create_app()
    return app


@pytest.fixture
async def admin(erp_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=erp_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://mock-erp") as client:
        yield client


@pytest.fixture
async def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # erp_user_id is unique and the mock gives every login the same one.
    async with engine.begin() as conn:
        await conn.execute(delete(ErpLink))
    return async_sessionmaker(engine, expire_on_commit=False)


def make_ctx(
    mode: CredentialMode,
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    monkeypatch.setenv("ERP_CREDENTIAL_MODE", mode)
    get_worker_erp_settings.cache_clear()
    http = make_http_client(
        user_agent("https://app.example"), transport=httpx.ASGITransport(app=erp_app)
    )
    client = ErpClient(http, "http://mock-erp", "http://mock-erp")
    return {
        "sessions": sessions,
        "app_redis": redis,
        "client": client,
        "creds": make_credential_provider(get_worker_erp_settings(), redis, client),
        "circuit": CircuitBreaker(redis),
        "job_try": 1,
    }


@pytest.fixture
def ctx(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    erp_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    return make_ctx("token_only", sessions, redis, erp_app, monkeypatch)

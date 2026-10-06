"""Run with the backend venv: `make test-backend` (or `cd apps/backend && uv run pytest
-c pyproject.toml ../../tools/mock-erp/tests`)."""

import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from main import create_app


@pytest.fixture
async def erp() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://mock-erp") as client:
        yield client

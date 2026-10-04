"""Integration tests against a real Postgres (ARCHITECTURE §17).

They run only when TEST_DATABASE_URL is set (CI sets it; locally use
`make test-integration`). The database name must end in `_test`: these tests
downgrade the schema to nothing, so they must never point at real data.
"""

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = url
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL", "")
    if not raw:
        pytest.skip("TEST_DATABASE_URL not set (run `make test-integration`)")
    url = make_url(raw).set(drivername="postgresql+asyncpg")
    if not (url.database or "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must name a database ending in _test")
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated(database_url: str) -> Iterator[str]:
    """The test database at the latest migration."""
    command.upgrade(alembic_config(database_url), "head")
    yield database_url


@pytest.fixture
async def engine(migrated: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated)
    yield engine
    await engine.dispose()

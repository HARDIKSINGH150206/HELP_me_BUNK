import asyncio

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import Base

from .conftest import alembic_config

pytestmark = pytest.mark.integration


def _tables(url: str) -> set[str]:
    async def run() -> set[str]:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                names = await conn.run_sync(lambda c: inspect(c).get_table_names())
                return set(names)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _diff(url: str) -> list[object]:
    def compare(connection: Connection) -> list[object]:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        return list(compare_metadata(context, Base.metadata))

    async def run() -> list[object]:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                return await conn.run_sync(compare)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_upgrade_downgrade_upgrade(migrated: str) -> None:  # ARCH §6, CLAUDE.md rule 7
    config = alembic_config(migrated)
    assert set(Base.metadata.tables) <= _tables(migrated)

    command.downgrade(config, "base")
    assert _tables(migrated) <= {"alembic_version"}

    command.upgrade(config, "head")
    assert set(Base.metadata.tables) <= _tables(migrated)


def test_models_match_the_migrations(migrated: str) -> None:  # ARCH §6
    assert _diff(migrated) == []

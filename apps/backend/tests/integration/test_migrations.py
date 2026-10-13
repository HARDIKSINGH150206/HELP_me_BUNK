import asyncio
import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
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


def _run_sql(url: str, statement: str, **params: object) -> list[object]:
    async def run() -> list[object]:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as conn:
                rows = await conn.execute(text(statement), params)
                return list(rows.scalars()) if rows.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_0002_bot_open_trigger_round_trip(migrated: str) -> None:  # A-50, CLAUDE.md rule 7
    config = alembic_config(migrated)
    user_id, job_id = uuid.uuid4(), uuid.uuid4()
    _run_sql(
        migrated,
        "INSERT INTO users (id, username, email, password_hash)"
        " VALUES (:id, :username, :email, 'not-a-real-hash')",
        id=user_id,
        username=f"mig-{user_id.hex[:8]}",
        email=f"{user_id.hex}@example.test",
    )
    _run_sql(
        migrated,
        "INSERT INTO sync_jobs (id, user_id, kind, trigger, status)"
        " VALUES (:id, :user_id, 'sync', 'bot_open', 'succeeded')",
        id=job_id,
        user_id=user_id,
    )
    try:
        command.downgrade(config, "0001")
        trigger = _run_sql(migrated, "SELECT trigger FROM sync_jobs WHERE id = :id", id=job_id)
        assert trigger == ["bot"]
    finally:
        command.upgrade(config, "head")
        _run_sql(migrated, "DELETE FROM users WHERE id = :id", id=user_id)

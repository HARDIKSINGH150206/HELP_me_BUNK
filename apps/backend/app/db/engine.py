"""Async SQLAlchemy engine (ARCHITECTURE §3). Models arrive in P3-02."""

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import get_settings

_engine: AsyncEngine | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(get_settings().DATABASE_URL, pool_pre_ping=True)
    return _engine


async def ping_db(within_s: float = 1.0) -> bool:
    """True if Postgres answers `SELECT 1` within `within_s` seconds (SRS OPS-02)."""
    try:
        async with asyncio.timeout(within_s):
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def dispose_engine() -> None:
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None

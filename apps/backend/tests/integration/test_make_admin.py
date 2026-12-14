"""`make admin` (AUTHZ-03; A-73): grant and revoke /admin access by username."""

import os
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db.models import User
from app.services.users import set_admin
from scripts import make_admin

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
async def clean(engine: AsyncEngine) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))
    yield
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users CASCADE"))


async def add_user(engine: AsyncEngine, username: str, deleted: bool = False) -> None:
    async with AsyncSession(engine) as db:
        db.add(
            User(
                username=username,
                email=f"{username}@example.test",
                password_hash="x",
                deleted_at=None if not deleted else text("now()"),
            )
        )
        await db.commit()


async def admin_flag(engine: AsyncEngine, username: str) -> bool:
    async with AsyncSession(engine) as db:
        return bool(await db.scalar(select(User.is_admin).where(User.username == username)))


async def test_grant_and_revoke(engine: AsyncEngine) -> None:  # AUTHZ-03
    await add_user(engine, "student_1")
    async with AsyncSession(engine) as db:
        assert await set_admin(db, "  Student_1 ", True)
    assert await admin_flag(engine, "student_1")
    async with AsyncSession(engine) as db:
        assert await set_admin(db, "student_1", False)
    assert not await admin_flag(engine, "student_1")


async def test_unknown_or_deleted_account(engine: AsyncEngine) -> None:  # AUTHZ-03
    await add_user(engine, "gone", deleted=True)
    async with AsyncSession(engine) as db:
        assert not await set_admin(db, "nobody", True)
        assert not await set_admin(db, "gone", True)
    assert not await admin_flag(engine, "gone")


async def test_script(engine: AsyncEngine) -> None:  # A-73
    await add_user(engine, "student_1")
    url = os.environ["TEST_DATABASE_URL"]
    assert await make_admin.run(url, "student_1", True)
    assert await admin_flag(engine, "student_1")
    assert not await make_admin.run(url, "nobody", True)

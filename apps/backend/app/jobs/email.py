"""Email jobs, run by worker-bot (SRS AUTH-10)."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import password_reset


async def send_password_reset(ctx: dict[str, Any], user_id: str) -> None:
    async with AsyncSession(ctx["engine"], expire_on_commit=False) as db:
        await password_reset.send_reset_email(
            db, ctx["app_redis"], ctx["mailer"], uuid.UUID(user_id), ctx["app_origin"]
        )

"""The signed-in student's account (SRS ATT-06, ACC-01, ACC-02, BOT-19; A-55)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import CurrentSession, Db, RedisDep, SettingsDep, client_ip
from app.attendance.rules import MAX_TARGET, MIN_TARGET
from app.core.security import PASSWORD_MAX, keyed_hash
from app.core.sessions import COOKIE_NAME
from app.services import account

router = APIRouter(prefix="/me", tags=["account"])

EXPORT_FILENAME = "help-me-bunk-export.json"


class TelegramOut(BaseModel):
    active: bool  # false once the student blocked the bot
    alerts_on: bool
    briefing_on: bool


class MeOut(BaseModel):
    username: str
    email: str
    target_pct: int
    is_admin: bool
    created_at: datetime
    telegram: TelegramOut | None  # null when Telegram isn't connected


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_pct: Annotated[int, Field(ge=MIN_TARGET, le=MAX_TARGET, strict=True)] | None = None
    alerts_on: bool | None = None
    briefing_on: bool | None = None


class DeleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=PASSWORD_MAX)


def _out(p: account.Profile) -> MeOut:
    return MeOut(
        username=p.username,
        email=p.email,
        target_pct=p.target_pct,
        is_admin=p.is_admin,
        created_at=p.created_at,
        telegram=(
            None
            if p.telegram is None
            else TelegramOut(
                active=p.telegram.active,
                alerts_on=p.telegram.alerts_on,
                briefing_on=p.telegram.briefing_on,
            )
        ),
    )


def _ip_hash(request: Request, settings: SettingsDep) -> str:
    return keyed_hash(client_ip(request), settings.AUDIT_IP_SALT)


@router.get("")
async def get_me(session: CurrentSession, db: Db) -> MeOut:
    return _out(await account.profile(db, session.user_id))


@router.patch("/settings")
async def patch_settings(body: SettingsIn, session: CurrentSession, db: Db) -> MeOut:
    profile = await account.update_settings(
        db,
        session.user_id,
        target_pct=body.target_pct,
        alerts_on=body.alerts_on,
        briefing_on=body.briefing_on,
    )
    return _out(profile)


@router.get("/export", response_class=JSONResponse)
async def export(
    session: CurrentSession, request: Request, db: Db, redis: RedisDep, settings: SettingsDep
) -> JSONResponse:
    data = await account.export(db, redis, session.user_id, _ip_hash(request, settings))
    return JSONResponse(
        data,
        headers={
            "Content-Disposition": f'attachment; filename="{EXPORT_FILENAME}"',
            "Cache-Control": "no-store",
        },
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_me(
    body: DeleteIn,
    session: CurrentSession,
    request: Request,
    response: Response,
    db: Db,
    redis: RedisDep,
    settings: SettingsDep,
) -> None:
    await account.delete_account(
        db, redis, session.user_id, body.password, _ip_hash(request, settings)
    )
    response.delete_cookie(COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")

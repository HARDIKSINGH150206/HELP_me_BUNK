"""Register, log in, log out, password reset (SRS AUTH-01…AUTH-10, AUTH-07 limits as in A-19)."""

import re
from typing import Annotated

import structlog
from fastapi import APIRouter, Request, Response, status
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
)
from pydantic_core import PydanticCustomError

from app.api.deps import CurrentSession, Db, QueueDep, RedisDep, SettingsDep, client_ip
from app.core import ratelimit
from app.core.config import ApiSettings
from app.core.security import PASSWORD_MAX, PASSWORD_MIN, is_breached, keyed_hash
from app.core.sessions import (
    ABSOLUTE_S,
    COOKIE_NAME,
    cookie_value,
    create_session,
    delete_session,
    sid_from_cookie,
)
from app.db.models import User
from app.services import audit, password_reset
from app.services.activity import record_web_activity
from app.services.users import log_in, register_user

log = structlog.get_logger()

router = APIRouter(prefix="/auth", tags=["auth"])

_USERNAME = re.compile(r"^[a-z0-9_]+$")
# A basic RFC 5322 shape check (SRS 6.2): one @, no spaces, a dot in the domain.
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _username(value: str) -> str:
    value = value.lower()
    if not _USERNAME.match(value):
        raise PydanticCustomError("username_chars", "Use only letters, digits and underscores.")
    return value


def _email(value: str) -> str:
    value = value.lower()
    if not _EMAIL.match(value):
        raise PydanticCustomError("email_invalid", "Enter a valid email address.")
    return value


Username = Annotated[str, Field(min_length=3, max_length=32), AfterValidator(_username)]
Email = Annotated[str, Field(max_length=254), AfterValidator(_email)]
Password = Annotated[str, Field(min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)]


def _not_breached(value: str) -> str:  # AUTH-03
    if is_breached(value):
        raise PydanticCustomError("breached", "This password is too common.")
    return value


def _confirm_matches(value: str, info: ValidationInfo) -> str:
    if "password" in info.data and value != info.data["password"]:
        raise PydanticCustomError("mismatch", "Passwords don't match.")
    return value


class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    email: Email
    password: Password
    password_confirm: str = Field(max_length=PASSWORD_MAX)

    # Field validators (not a model validator) so errors name the field (SRS §4).
    @field_validator("password")
    @classmethod
    def _password_rules(cls, value: str, info: ValidationInfo) -> str:  # AUTH-03
        if value.lower() == info.data.get("username"):
            raise PydanticCustomError("same_as_username", "Password can't be your username.")
        return _not_breached(value)

    _password_confirm = field_validator("password_confirm")(_confirm_matches)


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX)


class ResetRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email


class ResetConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=128)
    # Not-the-username (AUTH-03) is checked once the token names the user.
    password: Annotated[Password, AfterValidator(_not_breached)]
    password_confirm: str = Field(max_length=PASSWORD_MAX)

    _password_confirm = field_validator("password_confirm")(_confirm_matches)


class UserOut(BaseModel):
    username: str
    email: str


async def _start_session(
    request: Request, response: Response, redis: RedisDep, settings: ApiSettings, user: User
) -> None:
    """Rotate: end the session the browser had, if any, then start a new one (AUTH-08)."""
    old = sid_from_cookie(request.cookies.get(COOKIE_NAME), settings.SESSION_SECRET)
    if old:
        await delete_session(redis, old)
    sid = await create_session(redis, user.id)
    response.set_cookie(
        COOKIE_NAME,
        cookie_value(sid, settings.SESSION_SECRET),
        max_age=ABSOLUTE_S,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterIn,
    request: Request,
    response: Response,
    db: Db,
    redis: RedisDep,
    settings: SettingsDep,
) -> UserOut:
    ip_key = keyed_hash(client_ip(request), settings.AUDIT_IP_SALT)
    await ratelimit.hit(redis, ratelimit.REGISTER, ip_key)
    user = await register_user(db, body.username, body.email, body.password)
    await _start_session(request, response, redis, settings, user)
    await record_web_activity(db, redis, user.id, settings.TZ_DISPLAY)
    return UserOut(username=user.username, email=user.email)


@router.post("/login")
async def login(
    body: LoginIn,
    request: Request,
    response: Response,
    db: Db,
    redis: RedisDep,
    settings: SettingsDep,
) -> UserOut:
    ip_key = keyed_hash(client_ip(request), settings.AUDIT_IP_SALT)
    await ratelimit.hit(redis, ratelimit.LOGIN, ip_key)
    user = await log_in(db, redis, body.username, body.password, settings.AUDIT_IP_SALT, ip_key)
    await _start_session(request, response, redis, settings, user)
    await record_web_activity(db, redis, user.id, settings.TZ_DISPLAY)
    return UserOut(username=user.username, email=user.email)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    session: CurrentSession,
    request: Request,
    response: Response,
    db: Db,
    redis: RedisDep,
    settings: SettingsDep,
) -> None:
    await delete_session(redis, session.sid)
    audit.add(
        db,
        audit.Action.LOGOUT,
        session.user_id,
        keyed_hash(client_ip(request), settings.AUDIT_IP_SALT),
    )
    await db.commit()
    response.delete_cookie(COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")


@router.post(
    "/password-reset/request", status_code=status.HTTP_202_ACCEPTED, response_class=Response
)
async def request_password_reset(
    body: ResetRequestIn,
    request: Request,
    db: Db,
    redis: RedisDep,
    queue: QueueDep,
    settings: SettingsDep,
) -> None:
    """Always 202, whether or not the email has an account (AUTH-05, AUTH-10)."""
    ip_key = keyed_hash(client_ip(request), settings.AUDIT_IP_SALT)
    await ratelimit.hit(redis, ratelimit.RESET_REQUEST, ip_key)
    user_id = await password_reset.find_user_id(db, body.email)
    if user_id is not None:
        await queue.enqueue_job("send_password_reset", str(user_id))
    log.info("reset_requested")


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_password_reset(
    body: ResetConfirmIn,
    request: Request,
    response: Response,
    db: Db,
    redis: RedisDep,
    settings: SettingsDep,
) -> None:
    ip_hash = keyed_hash(client_ip(request), settings.AUDIT_IP_SALT)
    await password_reset.reset_password(db, redis, body.token, body.password, ip_hash)
    response.delete_cookie(COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")

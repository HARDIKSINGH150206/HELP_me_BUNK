"""One error shape for every API error (SRS §4).

    { "error": { "code": "...", "message": "...", "fields": { ... } } }

No stack traces or raw exception text reach clients. Unexpected exceptions
are logged by type only; details go to Sentry once it is added (P8-03).
"""

from typing import Any

import sentry_sdk
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = structlog.get_logger()


class AppError(Exception):
    def __init__(
        self,
        code: str,
        http_status: int,
        message: str,
        fields: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.http_status = http_status
        self.message = message
        self.fields = fields
        self.headers = headers


def error_body(code: str, message: str, fields: dict[str, str] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return {"error": error}


def error_response(
    status: int,
    code: str,
    message: str,
    fields: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(error_body(code, message, fields), status_code=status, headers=headers)


async def _app_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):
        return await _unhandled(request, exc)
    return error_response(exc.http_status, exc.code, exc.message, exc.fields, exc.headers)


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        return await _unhandled(request, exc)
    fields: dict[str, str] = {}
    for err in exc.errors():
        loc = [str(part) for part in err.get("loc", ()) if part not in ("body", "query", "path")]
        fields[".".join(loc) or "body"] = str(err.get("type", "invalid"))
    return error_response(422, "VALIDATION_ERROR", "Some fields are invalid.", fields)


_HTTP_CODES = {
    401: ("AUTH_REQUIRED", "Please log in."),
    403: ("FORBIDDEN", "You can't do that."),
    404: ("NOT_FOUND", "Not found."),
    405: ("NOT_FOUND", "Not found."),
    413: ("PAYLOAD_TOO_LARGE", "The request is too large."),
}


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return await _unhandled(request, exc)
    code, message = _HTTP_CODES.get(exc.status_code, ("INTERNAL_ERROR", "Something went wrong."))
    status = exc.status_code if exc.status_code in _HTTP_CODES else 500
    return error_response(status, code, message)


async def _unhandled(_request: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_exception", error_type=type(exc).__name__)
    # Handled here, so Sentry wouldn't see it; report it (scrubbed, A-78). No-op when off.
    sentry_sdk.capture_exception(exc)
    return error_response(500, "INTERNAL_ERROR", "Something went wrong. Please try again.")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _unhandled)

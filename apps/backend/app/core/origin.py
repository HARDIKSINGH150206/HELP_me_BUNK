"""CSRF defence: state-changing requests must come from APP_ORIGIN (SRS AUTH-11, ARCHITECTURE §11).

Any method other than GET, HEAD or OPTIONS needs an `Origin` header equal to
APP_ORIGIN; a missing or different one gets 403 FORBIDDEN. The Telegram
webhook is exempt: Telegram sends no Origin, and the route checks its own
secret header instead (BOT-03, A-38).
"""

from collections.abc import Iterable

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import error_response

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class OriginCheckMiddleware:
    def __init__(self, app: ASGIApp, app_origin: str, exempt_paths: Iterable[str] = ()) -> None:
        self.app = app
        self.app_origin = app_origin.rstrip("/")
        self.exempt_paths = frozenset(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] in SAFE_METHODS
            or scope["path"] in self.exempt_paths
        ):
            await self.app(scope, receive, send)
            return

        origin = dict(scope.get("headers", [])).get(b"origin", b"").decode("latin-1")
        if origin != self.app_origin:
            response = error_response(403, "FORBIDDEN", "You can't do that.")
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

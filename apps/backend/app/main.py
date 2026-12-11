"""api entrypoint: `uvicorn app.main:create_app --factory` (ARCHITECTURE §4, §14)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin, attendance, auth, calendar, erp, health, me, sync
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.core.logging import RequestIdMiddleware, configure_logging
from app.core.origin import OriginCheckMiddleware
from app.core.queue import close_queue
from app.core.redis import close_redis
from app.db.engine import dispose_engine

API_PREFIX = "/api/v1"
# Exempt from the Origin check: Telegram sends no Origin; the route checks its secret (A-38).
ORIGIN_EXEMPT = (f"{API_PREFIX}/telegram/webhook",)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    await dispose_engine()
    await close_queue()
    await close_redis()


def create_app() -> FastAPI:
    settings = get_settings()  # fails here, at startup, on a missing or placeholder value
    configure_logging()

    is_dev = settings.APP_ENV == "dev"
    app = FastAPI(
        title="HELP-me-BUNK API",
        debug=False,
        # Interactive docs only in dev (SRS SEC-07, ARCHITECTURE §12).
        docs_url="/docs" if is_dev else None,
        redoc_url="/redoc" if is_dev else None,
        openapi_url="/openapi.json" if is_dev else None,
        lifespan=lifespan,
    )
    # Last added runs first: request IDs are bound before the Origin check answers.
    app.add_middleware(
        OriginCheckMiddleware, app_origin=settings.APP_ORIGIN, exempt_paths=ORIGIN_EXEMPT
    )
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(me.router, prefix=API_PREFIX)
    app.include_router(erp.router, prefix=API_PREFIX)
    app.include_router(sync.router, prefix=API_PREFIX)
    app.include_router(attendance.router, prefix=API_PREFIX)
    app.include_router(calendar.router, prefix=API_PREFIX)
    app.include_router(admin.router, prefix=API_PREFIX)
    return app

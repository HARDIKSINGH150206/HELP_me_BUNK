"""Liveness and readiness (SRS OPS-02). Neither calls the ERP."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core import redis as redis_module
from app.core.errors import error_response
from app.db import engine as db_module

router = APIRouter(tags=["health"])

READY_TIMEOUT_S = 1.0


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", response_model=None)
async def ready() -> dict[str, str] | JSONResponse:
    db_ok, redis_ok = await asyncio.gather(
        db_module.ping_db(READY_TIMEOUT_S), redis_module.ping_redis(READY_TIMEOUT_S)
    )
    if db_ok and redis_ok:
        return {"status": "ready"}
    return error_response(503, "SERVICE_UNAVAILABLE", "The service is not ready.")

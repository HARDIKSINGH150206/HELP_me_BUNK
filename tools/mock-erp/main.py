"""Mock ERP stub for the dev stack (P2-04). P4-01 replaces it with fixtures and fault injection.

It holds no ERP response shapes: every path except /health answers 503.
"""

from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(title="mock-erp (stub)", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def not_built(path: str) -> JSONResponse:
    return JSONResponse(
        {"error": "mock-erp stub; fixtures and fault injection arrive in P4-01"},
        status_code=503,
    )

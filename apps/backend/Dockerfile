# One image for api, worker-erp, worker-bot and scheduler (ARCHITECTURE §4, §14).
# Build from apps/backend:  docker build -t helpmebunk-backend apps/backend
#
# SEC-06: non-root user; base images pinned by digest; dependencies installed
# only from uv.lock (which carries their hashes), never resolved at build time.
# No secrets or .env go into the image: settings come from the environment
# at run time (ARCHITECTURE §10).

# Images are written out in each FROM (not via ARG) so Dependabot can update
# them; keep both python lines on the same digest.
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

# --- build: install locked runtime dependencies into /app/.venv ---------------
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# --- runtime --------------------------------------------------------------------
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY app ./app
COPY migrations ./migrations
# Operator commands run in the api container: telegram_webhook, make_admin (A-80).
COPY scripts ./scripts

USER app:app
EXPOSE 8000

# The api's liveness check (SRS OPS-02). Workers and the scheduler run the same
# image with another command, so their compose service overrides or disables it.
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2)"]

# api by default (ARCHITECTURE §14). Workers and scheduler pass their own command,
# e.g. `arq app.worker_erp.WorkerSettings`.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]

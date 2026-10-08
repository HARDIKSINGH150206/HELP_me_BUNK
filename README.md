# HELP-me-BUNK

Working name (rename pending, decision D-03). A Telegram bot and web app that tells Acharya Institute students, per subject, how many classes they can skip and still stay at or above their attendance target (75% by default), and how many they must attend to recover.

## Documentation

Read the docs in this order. They are the source of truth; if code disagrees with them, fix one of them in the same PR.

1. [PRD](docs/PRD.md): what we're building and why
2. [SRS](docs/SRS.md): requirements, business rules and formulas
3. [Architecture](docs/ARCHITECTURE.md): stack, layout, data model, flows, approved libraries
4. [UI/UX](docs/UI-UX.md): screens, bot messages, states, design tokens
5. [Development plan](docs/DEVELOPMENT-PLAN.md): ordered tasks and the Definition of Done
6. [Decisions](docs/DECISIONS.md): accepted and open decisions
7. [ERP contract](docs/ERP-CONTRACT.md): the ERP endpoints and fields we depend on

[CLAUDE.md](CLAUDE.md) holds the hard rules for working in this repo.

## Layout

```
apps/backend   FastAPI api, Arq workers and scheduler (Python 3.12, uv)
apps/web       React SPA (TypeScript, Vite, pnpm)
tools/         mock-erp (fixtures for tests), erp-probe (owner-only ERP structure capture)
infra/         Nginx and docker compose
docs/          the documents above
```

## Commands

```bash
make help       # list targets
make env-dev    # create or complete .env for local dev
make dev        # docker compose up (postgres, redis, api, worker-bot, mailpit, mock-erp, web; more as they are built)
make dev-down   # docker compose down
make test       # backend + web tests
make lint       # ruff, mypy, import-linter, eslint, tsc
make migrate    # alembic upgrade head on the dev database (inside the dev stack)
make test-integration  # integration tests against helpmebunk_test in the dev Postgres
make openapi    # export the OpenAPI schema
make types      # regenerate apps/web/src/api/schema.d.ts
make keys       # generate a sealed-box key pair for local dev
```

Targets whose tools don't exist yet print the task that adds them and exit with an error.

## Local setup

Install the git hooks once per clone: `uvx pre-commit install` (gitleaks and ruff run on every commit).

For local dev, run:

```bash
make env-dev && make dev
```

`make env-dev` creates `.env` from `.env.example` if it is missing, then fills only empty or `change-me` values with working local ones: random secrets, a real sealed-box key pair, a fake Telegram bot token, `APP_ORIGIN=http://localhost:5173`, `ERP_CREDENTIAL_MODE=token_only`, a provisional `ERP_TOKEN_TTL_SECONDS=3300` (until P1-06) and the `POSTGRES_*` values. It never changes a value you have set and prints variable names only, never values. Keep `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` to letters, digits and `. _ ~ -`, because compose puts them into the database URL unencoded; `make env-dev` warns if they are not.

Web: `cd apps/web && pnpm install`, then `pnpm dev`, `pnpm test`, `pnpm lint`, `pnpm typecheck` or `pnpm build`. With the api running, `pnpm gen:api` regenerates `src/api/schema.d.ts` from its OpenAPI schema. After `pnpm build`, `pnpm size` checks the first-load JS budget (200 KB gzipped, SRS PERF-05).

The deployable backend image (api, workers, scheduler) builds with `docker build -t helpmebunk-backend apps/backend`.

Database: models are in `apps/backend/app/db/models.py`. A schema change needs a new Alembic migration (`cd apps/backend && uv run alembic revision --autogenerate -m "..."`, then review it by hand), with a working downgrade; CI fails if the models and migrations differ (`alembic check`). Integration tests refuse any database whose name doesn't end in `_test`.

After pulling a change to backend dependencies, restart the stack (`make dev-down && make dev`): the api reloads code on change, and would otherwise import a package before `backend-deps` has installed it.

For staging and production, set every value yourself. The app refuses to start while a required value is missing or still a placeholder, and there `SENTRY_DSN_API` is required too.

`make dev` runs `infra/docker-compose.yml`: Postgres 16, Redis 7, the api on `http://localhost:8000` (`/api/v1/health`, `/api/v1/ready`, `/docs`), the mock ERP on port 8100 (serves `tools/mock-erp/fixtures`; faults and scenarios via `/__admin`, see ERP-CONTRACT §5), worker-bot (email jobs only until P6-01; restart it after changing job code), Mailpit, which catches every email worker-bot sends (read them at `http://localhost:8025`), and the web app on `http://localhost:5173` (Vite proxies `/api` to the api). All ports bind to localhost only. worker-erp and scheduler are defined under the `later` profile until their tasks build them; start them early with `docker compose -f infra/docker-compose.yml --env-file .env --profile later up`.

## CI

GitHub Actions (`.github/workflows/`) runs on every PR and on pushes to `main`:

- `ci-backend`: `make lint-backend` and `make test-backend` with Postgres and Redis services, pip-audit on the locked dependencies, and a build of the backend image. Runs when `apps/backend/`, the `Makefile` or the workflow changes.
- `ci-web`: `make lint-web`, `make test-web`, `pnpm build`, the bundle budget and `pnpm audit --audit-level high`. Runs when `apps/web/`, the `Makefile` or the workflow changes.
- `ci-secrets`: gitleaks over the full history, on every PR and push.

## Rules that matter most

- Never put secrets, real student data, real ERP responses or real ERP credentials in code, tests, fixtures, logs or commits.
- Never call the real ERP from tests or scripts. Use `tools/mock-erp`. The only exception is `tools/erp-probe`, run by hand by the owner.
- Attendance maths lives only in `apps/backend/app/attendance/`.

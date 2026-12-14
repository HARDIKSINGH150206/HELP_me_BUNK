# Targets whose tools don't exist yet print the task that adds them and fail,
# so nothing passes silently. Replace each stub in the task named.

.DEFAULT_GOAL := help
.PHONY: help env-dev dev dev-down test test-backend test-integration test-web lint lint-backend lint-web types migrate keys openapi telegram-webhook admin e2e-up e2e e2e-down

define not_yet
	@echo "make $@: added in $(1) (docs/DEVELOPMENT-PLAN.md)" >&2; exit 1
endef

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-13s %s\n", $$1, $$2}'

env-dev: ## Create or complete .env for local dev (never overwrites a value you set)
	cd apps/backend && uv run python -m scripts.env_dev --example ../../.env.example --env ../../.env

COMPOSE := docker compose -f infra/docker-compose.yml --env-file .env

dev: ## docker compose up (postgres, redis, api, worker-bot, worker-erp, mailpit, mock-erp, web, scheduler)
	$(COMPOSE) up

dev-down: ## docker compose down (volumes kept; add -v by hand to drop them)
	$(COMPOSE) down

test: test-backend test-web ## Backend + web tests

test-backend: ## Backend tests (pytest), plus the mock ERP's own tests
	cd apps/backend && uv run pytest
	cd apps/backend && uv run pytest -c pyproject.toml --rootdir ../../tools/mock-erp ../../tools/mock-erp/tests

test-integration: ## Integration tests: helpmebunk_test in the dev Postgres, Redis db 15 (needs make dev)
	$(COMPOSE) exec -T postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -tAc "SELECT 1 FROM pg_database WHERE datname = '"'"'helpmebunk_test'"'"'" | grep -q 1 || createdb -U "$$POSTGRES_USER" helpmebunk_test'
	set -a && . ./.env && set +a && cd apps/backend && \
		TEST_DATABASE_URL="postgresql+asyncpg://$$POSTGRES_USER:$$POSTGRES_PASSWORD@localhost:$${POSTGRES_PORT:-5432}/helpmebunk_test" \
		TEST_REDIS_URL="redis://localhost:$${REDIS_PORT:-6379}/15" \
		uv run pytest -m integration

test-web: ## Web tests (Vitest)
	cd apps/web && pnpm test

lint: lint-backend lint-web ## ruff, mypy, import-linter, eslint, tsc

lint-backend: ## ruff check + format check, mypy --strict, import-linter; mock ERP and fixture drift
	cd apps/backend && uv run ruff check . && uv run ruff format --check . \
		&& uv run mypy app scripts tests migrations && uv run lint-imports
	cd apps/backend && uv run ruff check ../../tools/mock-erp && uv run ruff format --check ../../tools/mock-erp \
		&& uv run mypy --strict ../../tools/mock-erp/main.py ../../tools/mock-erp/fixtures/generate.py ../../tools/mock-erp/tests
	python3 tools/mock-erp/fixtures/generate.py --check

lint-web: ## eslint, tsc
	cd apps/web && pnpm lint && pnpm typecheck

types: openapi ## Regenerate apps/web/src/api/schema.d.ts from the exported schema
	cd apps/web && pnpm gen:api

migrate: ## alembic upgrade head (dev database, inside the running dev stack)
	$(COMPOSE) exec api uv run --no-sync alembic upgrade head

telegram-webhook: ## setWebhook for APP_ORIGIN (inside the api container; ARGS=info or ARGS=delete)
	$(COMPOSE) exec api uv run --no-sync python -m scripts.telegram_webhook $(ARGS)

admin: ## Make an account an admin: make admin ACCOUNT=<username> (ARGS=--revoke to undo)
	@test -n "$(ACCOUNT)" || { echo "usage: make admin ACCOUNT=<username> [ARGS=--revoke]" >&2; exit 2; }
	$(COMPOSE) exec api uv run --no-sync python -m scripts.make_admin "$(ACCOUNT)" $(ARGS)

E2E := docker compose -p hmb-e2e -f infra/docker-compose.yml --env-file .env

e2e-up: ## Start a throwaway stack for the browser journey test (own volumes, port 8000)
	$(E2E) up -d --build --wait postgres redis mock-erp api worker-erp worker-bot
	$(E2E) exec -T api uv run --no-sync alembic upgrade head

e2e: e2e-up ## Run the full student journey in a browser against the real stack (P8-04)
	cd apps/web && E2E_STACK=1 pnpm e2e; status=$$?; cd ../.. && $(E2E) down -v; exit $$status

e2e-down: ## Remove the e2e stack and its volumes
	$(E2E) down -v

keys: ## Generate a sealed-box key pair (prints both keys)
	cd apps/backend && uv run python -m scripts.keys

openapi: ## Export the OpenAPI schema to apps/web/src/api/openapi.json (no .env needed)
	cd apps/backend && uv run python -m scripts.openapi ../web/src/api/openapi.json

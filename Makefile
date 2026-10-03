# Targets whose tools don't exist yet print the task that adds them and fail,
# so nothing passes silently. Replace each stub in the task named.

.DEFAULT_GOAL := help
.PHONY: help dev test test-backend test-web lint types migrate keys openapi

define not_yet
	@echo "make $@: added in $(1) (docs/DEVELOPMENT-PLAN.md)" >&2; exit 1
endef

help: ## List targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

dev: ## docker compose up (postgres, redis, api, workers, scheduler, mock-erp, web)
	$(call not_yet,P2-04)

test: test-backend test-web ## Backend + web tests

test-backend: ## Backend tests (pytest)
	cd apps/backend && uv run pytest

test-web: ## Web tests (Vitest)
	$(call not_yet,P2-06)

lint: ## ruff, mypy, import-linter, eslint, tsc
	$(call not_yet,P2-03 (backend) and P2-06 (web))

types: ## Regenerate apps/web/src/api/schema.d.ts
	$(call not_yet,P5-06)

migrate: ## alembic upgrade head
	$(call not_yet,P3-02)

keys: ## Generate a sealed-box key pair for local dev
	$(call not_yet,P4-04)

openapi: ## Export the OpenAPI schema
	$(call not_yet,P5-06)

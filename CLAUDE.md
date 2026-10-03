# CLAUDE.md

Guidance for Claude Code in this repository. Read this first, every session.

## What this is

HELP-me-BUNK (working name): a Telegram bot + web app that tells Acharya Institute students, per subject, how many classes they can skip and still stay at or above 75%. It is a **fresh start** in a new repo: nothing from the old project (code, repo or ERP knowledge) is used. The ERP contract is captured from scratch in task P1-05.

## Source of truth

- `docs/PRD.md` — product goals, features and success metrics
- `docs/SRS.md` — requirements and business rules (IDs like `AUTH-06`, `BR-05`)
- `docs/ARCHITECTURE.md` — stack, layout, data model, flows
- `docs/UI-UX.md` — screens, bot messages, states, tokens
- `docs/DEVELOPMENT-PLAN.md` — tasks; work on one task ID at a time
- `docs/DECISIONS.md` — decisions; do not contradict an accepted one without adding a new row
- `docs/ERP-CONTRACT.md` — the ERP endpoints and fields we depend on

If a requirement is unclear or a doc seems wrong, stop and ask. Do not guess.

## Hard rules

1. **Never** put secrets, real student data, real ERP responses or real ERP credentials in code, tests, fixtures, logs or commits.
2. **Never** call the real ERP from tests, scripts or load tests. Use `tools/mock-erp`. The only exception is `tools/erp-probe`, run by hand by the owner with their own account (P1-05); it records structure only and never bypasses CAPTCHA, OTP or device checks.
3. Attendance maths lives only in `apps/backend/app/attendance/`. Integers only. The frontend and bot display API results; they never compute attendance.
4. The `api` process never calls the ERP and never has `ERP_SEAL_PRIVATE_KEY`.
5. ERP data is validated before any write, and a sync writes in one transaction. A bad response must never change stored data; the only exception is the anomaly counters in `erp_links` (SRS 6.3 rule 4).
6. No logging of passwords, tokens, cookies, ERP payloads, roll numbers or attendance values.
7. Every schema change is an Alembic migration with a downgrade.
8. Do not add dependencies, services or frameworks that are not in the Approved libraries table (`docs/ARCHITECTURE.md` §3) without asking.
9. Tests cite the requirement they cover, e.g. `def test_lockout_after_five_failures():  # AUTH-06`.

## Commands

```bash
make dev        # docker compose up (postgres, redis, api, workers, scheduler, mock-erp, web)
make test       # backend + web tests
make lint       # ruff, mypy, eslint, tsc
make migrate    # alembic upgrade head
make openapi    # export OpenAPI schema
make types      # regenerate apps/web/src/api/schema.d.ts
make keys       # generate a sealed-box key pair for local dev
```

## Conventions

- Python 3.12, FastAPI, SQLAlchemy 2.0 async, Pydantic v2, Arq. Type hints everywhere; mypy strict.
- TypeScript strict, React, TanStack Query, Tailwind with the tokens in `docs/UI-UX.md` §11.
- Branch `feat/<task-id>-<slug>`; Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`), task ID in the PR title.
- A task is done only when it meets the Definition of Done in `docs/DEVELOPMENT-PLAN.md` §6. Tick its status in the plan in the same PR.

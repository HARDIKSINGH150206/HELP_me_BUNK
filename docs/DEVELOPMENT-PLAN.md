# Development Plan

**Product:** HELP-me-BUNK (working name)
**Status:** Draft v1, 2 Oct 2026
**Related:** [PRD](PRD.md) · [SRS](SRS.md) · [Architecture](ARCHITECTURE.md) · [UI/UX](UI-UX.md) · [Decisions](DECISIONS.md)

This plan turns the other documents into ordered tasks. Each task names its dependencies and the SRS requirements it must satisfy, so development can start without guessing. One developer, working with Claude Code; about **10 weeks**.

---

## 1. How to use this plan with Claude Code

- **One task per session, one task per branch, one task per PR.** Branch name: `feat/<task-id>-<slug>`, e.g. `feat/P3-01-calculator`.
- Start each session with: *"Read CLAUDE.md and docs/DEVELOPMENT-PLAN.md. Implement task P3-01. Follow the SRS requirements it lists."*
- Use plan mode for any task touching more than 3 files; review the plan before letting it write code.
- A task is done only when it meets the Definition of Done (section 6). Then tick its Status here in the same PR.
- If a task reveals that a document is wrong, fix the document in the same PR and note it in [DECISIONS.md](DECISIONS.md) if it changes a decision.
- Never paste real ERP credentials, real student data or production secrets into a Claude Code session.

## 2. Milestones

```mermaid
flowchart LR
  M0["M0 · Contained<br/>day 2"] --> M1["M1 · Decided + ERP contract<br/>end wk 1"]
  M1 --> M2["M2 · Foundation + calculator<br/>end wk 2"]
  M2 --> M3["M3 · Sync works on mock ERP<br/>end wk 4"]
  M3 --> M4["M4 · Bot usable on staging<br/>end wk 6"]
  M3 --> M5["M5 · Web app complete<br/>end wk 8"]
  M4 --> M6["M6 · Launch-ready<br/>end wk 10"]
  M5 --> M6
```

| Milestone | Gate (must be true to move on) |
| --- | --- |
| M0 Contained | New repo history clean (gitleaks on full history passes). Credential rotation (P0-02 to P0-05) skipped by owner decision (A-30) |
| M1 Decided | D-01, D-03, D-05, D-06 recorded; ERP contract and fixtures captured; token lifetime measured |
| M2 Foundation | CI green on an empty app; calculator merged with the full test suite |
| M3 Sync | Link + sync + every failure mode pass integration tests against the mock ERP; a bad ERP response cannot change stored data |
| M4 Bot | All bot commands work on staging with mock ERP data |
| M5 Web | All screens built with every state from UI-UX section 8; axe clean |
| M6 Launch-ready | Launch checklist (section 7) complete |

## 3. Phases and tasks

Status values: `Todo`, `Doing`, `Done`. Estimates are in working days.

### Phase 0 — Contain the leak and reset the repo (days 1–2, no new code)

The old repo had a production database password and student records in its public history. The owner decided to skip credential rotation and student notification (P0-02 to P0-05, A-30). The old repo and code are not used (A-31).

| ID | Task | Depends on | Done when | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P0-01 | Make the GitHub repo **private** for now | — | Repo visibility is private | 0.1 | Done: old repo made private (not used); new private repo HELP_me_BUNK created with fresh history |
| P0-02 | MongoDB Atlas: change the leaked user's password, check access logs since Feb 2026 for unknown IPs, then delete the database user and the cluster (we are moving to Postgres; old data is not migrated) | — | Old URI fails to connect; cluster deleted | 0.5 | Skipped (owner decision) |
| P0-03 | Telegram: revoke the old bot token in @BotFather and create a new one (store it only in a password manager) | — | Old token returns 401 from the Bot API | 0.1 | Skipped (owner decision) |
| P0-04 | Treat the old Fernet key as compromised; it is not reused anywhere | — | Noted in DECISIONS.md | 0.1 | Skipped (owner decision) |
| P0-05 | Tell the ~12 affected students to change their ERP password (their encrypted ERP passwords were in public history) | — | Message sent to each | 0.5 | Skipped (owner decision) |
| P0-08 | New repo with fresh history (section 4) | — | `gitleaks detect --log-opts="--all"` finds nothing on a fresh clone | 0.5 | Done (fresh history). Rotation in P0-02/P0-03 skipped (owner decision, A-30). New private repo HELP_me_BUNK; old repo not used. 3 Oct 2026: `gitleaks detect --log-opts="--all" -v` on a fresh clone of origin scanned 4 commits, no leaks found |
| P0-09 | On `main`: add `.gitignore` and `.env.example` next to `docs/` and `CLAUDE.md` | P0-08 | `main` contains only docs and config | 0.2 | Done |

### Phase 1 — Decisions and ERP discovery (week 1)

| ID | Task | Depends on | Done when | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P1-05 | Build `tools/erp-probe` and capture the **updated** ERP contract from scratch with **your own account only**: login, attendance, courses, calendar. Run by hand; records structure only (field names, types, nesting, status codes), never values. If login needs CAPTCHA, OTP or device verification, stop and record it under D-07; never bypass it | P0-09 | All four endpoints documented in ERP-CONTRACT.md (or D-07 raised); probe output reviewed by hand; gitleaks clean | 1 | Todo |
| P1-01 | Decide D-01 credential mode (`token_only` or `stored`), using the measured token lifetime | P1-06 | Recorded in DECISIONS.md | 0.2 | Todo |
| P1-02 | Decide D-03 product name | — | Recorded; docs and bot name updated | 0.2 | Todo |
| P1-03 | Decide D-05 hosting (VPS provider, Postgres provider) and D-06 email provider | — | Recorded; accounts created | 0.5 | Todo |
| P1-04 | Start D-02: write to college IT / ERP vendor describing the app, the privacy design and the traffic limits; ask for approval or read-only access | P1-02 | Email sent; reply tracked in DECISIONS.md | 0.5 | Todo |
| P1-06 | Measure the ERP token lifetime with `tools/erp-probe` (log in, call attendance every 15 min until 401) | P1-05 | Lifetime recorded; `ERP_TOKEN_TTL_SECONDS` set | 0.5 | Todo |
| P1-07 | Build sanitized fixtures: replace names, roll numbers and IDs with fake values; keep structure exact. At least: normal, below-75, lab blocks, holiday week, new semester | P1-05 | Fixtures in `tools/mock-erp/fixtures/`; gitleaks clean; reviewed by hand | 1 | Done |
| P1-08 | Confirm with the college office: lab blocks count as 1 class each (BR-07), 74.95% counts as 75% (BR-02), and whether subjects with `is_university_course = 0` are exempt from the 75% rule (D-08) | — | Answer recorded in DECISIONS.md | 0.2 | Todo |

### Phase 2 — Foundation (week 2)

| ID | Task | Depends on | SRS / Arch | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P2-01 | Monorepo scaffold per ARCH §4: folders, root `README.md`, `Makefile` (`dev`, `test`, `lint`, `types`, `migrate`, `keys`, `openapi`), `.gitignore`, `.dockerignore`, `.env.example` | P0-09 | ARCH §4 | 0.5 | Done |
| P2-02 | Backend skeleton: `pyproject.toml` + `uv.lock`, app factory, `Settings` that fails on missing/placeholder secrets, JSON logging with redaction, error handler, `/health`, `/ready` | P2-01 | SEC-01, SEC-07, OPS-02, SRS §4 | 1 | Done |
| P2-03 | Tooling: ruff, mypy strict, pytest + pytest-asyncio, pre-commit (ruff, gitleaks), import-linter contracts (ARCH §4 rules) | P2-02 | SEC-02 | 0.5 | Done |
| P2-04 | `infra/docker-compose.yml` for dev: postgres, redis, api, worker-erp, worker-bot, scheduler, mock-erp stub, web (Vite) | P2-02 | ARCH §14 | 0.5 | Done |
| P2-05 | Backend Dockerfile: one image, non-root user, healthcheck | P2-02 | SEC-06 | 0.5 | Done |
| P2-06 | Web skeleton: Vite + React + TS strict, Tailwind with UI-UX §11 tokens, React Router, TanStack Query, `openapi-fetch` client, Vitest | P2-01 | UI-UX §11 | 1 | Done |
| P2-07 | CI: `ci-backend.yml` (ruff, mypy, pytest with Postgres + Redis services, gitleaks, pip-audit), `ci-web.yml` (lint, typecheck, Vitest, build, bundle size, pnpm audit), path filters | P2-03, P2-06 | ARCH §14 | 1 | Done |

### Phase 3 — Core domain (weeks 2–3)

P3-01 depends only on P2-03 and is scheduled in week 2, because the calculator is part of the M2 gate.

| ID | Task | Depends on | SRS | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P3-01 | **Calculator** `app/attendance/rules.py`: pass, display, status, can skip, must attend, skips left this semester, simulate, today marks. Integers only. Tests: worked examples, boundaries, brute-force property test | P2-03 | BR-01…BR-12 | 1.5 | Done |
| P3-02 | SQLAlchemy models for all 13 tables + first Alembic migration (with downgrade). Done when CI runs `alembic upgrade head` on an empty database (this task adds that CI step) | P2-02, P2-07 | ARCH §6 | 1 | Done |
| P3-03 | Redis sessions, register/login/logout, Argon2id, breached-password list, lockout, rate limiter, Origin check, web activity days | P3-02 | AUTH-01…09, AUTH-11, AUTHZ-01/02, OPS-04 (web) | 2 | Done |
| P3-04 | Password reset + email sending job | P3-03, P1-03 | AUTH-10 | 1 | Done |
| P3-05 | Audit events with hashed IPs | P3-03 | ACC-04 | 0.5 | Done |

### Phase 4 — ERP integration and sync (weeks 3–4)

| ID | Task | Depends on | SRS | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P4-01 | Mock ERP (`tools/mock-erp`): serves fixtures; admin endpoint to switch to slow, 5xx, 429, 401, changed shape, instant token expiry | P1-07, P2-04, P1-05 | ARCH §17 | 1 | Done |
| P4-02 | ERP Pydantic models + parsers + contract tests over every fixture | P1-07, P1-05 | SRS 6.3 step 1 | 1 | Done: `app/erp/{models,parsers,errors}.py`; contract tests over all 8 fixture scenarios in `tests/contract/` |
| P4-03 | `ErpClient` with timeouts, honest User-Agent, error mapping; Redis circuit breaker | P4-01, P4-02, P1-05 | SYNC-08, ARCH §9 | 1.5 | Done: `app/erp/{client,circuit}.py`. P4-01 dependency relaxed (owner, 6 Oct 2026): the client is tested with `httpx.MockTransport` serving the P1-07 fixtures; runs against the live mock ERP arrive with P4-01/P4-09 |
| P4-04 | `make keys` (sealed-box pair; already added with `make env-dev`), API-side sealing, `CredentialProvider` for both modes, token cache, data-call 401 handling | P4-03, P1-01, P1-05 | ERP-02, ERP-07, ERP-08, ERP-11, SYNC-11, SEC-05 | 1 | Done |
| P4-05 | `worker-erp`: `link_erp` and `sync_user` jobs, per-user lock, retry policy, `sync_jobs` status updates, `max_jobs=5` | P4-04, P3-02, P1-05 | ERP-03/04/05, SYNC-06, SYNC-07, REL-04 | 1.5 | Done |
| P4-06 | Sync integrity pipeline: validation (SRS 6.3) with anomaly tracking, one-transaction write, calendar month fetch window (ARCH §8.2 step 4: previous, current, next across the 7-day boundary, holiday-only months to `ends_on`), calendar and holiday replacement, calendar matching, snapshot, alert-state diff; add the import-linter contract that only `services/sync.py` (and `jobs/`) may import `erp/` (ARCH §4) | P4-05, P3-01, P1-05 | SYNC-04, SYNC-05, REL-03 | 2 | Done: `services/sync.py`; months fetched one at a time; calendar refreshed over the 14-day pattern window, older days gap-filled (A-48); alert diff only, sent from P6-05 |
| P4-07 | Routes: `GET/POST/DELETE /erp/link`, `POST /erp/refresh`, `POST /sync`, `GET /sync/{job_id}`; dedup, cooldown, link rate limit, consent, [token_only] 409 with no token | P4-05, P3-03, P1-05 | ERP-01, ERP-06, ERP-08, ERP-09, ERP-10, SYNC-01…03, ACC-03 | 1 | Done: `api/erp.py`, `api/sync.py`, `services/erp_link.py`, `services/sync_jobs.py`; A-49 |
| P4-08 | Scheduler: scheduled syncs [stored], `expire_stuck_jobs`, `retention_cleanup`; [token_only] `web_open`/bot-triggered sync rule | P4-06, P1-05 | SYNC-09, SYNC-10, OPS-03 | 1 | Done: `scheduler.py` (enqueues only), `services/schedule.py`, `services/retention.py`, `jobs/maintenance.py` (worker-bot), `sync_jobs.request_auto_sync`; trigger `bot_open` (migration 0002); A-50 |
| P4-09 | Integration test suite for every ERP failure mode (401, 403, 429, 5xx, timeout, bad shape, bad data, token expiry, circuit open, crash mid-sync) | P4-06, P4-07, P1-05 | M3 gate | 1.5 | Done: `tests/integration/test_erp_failure_modes.py`, end to end through api, Arq and a real worker against the mock ERP over HTTP; both credential modes; SIGKILL crash and 5-job limit included |

### Phase 5 — Read API (week 5)

| ID | Task | Depends on | SRS | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P5-01 | `GET /attendance`, `/attendance/history`, `/attendance/semester`. Owns the remaining-classes projection (`app/attendance/projection.py`, D-10). Unit tests: **holiday skip** (ERP holidays and term holidays add no classes), **timetable change** (the latest week wins per weekday), **short history** (under 7 days → `NOT_ENOUGH_TIMETABLE_DATA`), **term not set** (`TERM_NOT_SET`), **month boundary** (published days in the next month are used, and the estimate starts the day after the last published day). [token_only] Calls `sync_jobs.request_auto_sync(trigger="web_open")` (SYNC-10, A-50) | P4-06, P5-07 | ATT-01, ATT-02, ATT-05, BR-08, BR-09, BR-15, OPS-07 | 2 | Done: `attendance/projection.py` (`future_classes` reused by P5-02/P5-03), `services/attendance.py`, `api/attendance.py`; A-52 |
| P5-02 | `POST /attendance/simulate` (subject+count and date range), with `summary` and `unaffected` | P5-01 | ATT-03, BR-10, BR-12 | 1 | Done: `POST /attendance/simulate` (`services/attendance.simulate_subject`, `simulate_range`); A-53 |
| P5-03 | `GET /calendar`, `/calendar/today` with cumulative safe marks | P5-01 | ATT-04, BR-11 | 0.5 | Done: `api/calendar.py`, `services/calendar.py`; A-54 |
| P5-04 | `GET /me`, `PATCH /me/settings`, `GET /me/export`, `DELETE /me` | P3-03 | ATT-06, ACC-01, ACC-02 | 1 | Done: `api/me.py`, `services/account.py`; A-55 |
| P5-05 | `GET /admin/health` | P4-05 | OPS-01, AUTHZ-03 | 0.5 | Done: `GET /admin/health` (`services/admin_health.py`), `core/circuit_state.py`; A-56 |
| P5-07 | Academic terms: `/admin/terms` routes and term holidays; current-term lookup used by P5-01…03 | P3-03, P3-05 | OPS-05, OPS-06, OPS-07, AUTHZ-03, ACC-04 | 1 | Done: `api/admin.py`, `services/terms.py` (`current_term`, `holiday_days` for P5-01…03), `require_admin`; A-51 |
| P5-06 | `make openapi` + `make types`; CI fails if `schema.d.ts` is stale | P5-01…05, P5-07 | ARCH §12 | 0.5 | Done: `scripts/openapi.py`, committed `apps/web/src/api/openapi.json`, staleness checks in ci-backend and ci-web; A-57 |

### Phase 6 — Telegram bot (weeks 5–6)

| ID | Task | Depends on | SRS | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P6-01 | `TelegramClient`, `Update` models, webhook route (secret, private chats, dedup), `worker-bot`, `setWebhook` command | P2-04 | BOT-03, BOT-04 | 1 | Done: `bot/client.py`, `bot/models.py`, `api/telegram.py`, `jobs/bot.py` (`handle_update`), `scripts/telegram_webhook.py`; A-58 |
| P6-02 | Linking: `POST/DELETE /telegram/link`, `/start <code>`, unlinked-chat replies, bot activity days | P6-01, P3-03 | BOT-01, BOT-02, BOT-12, OPS-04 (bot) | 0.5 | Done: `services/telegram_link.py`, `services/bot.py`, `bot/templates.py`, `TELEGRAM_BOT_USERNAME`; A-59 |
| P6-03 | Commands, templates (UI-UX §6), persistent menu, inline keyboards, callbacks: `/status`, `/today`, `/bunk`, `/plan`, `/semester`, `/sync`, `/settings`, `/help`. [token_only] Calls `sync_jobs.request_auto_sync(trigger="bot_open")` (SYNC-10, A-50) | P6-02, P5-01…03 | BOT-05…10, BOT-17, BOT-19 | 2.5 | Done: `services/bot.py` (dispatch), `bot_replies.py` (`/status`, `/today`, `/semester`), `bot_plan.py` (`/bunk`, `/plan`), `bot_sync.py` (`/sync`, follow-up, auto-sync, `/settings`), `sync_notify.py`; A-60, A-61, A-62 |
| P6-04 | Free-text parser with table-driven tests | P6-03 | BOT-11 | 1 | Done: `bot/parser.py` (38 table tests), `bot_plan.free_bunk`; A-63 |
| P6-05 | Alerts, morning briefing, quiet hours, blocked-bot handling | P6-03, P4-06 | BOT-15, BOT-16, BOT-18, BOT-20 | 1 | Done: `services/bot_push.py`, `bot/quiet.py`, `jobs/erp.queue_alerts`, 07:30 `send_briefings` cron, blocked-chat handling; A-64 |
| P6-06 | Bot rate limit, password-message warning | P6-03 | BOT-13, BOT-14 | 0.5 | Done: `bot/guards.py`, `ratelimit.BOT`, checks in `services/bot.handle`; A-65 |

### Phase 7 — Web app (weeks 6–8)

| ID | Task | Depends on | UI-UX | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P7-01 | Component library (UI-UX §7) with tokens, dark mode, focus styles | P2-06 | §7, §11 | 2 | Done: 18 components in `apps/web/src/components`, `lib/theme.ts`, `lib/format.ts`, dev gallery at `/dev/components`; A-66 |
| P7-02 | Auth screens: register, login, forgot, reset | P7-01, P3-03, P3-04 | §4.2, §9 | 1 | Done: `routes/auth/*`, `features/auth/*`, `RequireAuth` / `RedirectIfSignedIn`, `ErrorSummary`, `api/errors.ts`; A-67 |
| P7-03 | Onboarding wizard (consent, link job progress, Telegram QR/deep link) | P7-02, P4-07, P6-02 | §4.3 | 1.5 | Done: `routes/onboarding/Onboarding.tsx`, `features/onboarding/*` (job polling, failure words); A-68 |
| P7-04 | Dashboard + subject detail (freshness bar, today strip, cards, simulate, history sparkline) | P7-01, P5-01…03 | §4.4, §4.5 | 2.5 | Done: `routes/student/{Dashboard,SubjectDetail}.tsx`, `features/sync/{useSync,useJob,PasswordDialog}`, `features/attendance/queries.ts`, navigation, `RequireLinked`; A-69 |
| P7-05 | Plan screen | P7-04, P5-02 | §4.6 | 1 | Done: `routes/student/Plan.tsx`, `features/plan/presets.ts`; A-70 |
| P7-06 | Settings + privacy page | P7-01, P5-04 | §4.7, §4.8 | 1.5 | Done: `routes/student/Settings.tsx`, `routes/Privacy.tsx` (draft for P8-06), `features/telegram/TelegramConnect.tsx`; A-71 |
| P7-07 | Admin page: health and academic terms form | P7-01, P5-05, P5-07 | §4.9 | 1 | Done: `routes/admin/Admin.tsx` (health, terms, term holidays); A-72 |
| P7-08 | All loading/empty/error/stale states (UI-UX §8), offline banner, axe pass | P7-03…07 | §8, §10 | 1.5 | Done: `LoadError` + Retry, offline banner, re-link banner, sparkline scale, Playwright + axe on 13 screens × 2 widths × 2 themes (`apps/web/e2e`, CI job `a11y`); manual screen-reader pass still to do; A-74 |

### Phase 8 — Hardening (weeks 8–9)

Do P9-01 (provisioning staging and production) at the start of this phase; P8-05 and P8-07 need staging.

| ID | Task | Depends on | SRS | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P8-01 | Nginx config: TLS, HSTS, CSP, headers, `limit_req`, body size, SPA routing; production compose | P2-04 | SEC-03, AUTH-07 | 1 | Done: `infra/nginx/` (image, config, templates, `test.sh`), `infra/docker-compose.prod.yml`, CI `ci-infra`, scripts in the backend image; deploy waits for hosting (D-05); A-80 |
| P8-02 | Log-redaction test (full link + sync + bot flow, scan all output) | P4-09, P6-03 | SEC-04 | 0.5 | Done: `tests/integration/test_log_redaction.py` (full link, sync and bot flow; verified with a planted leak); A-75 |
| P8-03 | Sentry in api, workers, web with scrubbing; admin alerts via bot; uptime monitor | P6-01 | ARCH §15 | 1 | Done: Sentry with scrubbing in api, workers and web (A-78); bot `reply_ms`; admin alerts via bot (`services/admin_alerts.py`, A-79); uptime monitor steps in `docs/RUNBOOK.md` (needs the owner's account) |
| P8-04 | Playwright E2E: register → onboarding → dashboard → plan → settings → delete account | P7-08 | — | 1.5 | Done: `apps/web/e2e/stack/journey.spec.ts`, `make e2e`, CI `ci-e2e`; fixed the missing % and the nav-after-login bug it found; A-77 |
| P8-05 | k6 load tests and ERP failure drills on staging with mock ERP | P8-01, P9-01 | PERF-01…04 | 1.5 | In progress: scripts in `tools/load/`, local 2-CPU rehearsal passes PERF-01/03/04 (`docs/LOAD-TEST.md`); final run on staging after P9-01; A-76 |
| P8-06 | Privacy notice final text, breach-response plan, legal advice | P7-06 | PRIV-02, PRIV-03 | 1 | Todo |
| P8-07 | Backup restore drill into a scratch DB; rollback rehearsal on staging | P9-01 | REL-02 | 0.5 | Todo |

### Phase 9 — Deploy and launch (weeks 9–10)

| ID | Task | Depends on | Done when | Est | Status |
| --- | --- | --- | --- | --- | --- |
| P9-01 | Provision VPS + managed Postgres, DNS, certbot, secrets, staging and production compose projects, `deploy.yml` | P1-03, P2-07 | Staging auto-deploys from `main`; production deploys from tags | 1.5 | Todo |
| P9-02 | Production smoke test with your own ERP account (the only real-ERP use before launch) | P9-01, all of P4–P7 | Link, sync, bot answers correct | 0.5 | Todo |
| P9-03 | Soft launch: 20–50 students for one week; watch alerts and sync success | P9-02, P8-* | One week with no data-integrity bug; sync success ≥ 98% | 5 | Todo |
| P9-04 | Launch review against PRD §12 and the checklist below; make `HELP_me_BUNK` public if wanted (never the old `HELP-me-BUNK` repo) | P9-03, D-02 | Checklist complete | 0.5 | Todo |

## 4. Repository

New private repo HELP_me_BUNK with fresh history; old repo is not used.

## 5. Dependencies and critical path

```mermaid
flowchart LR
  P0[P0 Contain] --> P1[P1 Decide + ERP contract]
  P0 --> P2[P2 Foundation]
  P2 --> P3[P3 Calculator, DB, auth]
  P1 --> P4[P4 ERP + sync]
  P3 --> P4
  P4 --> P5[P5 Read API]
  P5 --> P6[P6 Telegram bot]
  P5 --> P7[P7 Web app]
  P6 --> P8[P8 Hardening]
  P7 --> P8
  P8 --> P9[P9 Deploy + launch]
```

Critical path: P0 → P1-05/P1-07 (ERP contract and fixtures) → P4 → P5 → P6/P7 → P8 → P9. The calculator (P3-01) and foundation (P2) can be built while waiting on ERP discovery.

## 6. Definition of Done

**Every task**

- [ ] Meets every SRS requirement it lists, each covered by an automated test (or a recorded manual check where the SRS says so).
- [ ] CI green: lint, types, tests, migration check, gitleaks, audits, build.
- [ ] No secrets, real student data or real ERP responses in the diff.
- [ ] New behaviour reflected in the docs; architecture changes recorded in DECISIONS.md.
- [ ] Migrations reviewed by hand and reversible (or the PR explains why not).
- [ ] Logs added for new failure paths, with no sensitive fields.
- [ ] You have read the whole diff before merging (Claude Code writes, you review).
- [ ] Status ticked in this plan.

**User-facing tasks also**

- [ ] All states from UI-UX section 8 handled.
- [ ] Works at 360 px wide and on desktop; keyboard usable; axe clean.
- [ ] Deployed to staging and checked by hand.

## 7. Launch checklist

**Security and legal**

- [ ] Phase 0 complete (P0-02 to P0-05 skipped, A-30); gitleaks clean on the full history
- [ ] D-01, D-02, D-03 resolved and recorded
- [ ] Privacy notice live; consent recorded on link; export and delete work
- [ ] Breach-response plan written; legal advice obtained
- [ ] Rate limits verified (login, register, reset, ERP link, sync, bot)
- [ ] Log-redaction test passes; Sentry scrubbing verified

**Data and correctness**

- [ ] Calculator property test passes; worked examples match SRS §5
- [ ] A bad ERP response leaves stored data unchanged (integration test)
- [ ] Class counting and rounding confirmed with the college (P1-08)
- [ ] Backup restored once; retention job running

**ERP safety**

- [ ] ≤ 5 concurrent ERP jobs under a 1,000-job burst (PERF-04)
- [ ] Circuit breaker, per-user lock, cooldown and 401 handling tested
- [ ] No load test ever ran against the real ERP

**Operations**

- [ ] Uptime monitor and admin alerts fire in a test
- [ ] Rollback to the previous tag rehearsed
- [ ] PERF-01…03 met on staging

## 8. After the MVP (not scheduled)

LLM understanding for free text (D-04), SSE instead of polling, a manual-entry mode for when the ERP is unavailable, per-subject targets, installable PWA, WhatsApp, other colleges.

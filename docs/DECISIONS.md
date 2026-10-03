# Decisions

Every architecture or product decision lives here. Add a new row instead of editing history; mark the old one `Superseded by …`.

## Open decisions

| ID | Question | Options | Recommendation | Blocks | Status |
| --- | --- | --- | --- | --- | --- |
| D-01 | Store ERP passwords? (also decides whether the bot can fetch fresh data on demand) | `token_only`: never store; student re-enters the ERP password when the token expires; no scheduled syncs. `stored`: sealed-box ciphertext, worker-only key, scheduled syncs. | `token_only` for launch; revisit after the soft launch if students find re-entering painful | P4-04, P4-08 | **Open** |
| D-02 | College approval | Approach college IT / ERP vendor; or launch without | Approach in week 1 with the renamed product and privacy design | Public launch (P9-04) | **Open** |
| D-03 | Product name | Keep HELP-me-BUNK; or a planner-style name | Rename before contacting the college | P1-04 | **Open** |
| D-04 | LLM for free-text messages | None (parser only); add later via tool calls into the calculator | None in MVP | Post-MVP | Deferred |
| D-05 | Hosting | VPS provider (India region) + managed Postgres (Neon, Supabase or the VPS provider's) | One VPS, 2 vCPU / 4 GB, plus managed Postgres with daily backups | P9-01 | **Open** |
| D-06 | Email provider for password reset | Any SMTP provider with a free tier | Pick one with a verified sending domain | P3-04 | **Open** |

## Accepted decisions

| ID | Date | Decision | Why |
| --- | --- | --- | --- |
| A-01 | 1 Oct 2026 | Rebuild from scratch in the same repo; do not refactor v1 | v1 scored 2.5/10; leaks, data loss and single-process design run through every file |
| A-02 | 1 Oct 2026 | PostgreSQL 16 replaces MongoDB | Relational data; transactions fix delete-then-insert data loss; constraints enforce integrity |
| A-03 | 1 Oct 2026 | SQLAlchemy 2.0 (async) + Alembic; Prisma rejected | Prisma's Python client was archived in April 2025 |
| A-04 | 1 Oct 2026 | FastAPI modular monolith + Arq workers + one scheduler | Stateless API; ERP load isolated and bounded; no microservices needed at 1,000 users |
| A-05 | 1 Oct 2026 | One monorepo (`apps/backend`, `apps/web`, `tools`, `infra`, `docs`) with uv, pnpm, make; no Nx/Turborepo | One developer, one product; API and UI change together |
| A-06 | 1 Oct 2026 | Same-origin HTTP-only cookie sessions in Redis; no JWT | Simpler, revocable, no cross-site cookie issues |
| A-07 | 1 Oct 2026 | ERP access via HTTPX only; Selenium and Playwright scraping removed; no generic "scrape any website" engine | One JSON API source; browsers are heavy, slow and hide real errors; a generic scraper adds SSRF risk |
| A-08 | 1 Oct 2026 | At most 5 concurrent ERP jobs; token reuse; circuit breaker; per-user lock; manual sync cooldown 10 min | The ERP is the bottleneck and the main risk of an IP block |
| A-09 | 1 Oct 2026 | Nginx + one VPS via docker compose; Sentry + JSON logs | Enough for 1,000 users; stays stateless so it can scale out later |
| A-10 | 1 Oct 2026 | Job status polling in v1; SSE later | Polling shared status in Redis is enough |
| A-11 | 2 Oct 2026 | Telegram bot is the main daily interface; web for setup, settings and full view | Students live in chat; matches how they ask the question |
| A-12 | 2 Oct 2026 | Attendance rules: each subject ≥ target (default 75%); each ERP calendar block = 1 class; pass if % rounds to target at one decimal (74.95 passes, 74.94 fails) | Stated by the owner; to be confirmed with the college office (P1-08) |
| A-13 | 2 Oct 2026 | Semester dates, holidays and class schedule come from the ERP calendar; no OCR or manual timetable | The ERP already publishes them per day |
| A-14 | 2 Oct 2026 | Calculator uses integer arithmetic only (`2000·P ≥ (20t − 1)·T`) | Exact at the rounding boundary; no floating-point surprises |
| A-15 | 2 Oct 2026 | ERP passwords are encrypted at the API with a libsodium sealed box; only `worker-erp` has the private key | The API never sees the decrypt key; queued jobs carry only ciphertext |
| A-16 | 2 Oct 2026 | Thin in-house Telegram client (HTTPX + Pydantic models), webhook through FastAPI, processing in `worker-bot` | Few Bot API methods are needed; avoids a framework fighting the FastAPI/Arq setup |
| A-17 | 2 Oct 2026 | Login rate limiting: 5 failures per account per 15 min → 15 min lock; Nginx 5 login requests/min/IP | Owner requirement; stops password guessing |
| A-18 | 2 Oct 2026 | Old v1 Fernet key, Atlas credentials and Telegram token are treated as compromised and never reused | They were in public git history |

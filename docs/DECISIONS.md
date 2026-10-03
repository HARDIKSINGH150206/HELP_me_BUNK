# Decisions

Every architecture or product decision lives here. Add a new row instead of editing history; mark the old one `Superseded by …`.

## Open decisions

| ID | Question | Options | Recommendation | Blocks | Status |
| --- | --- | --- | --- | --- | --- |
| D-01 | Store ERP passwords? (also decides whether the bot can fetch fresh data on demand). Decide after measuring the ERP token lifetime (P1-06). In `token_only`, alerts and briefings only reflect syncs the user triggers. | `token_only`: never store; student re-enters the ERP password when the token expires; no scheduled syncs. `stored`: sealed-box ciphertext, worker-only key, scheduled syncs. | `token_only` for launch; revisit after the soft launch if students find re-entering painful | P4-04, P4-08 | **Open** |
| D-02 | College approval | Approach college IT / ERP vendor; or launch without | Approach in week 1 with the renamed product and privacy design | Public launch (P9-04) | **Open** |
| D-03 | Product name | Keep HELP-me-BUNK; or a planner-style name | Rename before contacting the college | P1-04 | **Open** |
| D-04 | LLM for free-text messages | None (parser only); add later via tool calls into the calculator | None in MVP | Post-MVP | Deferred |
| D-05 | Hosting | VPS provider (India region) + managed Postgres (Neon, Supabase or the VPS provider's) | One VPS, 2 vCPU / 4 GB, plus managed Postgres with daily backups | P9-01 | **Open** |
| D-06 | Email provider for password reset | Any SMTP provider with a free tier | Pick one with a verified sending domain | P3-04 | **Open** |
| D-07 | The updated ERP login may need CAPTCHA, OTP or device verification. If so, server-side login is not possible without bypassing it, which we will not do. | Official college access (API or approved integration, via D-02); or a user-present login flow where the student completes the ERP's own checks | Find out in P1-05; never bypass CAPTCHA, OTP or device checks. The answer may also decide D-01 | P4-04 | **Closed** (A-34) |
| D-08 | Is a subject with `is_university_course = 0` (ERP attendance summary) exempt from the 75% rule? | Exempt (not judged against the target); or same rule as every other subject | Ask the college office (P1-08). Until answered, treat all subjects the same | — (default applies) | **Open** |
| D-09 | Where do semester start and end dates come from? No ERP response contains them (ERP-CONTRACT §3.8). | Admin setting: one `academic_terms` row per semester (`semester_no`, `starts_on`, `ends_on`), set on `/admin`; or keep searching the ERP | **Accept the admin setting.** Projections (ATT-02, BR-08/09) show "Semester dates not set yet" until the row exists. ARCHITECTURE §6 already uses `academic_terms` | Admin route and screen for editing terms (to add once accepted) | **Closed** (A-35) |
| D-10 | How to count remaining classes `R` when the ERP publishes classes only a week ahead? | Estimate from the weekly pattern; or count only published classes (R would be near zero most of the term) | Weekly-pattern estimate | — | **Accepted** (A-36) |

## Accepted decisions

| ID | Date | Decision | Why |
| --- | --- | --- | --- |
| A-01 | 1 Oct 2026 | Rebuild from scratch in the same repo; do not refactor v1. *Superseded by A-31.* | v1 scored 2.5/10; leaks, data loss and single-process design run through every file |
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
| A-17 | 2 Oct 2026 | Login rate limiting: 5 failures per account per 15 min → 15 min lock; Nginx 5 login requests/min/IP. *Per-IP figure superseded by A-19.* | Owner requirement; stops password guessing |
| A-18 | 2 Oct 2026 | Old v1 Fernet key, Atlas credentials and Telegram token are treated as compromised and never reused | They were in public git history |
| A-19 | 3 Oct 2026 | Per-IP limits: login 30/min (Nginx burst 10), register 20/hour, reset request 10/hour. The per-account lockout from A-17 is unchanged and is the main login control. Supersedes A-17's per-IP figure | Many students share the campus Wi-Fi IP; 5/min per IP would lock out a classroom |
| A-20 | 3 Oct 2026 | ERP 401 on login → `ERP_AUTH_INVALID`, link `invalid`. 401 on a data call → drop token; [stored] re-login once; [token_only] `ERP_SESSION_EXPIRED`, link stays active. [token_only] `POST /sync` with no cached token → 409 at once, no job | An expired token is not a wrong password; don't queue jobs that can only fail |
| A-21 | 3 Oct 2026 | Link jobs retry ERP outages once after 30 s, then fail with nothing stored; onboarding stays on the link step | In `token_only` there is no password to keep for a later retry, so "saved, we'll retry" was not possible |
| A-22 | 3 Oct 2026 | Holidays get their own table; `calendar_entries` holds classes only; a sync deletes and re-inserts both for days ≥ today inside the sync transaction | Holidays had NULL `starts_at`, which broke the unique constraint and upserts |
| A-23 | 3 Oct 2026 | The "accept after 3 identical anomalies" rule is tracked in `erp_links.anomaly_hash` and `anomaly_count` | The rule needs state across syncs, and raw ERP responses are never stored |
| A-24 | 3 Oct 2026 | `user_activity_days` table (kept 365 days) records daily web/bot use; PRD metrics use it | `last_active_at` is overwritten and `audit_events` doesn't record use, so WAU and retention couldn't be measured |
| A-25 | 3 Oct 2026 | ARCHITECTURE §3 "Approved libraries" is the dependency allowlist for CLAUDE.md rule 8; breached-password list is SecLists top-100000 (MIT), vendored | Rule 8 needs a concrete list; the docs already required libraries the stack table didn't name |
| A-26 | 3 Oct 2026 | Quiet hours 22:00–07:00 IST: alerts and briefings wait until 07:00; direct replies and requested sync results go at once | Was only in UI-UX; now a testable rule (SRS BOT-20) |
| A-27 | 3 Oct 2026 | All copy uses the user's target (`{target}%`); only the Settings helper text ("Your college rule is 75%.") and the public landing page say 75%. Calculator property test covers t = 50…95 in steps of 5 | The target is configurable (ATT-06) |
| A-28 | 3 Oct 2026 | On account deletion, username and email become `deleted-<id>` at once | Lets the student register again during the 7-day hard-delete window |
| A-29 | 3 Oct 2026 | `POST /attendance/simulate` returns `summary {stay_ok, total_affected}` and the `unaffected` subjects | Clients display numbers; they never compute them |
| A-30 | 3 Oct 2026 | Skip P0-02 to P0-05 (Atlas rotation, Telegram token revocation, Fernet key note, student notification) | Owner decision |
| A-31 | 3 Oct 2026 | Fresh start: new private repo HELP_me_BUNK; the old repo and v1 code are not used at all. The ERP contract is captured from scratch with `tools/erp-probe` (P1-05); old ERP notes are unverified (pre-update). Supersedes A-01 | The college ERP has been updated and is more secure |
| A-32 | 3 Oct 2026 | `redis` (redis-py) approved as the backend's Redis client and added to the approved libraries | It is arq's own dependency; `/ready` (OPS-02), sessions and rate limits need a Redis client |
| A-33 | 3 Oct 2026 | Store the ERP `student_id` and semester in `erp_links` (`erp_student_id`, `semester_no`). Fetch student details by auid again only when a data call returns 404 or a new semester begins | Saves one ERP call per sync, and the student-details response is full of personal data we want to touch as rarely as possible |
| A-34 | 3 Oct 2026 | D-07 closed: the updated ERP uses a plain password login (no CAPTCHA, OTP or device check), so server-side login needs no bypass | Confirmed by probe run 1 (ERP-CONTRACT §3.1) |
| A-35 | 3 Oct 2026 | D-09 accepted. Semester dates come from the college's official academic calendar, entered by the admin on `/admin` once per semester: `academic_terms` (`semester_no`, `starts_on`, `ends_on` = last working day, `notes`; unique on `semester_no` + `starts_on`), plus optional admin-entered `term_holidays` (date, name) for holidays or exam days the ERP calendar doesn't show. Until a student's semester has a current term, projections show "Semester dates not set yet" | No ERP response contains semester dates (ERP-CONTRACT §3.8); the official calendar is the authoritative source |
| A-36 | 3 Oct 2026 | D-10 accepted: remaining classes `R` are an estimate from the weekly pattern (SRS BR-08). **Pattern:** for each weekday, the (`start_time`, `course_code`) of the active classes on its most recent non-holiday date with classes, from the last 14 days plus published future days; the latest week wins. **Projection:** published classes are used as they are; for each date after the last published class day up to the term's `ends_on`, add the pattern's classes for that weekday, except on ERP holidays and term holidays. **Handling:** recomputed from the latest sync, never stored as truth; the API flags it `estimated` and the web and bot say "about". Under 7 days of class history → "not enough timetable data yet" | The ERP publishes classes only for the current week (sometimes the next) but holidays further ahead (ERP-CONTRACT §3.6) |

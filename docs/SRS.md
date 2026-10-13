# Software Requirements Specification

**Product:** HELP-me-BUNK (working name)
**Status:** Draft v1, 2 Oct 2026
**Related:** [PRD](PRD.md) · [Architecture](ARCHITECTURE.md) · [UI/UX](UI-UX.md) · [Decisions](DECISIONS.md)

Every requirement has an ID and a **Verify** line. A requirement is done only when its Verify line passes as an automated test, unless it says "manual".

Words: **must** = required for MVP; **should** = MVP if time allows; **[stored]** = only when `ERP_CREDENTIAL_MODE=stored`; **[token_only]** = only when `ERP_CREDENTIAL_MODE=token_only` (see D-01).

---

## 1. Scope

The system has four runtime parts: a web app (React SPA), an HTTP API (FastAPI), background workers (Arq), and a Telegram bot (handled by the API and workers). It reads attendance and calendar data from the Acharya ERP. Design is in [ARCHITECTURE.md](ARCHITECTURE.md).

## 2. Roles and permissions

| Role | Who | How identified |
| --- | --- | --- |
| Anonymous | Not logged in | No valid session |
| Student | A registered user | Valid session cookie |
| Admin | A student with `is_admin = true` | Valid session + flag |
| Linked chat | A Telegram private chat linked to a student | `telegram_links.chat_id` |
| Unlinked chat | Any other Telegram chat | — |
| System | Workers and scheduler | Internal; no HTTP access |

| Action | Anonymous | Student | Admin | Linked chat | Unlinked chat |
| --- | --- | --- | --- | --- | --- |
| Register, login, request reset | Yes | — | — | — | — |
| Read/change own data, settings, export, delete | — | Own only | Own only | Read own via commands | — |
| Link/unlink ERP, Telegram | — | Own only | Own only | Unlink Telegram only | — |
| Trigger sync | — | Own only | Own only | Own only | — |
| `/start <code>`, `/help` | — | — | — | Yes | Yes |
| Any other bot command | — | — | — | Yes | No (gets "link first") |
| `GET /admin/health` | — | — | Yes | — | — |
| Read another user's data or any ERP credential | — | No | **No** | No | No |

- **AUTHZ-01** (must) Every endpoint except register, login, reset, health, ready and the Telegram webhook requires a valid session.
  Verify: each protected route returns 401 `AUTH_REQUIRED` without a cookie.
- **AUTHZ-02** (must) Every query is scoped to the session's `user_id`. No endpoint takes another user's ID.
  Verify: a test with two users shows user A cannot read or change user B's data through any route.
- **AUTHZ-03** (must) `/admin/*` requires `is_admin`. Admin responses contain only aggregates and college-wide settings (academic terms): no usernames, attendance or credentials.
  Verify: non-admin gets 403; the admin response schema has no per-user fields.

## 3. Functional requirements

### 3.1 Authentication (AUTH)

- **AUTH-01** (must) Register with `username`, `email`, `password`, `password_confirm`. Usernames are stored lowercase.
  Verify: valid input returns 201 and a session cookie; duplicate username returns 409 `USERNAME_TAKEN`; duplicate email returns 409 `EMAIL_TAKEN`.
- **AUTH-02** (must) Passwords are hashed with Argon2id. Plain passwords are never stored or logged.
  Verify: the DB row holds an `$argon2id$` hash; the log-redaction test finds no password.
- **AUTH-03** (must) Password rules: 8–128 characters, not equal to the username, not in the bundled breached-password list (SecLists `10-million-password-list-top-100000.txt`, MIT, vendored with its licence).
  Verify: "password1" and a 7-character password are rejected with `VALIDATION_ERROR` and a field message.
- **AUTH-04** (must) Login with username + password creates a server-side session in Redis and sets a cookie.
  Verify: correct credentials return 200 and `Set-Cookie: hmb_session=...; HttpOnly; Secure; SameSite=Lax; Path=/`.
- **AUTH-05** (must) Login errors never reveal whether the username exists.
  Verify: an unknown username and a wrong password return the same 401 `INVALID_CREDENTIALS` body.
- **AUTH-06** (must) Login lockout (A-39): 5 failed logins for one username from one IP within 15 minutes locks login for that username from that IP for 15 minutes. Across all IPs, a username is capped at 50 failed logins in any hour; while the cap is reached, login for that username is refused from every IP until the oldest failures are an hour old.
  Verify: the 6th attempt, even with the correct password, returns 429 `RATE_LIMITED` with `Retry-After`; it succeeds after the lock expires (time mocked).
- **AUTH-07** (must) Per-IP limits, sized for many students sharing one campus IP (the lockout in AUTH-06 is the main login control): login 30 requests/minute (Nginx `limit_req` with burst 10, and the app); register 20/hour; reset request 10/hour.
  Verify: integration test exceeds each limit and gets 429.
- **AUTH-08** (must) Sessions expire after 7 days idle or 30 days absolute. The session ID is rotated on login.
  Verify: an expired session returns 401; the session ID before and after login differs.
- **AUTH-09** (must) Logout (`POST`) deletes the session server-side.
  Verify: the old cookie returns 401 after logout.
- **AUTH-10** (must) Password reset: request by email always returns 202. If the email exists, a single-use token (valid 30 minutes) is emailed; a new request makes the previous link stop working. At most 3 reset emails per account per hour; further requests still return 202 but send nothing (A-40). Confirming sets a new password (AUTH-03 rules) and deletes all of that user's sessions; a rejected password leaves the link usable.
  Verify: an unknown email returns 202 and sends nothing; a used or expired token returns 400 `RESET_TOKEN_INVALID`; old sessions return 401 after reset; a 4th request within an hour sends nothing.
- **AUTH-11** (must) State-changing requests must carry an `Origin` header matching `APP_ORIGIN`.
  Verify: a POST with a foreign Origin returns 403 `FORBIDDEN`.

### 3.2 ERP link (ERP)

- **ERP-01** (must) A student links the ERP by submitting `erp_username`, `erp_password` and `consent: true`.
  Verify: without `consent: true` the API returns 422 `CONSENT_REQUIRED`.
- **ERP-02** (must) The API never sends the ERP password to the ERP itself. It encrypts the password with the worker's public key (sealed box), enqueues a `link_erp` job with only the ciphertext, and returns `202 {job_id}`.
  Verify: the queued job payload contains no plaintext password (test inspects Redis).
- **ERP-03** (must) The worker logs in to the ERP. On success it stores `erp_username`, the ERP's user ID (as a string), the ERP `student_id` and semester (A-33) and `status = active`, caches the ERP token, and runs a first sync in the same job.
  Verify: integration test with the mock ERP; `GET /erp/link` shows `active` and `GET /attendance` returns subjects.
- **ERP-04** (must) Wrong ERP credentials end the job with `ERP_AUTH_INVALID`. Nothing is stored.
  Verify: mock ERP 401; no `erp_links` row exists.
- **ERP-05** (must) One ERP account can be linked to only one app account.
  Verify: linking the same ERP user ID from a second account fails with `ERP_ACCOUNT_IN_USE`.
- **ERP-06** (must) Link attempts are limited to 5 per account per hour.
  Verify: the 6th returns 429.
- **ERP-07** (must) [token_only] The password ciphertext is used once and discarded. [stored] The ciphertext is saved in `erp_links.secret_ciphertext`; only the worker can decrypt it.
  Verify: [token_only] the column is null after linking; [stored] the API container has no private key (config test).
- **ERP-08** (must) [token_only] When there is no cached ERP token, `POST /sync` returns 409 `ERP_SESSION_EXPIRED` at once and creates no job. If the token stops working during a sync (ERP-11), the job ends with `ERP_SESSION_EXPIRED`. The student refreshes with `POST /erp/refresh {erp_password}`, which follows the same path as ERP-02.
  Verify: delete the token in Redis; `POST /sync` returns 409 `ERP_SESSION_EXPIRED` and no `sync_jobs` row is created; with the mock ERP set to expire the token mid-sync, the job ends with `ERP_SESSION_EXPIRED`; refresh then succeeds.
- **ERP-09** (must) Unlinking deletes the `erp_links` row, the cached token, subjects, attendance, snapshots, calendar and holiday rows for that user.
  Verify: all rows gone after `DELETE /erp/link`.
- **ERP-10** (must) A 401 on ERP **login** ends the job with `ERP_AUTH_INVALID`.
  - **Link or refresh the student started** (`POST /erp/link`, `POST /erp/refresh`): only that job fails. `erp_links` (status, stored ciphertext, student reference) and any cached ERP token are left unchanged, so the student can try again. ERP-06 limits guessing.
  - **Background login** ([stored] sync): if the user has a link, it sets `erp_links.status = invalid`, stops scheduled syncs, and tells the student to re-link (web banner + Telegram message if linked). See A-47.

  Verify: mock ERP login 401 during a [stored] sync → status `invalid`; the scheduler enqueues nothing for that user. A refresh or re-link with a wrong password → job `ERP_AUTH_INVALID`, `erp_links` and the cached token unchanged, and a retry with the right password succeeds.
- **ERP-11** (must) A 401 on an ERP **data** call drops the cached token. [stored] The worker logs in once more and retries the call; if that login returns 401, ERP-10 applies. [token_only] The job ends with `ERP_SESSION_EXPIRED` and the link stays `active`.
  Verify: mock ERP data call 401 → [stored] one re-login, then success; [token_only] job error `ERP_SESSION_EXPIRED` and `erp_links.status` still `active`.

### 3.3 Sync (SYNC)

- **SYNC-01** (must) `POST /sync` enqueues a `sync_user` job and returns `202 {job_id}`. If a sync for that user is queued or running, it returns the existing `job_id`. [token_only] With no cached ERP token it returns 409 instead (ERP-08).
  Verify: five rapid calls return one `job_id` and produce one ERP login.
- **SYNC-02** (must) Manual sync cooldown: one per user per 10 minutes. Within the cooldown it returns 429 `SYNC_COOLDOWN` with `Retry-After`.
  Verify: second call within 10 minutes gets 429.
- **SYNC-03** (must) `GET /sync/{job_id}` returns `status` (`queued`, `running`, `succeeded`, `failed`), `error_code`, and timestamps. Only the job's owner can read it.
  Verify: another user's job returns 404.
- **SYNC-04** (must) A sync fetches the attendance summary and the calendar months, validates them (section 6), and writes subjects, attendance, the day's snapshot, calendar entries and holidays in **one transaction**.
  Verify: a fault injected after the first write leaves the previous data unchanged.
- **SYNC-05** (must) Data that fails validation is not written (the only write is the anomaly bookkeeping in section 6.3 rule 4); the job fails with `ERP_SCHEMA_CHANGED` (shape) or `ERP_DATA_INVALID` (business rules), and an admin alert is raised.
  Verify: mock ERP returns `present > total`; data unchanged; job error `ERP_DATA_INVALID`.
- **SYNC-06** (must) Retry policy: `ERP_UNAVAILABLE` and `ERP_RATE_LIMITED` retry up to 3 times at 30 s, 2 min, 10 min (±20% jitter). `ERP_AUTH_INVALID`, `ERP_FORBIDDEN`, `ERP_SCHEMA_CHANGED`, `ERP_DATA_INVALID`, `ERP_SESSION_EXPIRED` never retry. Link jobs (`link_erp`) retry `ERP_UNAVAILABLE` and `ERP_RATE_LIMITED` only once, after 30 s (±20%), then fail; nothing is stored.
  Verify: mock ERP 503 → 4 attempts total; mock 401 → 1 attempt; mock 503 during a link → 2 attempts and no `erp_links` row.
- **SYNC-07** (must) At most 5 ERP jobs run at once across the system.
  Verify: load test with 1,000 queued syncs; the mock ERP never sees more than 5 concurrent sessions.
- **SYNC-08** (must) Circuit breaker: 10 ERP failures (unavailable, timeout, 429) within 5 minutes opens the circuit for 10 minutes. While open, ERP jobs fail fast with `CIRCUIT_OPEN` and the UI/bot show "ERP unavailable". Then one test request decides whether to close it.
  Verify: inject 10 failures; the 11th job makes no HTTP call; after 10 minutes (mocked) one probe call is made.
- **SYNC-09** (must) [stored] Scheduled syncs run Monday–Saturday at slots 09:00, 11:00, 13:00, 15:00, 17:00, 19:00 IST, each user offset by a fixed jitter of 0–59 minutes derived from their user ID. Users inactive 7+ days sync once a day (19:00 slot); inactive 30+ days, never until they return.
  Verify: scheduler unit test with a fixed clock enqueues the expected users per slot.
- **SYNC-10** (must) [token_only] No scheduled ERP syncs. Syncs run on link, on refresh, on manual request, and when the student opens the dashboard or uses the bot while the token is valid and data is older than 2 hours (triggers `web_open` and `bot_open`; neither starts the SYNC-02 cooldown, and neither runs within 10 minutes of another sync; A-50).
  Verify: scheduler enqueues no `sync_user` jobs in token_only mode.
- **SYNC-11** (must) The ERP token is cached in Redis and reused until expiry (TTL = measured lifetime − 5 minutes, configured by `ERP_TOKEN_TTL_SECONDS`).
  Verify: two syncs within the TTL produce one ERP login.

### 3.4 Attendance and calculations (ATT)

All formulas are in section 5. The calculator is one module used by the API and the bot. The frontend never computes attendance numbers.

- **ATT-01** (must) `GET /attendance` returns, per subject: name, course code, attended `P`, held `T`, display %, status (`OK`, `EDGE`, `BELOW`, `NO_CLASSES`), `can_skip_now`, `must_attend`, plus `synced_at`, `stale` flag, overall %.
  Verify: response matches calculator output for fixtures; subjects ordered BELOW, EDGE, OK, NO_CLASSES, then by name.
- **ATT-02** (must) `GET /attendance/semester` returns `projection_status`, `semester_end` (the current term's `ends_on`, OPS-07) and, per subject, the estimated remaining classes `R` (BR-08), `skips_left_semester` or `CANNOT_RECOVER`, and `schedule_unknown`. Every projected number is flagged `estimated: true` (D-10). `projection_status` is one of:
  - `ESTIMATED`: projections are returned.
  - `TERM_NOT_SET`: no current term (OPS-07). No projections; clients show "Semester dates not set yet."
  - `NOT_ENOUGH_TIMETABLE_DATA`: under 7 days of class history (BR-08). No projections; clients show "Not enough timetable data yet."
  Verify: fixture with a known calendar and term gives the expected R and skips; no current term gives `TERM_NOT_SET`; a term whose first class was 5 days ago gives `NOT_ENOUGH_TIMETABLE_DATA`.
- **ATT-03** (must) `POST /attendance/simulate` accepts either `{subject_id, count}` (skip that subject's next `count` classes) or `{from, to}` (skip every class in a date range). It returns per affected subject: before and after %, status after, `must_attend` after, and whether recovery is still possible before semester end (flagged `estimated: true` when it depends on estimated classes, BR-10/BR-12). It also returns `summary: {stay_ok, total_affected}` (`stay_ok` = affected subjects whose status after is `OK` or `EDGE`) and `unaffected`, the subjects with no classes skipped. Clients display these; they never count them.
  Verify: DBMS 32/39 skip 1 → 80.0%, OK, can skip 2 after. OS 26/35 skip 1 → 72.2%, BELOW, must attend 4. A range affecting DBMS and OS gives `summary {stay_ok: 1, total_affected: 2}` and lists every other subject in `unaffected`.
- **ATT-04** (must) `GET /calendar/today` returns today's class blocks (IST) with, per block, `safe_to_skip` computed cumulatively per subject (BR-11).
  Verify: a subject with 2 classes today and `can_skip_now = 1` shows the first safe and the second not.
- **ATT-05** (must) `GET /attendance/history` returns the daily snapshots for the current semester.
- **ATT-06** (must) `PATCH /me/settings` accepts `target_pct` as an integer 50–95. All calculations use the user's target.
  Verify: target 80 changes `can_skip_now` per the formula.

### 3.5 Telegram bot (BOT)

- **BOT-01** (must) `POST /telegram/link` returns a one-time deep link `https://t.me/<bot>?start=<code>`. The code is 32 random URL-safe characters, valid 10 minutes, single use.
  Verify: a used or expired code gets "This link has expired. Create a new one in Settings."
- **BOT-02** (must) `/start <code>` links the chat to the user. A chat links to one user, a user to one chat; linking again replaces the old chat.
  Verify: after linking, `telegram_links` has the new `chat_id`; the old chat gets "link first".
- **BOT-03** (must) The bot works only in private chats. Group and channel updates are ignored.
- **BOT-04** (must) The webhook verifies `X-Telegram-Bot-Api-Secret-Token`, returns 200 within 1 second, deduplicates by `update_id` (24 hours), and hands the update to the worker.
  Verify: wrong secret returns 403; a repeated `update_id` is processed once.
- **BOT-05** (must) Commands: `/start`, `/status`, `/today`, `/bunk`, `/plan`, `/semester`, `/sync`, `/settings`, `/help`. Every reply ends with the persistent button menu (UI-UX section 6).
- **BOT-06** (must) `/status` reply matches `GET /attendance` for that user, with the last-updated time and a stale warning when applicable.
- **BOT-07** (must) `/bunk` without arguments shows subject buttons; choosing one, or `/bunk <subject> [today|tomorrow|<weekday>|<dd-mm>]`, replies with the ATT-03 result. With a day, it covers that subject's classes on that day; without, its next class.
- **BOT-08** (must) `/plan` offers buttons (Today, Tomorrow, Next 3 days, This week, Pick dates) and replies with the ATT-03 range result.
- **BOT-09** (must) `/semester` replies with ATT-02.
- **BOT-10** (must) `/sync` applies SYNC-01/02 and ERP-08, and later sends the outcome as a follow-up message.
- **BOT-11** (must) Free-text parser: recognises intents (bunk, skip, miss, leave → bunk; status, attendance → status; today → today; plan → plan) and subjects by course code, full name, or acronym of the name's significant words (ignoring "and", "of", "the", "&"), case-insensitive. Ambiguous subject → buttons to choose. Unrecognised → "I didn't get that" + menu.
  Verify: table-driven tests: "can i bunk dbms today", "skip OS tomorrow", "attendance", "bunk ds" (ambiguous between two subjects → buttons).
- **BOT-12** (must) Unlinked chats get only `/help` and "Link your account at <web URL> → Settings → Connect Telegram."
- **BOT-13** (must) The bot never asks for or accepts any password. If a message looks like it contains one (matches the user's ERP username followed by more text), it replies with a warning to delete the message.
- **BOT-14** (must) Rate limit: 30 messages per user per hour; beyond that, one "slow down" reply per hour.
- **BOT-15** (should) Alerts (if `alerts_on`): after a sync, for each subject whose status moves into `BELOW` or `EDGE`, send one message. No repeat until the status leaves and re-enters.
  Verify: two syncs with the same BELOW state send one alert.
- **BOT-16** (should) Morning briefing (if `briefing_on`): at 07:30 IST on days with classes, send today's classes with safe/attend marks. Skipped if no classes today.
- **BOT-17** (must) If the ERP is not linked or never synced, every data command replies with the next step (link on the web, or "first sync in progress").
- **BOT-18** (should) Alerts (BOT-15) and briefings (BOT-16) show the time of the sync their data comes from (`synced_at`, in IST).
  Verify: an alert's text contains the `synced_at` time of the sync that produced it.
- **BOT-19** (must) `/settings` shows the current Alerts and Morning briefing settings with an inline toggle for each (updating `telegram_links.alerts_on` / `briefing_on`), and a **Disconnect Telegram** button that asks for confirmation before deleting the link.
  Verify: a toggle flips its column; Disconnect without confirming leaves `telegram_links` unchanged; confirming deletes the row and records an audit event.
- **BOT-20** (should) Quiet hours 22:00–07:00 IST: alerts and briefings are not sent; they are queued until 07:00. Direct replies and the results of syncs the user asked for are always sent at once.
  Verify: with the clock at 23:00 IST (mocked), an alert is deferred to 07:00 and a `/sync` result is sent at once.

### 3.6 Account and privacy (ACC)

- **ACC-01** (must) `GET /me/export` returns a JSON file of everything stored about the user (excluding the password hash and ciphertext).
- **ACC-02** (must) `DELETE /me` requires the current password. It immediately replaces the username and email with `deleted-<id>` (so both can be registered again), deletes ERP link data and the Telegram link, logs the user out everywhere, and hard-deletes all remaining rows within 7 days.
  Verify: ERP and Telegram rows gone at once; registering again with the old username and email succeeds at once; cleanup job removes the rest.
- **ACC-03** (must) Consent and privacy notice: the ERP link form shows the notice summary and a link to `/privacy`; `users.consent_at` records the time of consent.
- **ACC-04** (must) Audit events are recorded for: login success/fail, logout, password reset, ERP link/unlink/refresh, Telegram link/unlink, export, delete, and admin changes to academic terms and term holidays. IP addresses are stored only as a salted hash.

### 3.7 Admin and operations (OPS)

- **OPS-01** (must) `GET /admin/health` returns: queue depth per queue, jobs succeeded/failed in the last hour by error code, circuit state, last `ERP_SCHEMA_CHANGED` time, count of linked users.
- **OPS-02** (must) `GET /health` returns 200 if the process is up. `GET /ready` returns 200 only if Postgres and Redis respond within 1 second. Neither calls the ERP.
- **OPS-03** (must) Retention job (daily 03:00 IST): delete `sync_jobs` older than 30 days, snapshots, audit events and activity days older than 365 days, and finish pending account deletions.
- **OPS-04** (must) Activity: the first authenticated web request and the first bot message from a linked chat each IST day upsert `user_activity_days (user_id, day)` with `via_web` / `via_bot` set. PRD success metrics are computed from this table.
  Verify: two web requests and one bot message on one day give one row with both flags true.
- **OPS-05** (must) Academic terms (A-35): the admin lists, creates, edits and deletes terms on `/admin` (`/admin/terms`). Each term has `semester_no` (1–12), `starts_on`, `ends_on` (the last working day) and optional `notes`, entered from the college's official academic calendar. Rules: `ends_on` ≥ `starts_on`; (`semester_no`, `starts_on`) is unique; two terms for the same `semester_no` may not overlap.
  Verify: a non-admin gets 403; a duplicate or overlapping term returns 409 `TERM_CONFLICT`; `ends_on` before `starts_on` returns 422; each change records an audit event.
- **OPS-06** (should) Term holidays (A-35): the admin adds and removes optional (date, name) entries on a term, for holidays or exam days the ERP calendar doesn't show. Each date must lie within the term. They are excluded from `R` exactly like ERP holidays (BR-08), and `/today` treats them as holidays.
  Verify: a term holiday on a class day lowers that subject's `R` by the classes on that day; a date outside the term returns 422.
- **OPS-07** (must) Current term: a student's current term is the `academic_terms` row whose `semester_no` equals `erp_links.semester_no` and whose `starts_on` ≤ today ≤ `ends_on` (IST). With no current term, projections are not computed (ATT-02 `projection_status: TERM_NOT_SET`).
  Verify: a student in semester 5 with only a semester 3 term, or with a semester 5 term that has ended, gets `TERM_NOT_SET`.

## 4. Error handling

All API errors use one shape. No stack traces or raw exception text reach clients.

```json
{ "error": { "code": "VALIDATION_ERROR", "message": "Password must be at least 8 characters.", "fields": { "password": "too_short" } } }
```

| HTTP | Code | When |
| --- | --- | --- |
| 400 | `RESET_TOKEN_INVALID` | Reset token unknown, used or expired |
| 401 | `AUTH_REQUIRED` | No or expired session |
| 401 | `INVALID_CREDENTIALS` | Wrong username or password |
| 403 | `FORBIDDEN` | Not allowed, bad Origin, bad webhook secret |
| 404 | `NOT_FOUND` | Resource missing or not owned |
| 409 | `USERNAME_TAKEN`, `EMAIL_TAKEN` | Registration conflict |
| 409 | `ERP_NOT_LINKED` | Data or sync requested before linking |
| 409 | `ERP_ALREADY_LINKED` | Link requested while linked |
| 409 | `ERP_SESSION_EXPIRED` | [token_only] Sync requested with no valid token |
| 409 | `TERM_CONFLICT` | Academic term duplicates or overlaps another term for the same semester (OPS-05) |
| 413 | `PAYLOAD_TOO_LARGE` | Body over 1 MB |
| 422 | `VALIDATION_ERROR`, `CONSENT_REQUIRED` | Bad input |
| 429 | `RATE_LIMITED`, `SYNC_COOLDOWN` | Limits; always with `Retry-After` |
| 500 | `INTERNAL_ERROR` | Unexpected; message is generic, details go to Sentry |
| 503 | `SERVICE_UNAVAILABLE` | Postgres or Redis down |

**Job error codes** (in `sync_jobs.error_code`): `ERP_AUTH_INVALID`, `ERP_ACCOUNT_IN_USE`, `ERP_FORBIDDEN`, `ERP_RATE_LIMITED`, `ERP_UNAVAILABLE`, `ERP_SCHEMA_CHANGED`, `ERP_DATA_INVALID`, `ERP_SESSION_EXPIRED`, `CIRCUIT_OPEN`, `JOB_TIMEOUT`. Each maps to one user-facing message in [UI-UX.md](UI-UX.md) section 8.

## 5. Business rules

Notation: `P` = classes attended, `T` = classes held so far, `t` = target percent (integer, default 75), `R` = remaining scheduled classes. Let `a = 20t − 1` and `b = 2001 − 20t`. For `t = 75`: `a = 1499`, `b = 501`.

| ID | Rule |
| --- | --- |
| BR-01 | Each subject is judged on its own against `t`. The overall % (ΣP / ΣT) is informational only. |
| BR-02 | **Pass:** `T = 0` or `2000·P ≥ a·T`. This equals "the % rounded half-up to one decimal is at least `t`" (74.95 passes, 74.94 fails). Integer arithmetic only. |
| BR-03 | **Display %:** tenths = `⌊(2000·P + T) / (2·T)⌋`, shown as tenths / 10 with one decimal. `T = 0` shows "—". Displayed value ≥ `t` exactly when BR-02 passes. |
| BR-04 | **Status:** `NO_CLASSES` if `T = 0`; `BELOW` if it fails BR-02; `EDGE` if it passes and `can_skip_now = 0`; otherwise `OK`. |
| BR-05 | **Can skip now** = `max(0, ⌊(2000·P − a·T) / a⌋)` |
| BR-06 | **Must attend** = `max(0, ⌈(a·T − 2000·P) / b⌉)` (consecutive classes attended to pass again) |
| BR-07 | **One class** = one separate block on the ERP calendar, whatever its length. Two separate blocks of the same subject = 2. A block is one distinct (`time_table_id`, date) among the `active = true` class entries of the ERP calendar month (ERP-CONTRACT §3.6). |
| BR-08 | **Remaining `R` (an estimate, D-10).** The ERP publishes classes only a week ahead (ERP-CONTRACT §3.6), so `R` = **published** + **estimated** classes for the subject. **Published:** its class blocks in `calendar_entries` starting after now (IST), up to the last published class day `L` (the latest `date_of_class` of any active class). **Estimated:** for each date after `L` (and from today, counting only classes that start after now) up to the current term's `ends_on` (OPS-07), the weekly pattern's classes for that date's weekday; days in `holidays` or `term_holidays` add nothing. **Weekly pattern:** for each weekday, the (`start_time`, trimmed `course_code`) of the active classes on the most recent date of that weekday that had active classes and was not a holiday, taken from the last 14 days and the published future days. The latest week wins, so a timetable change applies from the next sync. `R` is recomputed from the latest synced calendar whenever projections are served, and never stored. **Unknown when:** there is no current term (`TERM_NOT_SET`); or class history spans under 7 days, counted from the earliest active class in the last 14 days to today (`NOT_ENOUGH_TIMETABLE_DATA`); or, for one subject only, it has no published classes and no pattern classes (`schedule_unknown`). |
| BR-09 | **Skips left this semester:** `v = 2000·(P + R) − a·(T + R)`. If `v < 0`: `CANNOT_RECOVER`. Else `min(R, ⌊v / 2000⌋)`. An estimate, because `R` is (BR-08). |
| BR-10 | **Simulate skipping `k` classes:** result is `(P, T + k)`; report BR-03/04 on it and BR-06 for recovery. Recovery is "possible this semester" if `must_attend ≤ R − k`. Skipping more than `R` classes (`k > R`) is rejected; the web UI and the bot cap the count at `R`. If `R` is unknown (BR-08), recovery is reported as unknown. Because `R` is estimated, the result is flagged as an estimate. |
| BR-11 | **Today marking:** for a subject with classes `c1..cn` today (in time order), `ci` is safe to skip if skipping `c1..ci` keeps BR-02 true. |
| BR-12 | **Leave plan:** for each subject, `k` = its published class blocks in `[from, to]` plus, for dates after the last published class day, its weekly-pattern classes (BR-08, holidays excluded); apply BR-10. Results that include estimated classes are flagged as estimates. |
| BR-13 | `P` and `T` always come from the ERP attendance data. The calendar is used only to count future classes. |
| BR-14 | All dates and "today" are in Asia/Kolkata. Timestamps are stored in UTC. |
| BR-15 | Data is **stale** when `synced_at` is more than 6 hours old. |

**Required calculator tests** (all must pass): the 74.95/74.94 boundary at T = 2000 and T = 10000; `T = 0`; `P = T`; `P > T` rejected; `R = 0`; worked examples below; and a brute-force property test comparing BR-02/05/06/09 against step-by-step simulation for every `P ≤ T < 80`, `R < 25`, `t ∈ {50, 55, …, 95}` (every multiple of 5 from 50 to 95).

| P/T | Display | Status | Can skip now | Must attend |
| --- | --- | --- | --- | --- |
| 26/35 | 74.3% | BELOW | 0 | 1 |
| 32/39 | 82.1% | OK | 3 | 0 |
| 23/30 | 76.7% | EDGE | 0 | 0 |
| 29/40 | 72.5% | BELOW | 0 | 4 |
| 26/35, R = 10 | — | — | skips left this semester: 2 | — |

## 6. Data requirements

### 6.1 Entities

Defined in [ARCHITECTURE.md](ARCHITECTURE.md) section 6: `users`, `erp_links`, `telegram_links`, `subjects`, `attendance`, `attendance_snapshots`, `academic_terms`, `term_holidays`, `calendar_entries`, `holidays`, `sync_jobs`, `audit_events`, `user_activity_days`.

### 6.2 Input validation

| Field | Rule |
| --- | --- |
| `username` | 3–32 chars, `^[a-z0-9_]+$` after lowercasing |
| `email` | RFC 5322 basic check, max 254, stored lowercase |
| `password` | 8–128 chars, AUTH-03 |
| `erp_username` | 1–64 chars, no whitespace |
| `erp_password` | 1–128 chars; never stored in plaintext or logged |
| `target_pct` | integer 50–95 |
| `semester_no` (term) | integer 1–12 |
| `starts_on`, `ends_on` (term) | ISO dates, `starts_on` ≤ `ends_on`, term at most 366 days |
| `notes` (term) | 0–500 chars |
| term holiday `date`, `name` | ISO date within the term; name 1–100 chars |
| `count` (simulate) | integer 1–30 |
| `from`, `to` | ISO dates, `from ≤ to`, range ≤ 31 days, within the current semester |
| Any request body | ≤ 1 MB; unknown fields rejected |

### 6.3 ERP data validation (before any write)

1. Shape: required fields present with correct types (Pydantic models in `app/erp/models.py`); otherwise `ERP_SCHEMA_CHANGED`.
2. Per subject: `0 ≤ P ≤ T ≤ 1000`; otherwise `ERP_DATA_INVALID`.
3. Subject count 1–30.
4. Against the previous successful sync, unless the ERP semester number increased: subject count within ±50%, and no subject's `T` decreased by more than 5. A violation is rejected (`ERP_DATA_INVALID`) and its hash (SHA-256 of the normalised, sorted `course_code`/`P`/`T` list) is recorded: if it equals `erp_links.anomaly_hash`, `anomaly_count` goes up by 1; otherwise the hash is stored with `anomaly_count = 1`. When the same hash arrives a third time in a row, the data is accepted and logged as a correction. Any accepted sync resets `anomaly_hash` to NULL and `anomaly_count` to 0. This bookkeeping is the only write a rejected sync makes, and the hash is never logged.
5. Calendar: each class block has start < end; entries classified and counted as in ERP-CONTRACT §3.6 (holiday if `holiday_name` is present; only `active = true` classes; one class per distinct `time_table_id` + date); blocks matched to subjects by `course_code` after trimming whitespace. Unmatched blocks are stored with `subject_id = null`, counted in a metric, and excluded from projections.

### 6.4 Retention

| Data | Kept for |
| --- | --- |
| Account, subjects, attendance, calendar, holidays | Until unlink or account deletion |
| `attendance_snapshots` | 365 days |
| `academic_terms`, `term_holidays` | Until the admin deletes them |
| `user_activity_days` | 365 days |
| `sync_jobs` | 30 days |
| `audit_events` | 365 days |
| Sessions | 7 days idle / 30 days absolute |
| ERP token | Its measured lifetime, minus 5 minutes |
| Logs | 14 days |
| Raw ERP responses | Never stored |

## 7. Edge cases

| Case | Required behaviour |
| --- | --- |
| No classes held yet (`T = 0`) | Status `NO_CLASSES`, "—" %, never an alert |
| Subject on calendar but not in attendance | Shown in Today with "no attendance yet"; excluded from status |
| Subject with no published classes and no weekly-pattern classes | Status works; projection shows "schedule unknown" (`schedule_unknown: true`) |
| Under 7 days of class history (start of a term) | Projections hidden (`NOT_ENOUGH_TIMETABLE_DATA`); status, today and bunk still work; web and bot say "Not enough timetable data yet." |
| Timetable changes during the term | For each weekday the most recent week's classes are used (BR-08); estimates update on the next sync |
| Classes published for the next week too | Published days are used as they are; the estimate starts the day after the last published class day |
| Semester ended / not started | Projections hidden; status still shown; bot says "no upcoming classes" |
| Semester dates not set (no current term, OPS-07) | Projections hidden (`TERM_NOT_SET`); status, today and bunk still work; web and bot say "Semester dates not set yet." |
| Today is a holiday (row in `holidays` or `term_holidays`) | `/today` says "No classes today: <holiday name>" ("No classes today." if the ERP gives no name); no briefing sent |
| Class already in progress | Counts as past for R (start ≤ now) |
| ERP attendance lags the calendar (class held, not yet marked) | Use ERP P/T as truth; show the sync time so the student knows |
| Student asks about a subject that doesn't exist | Buttons with their subjects |
| Two subjects share an acronym | Ask with buttons (BOT-11) |
| Sync and unlink race | Sync job checks the link still exists inside its transaction; aborts if not |
| Account deleted while a job is queued | Job finds no user and exits without error |
| Telegram blocked the bot (403 from Telegram) | Mark `telegram_links` inactive; stop sending |
| Redis down | API returns 503 `SERVICE_UNAVAILABLE`; no data loss; jobs resume when Redis returns |
| ERP down | Cached data served with "ERP unavailable" banner; circuit breaker (SYNC-08) |
| Clock at midnight IST during a sync | Snapshot `day` uses the job's start time in IST |

## 8. Non-functional requirements

### 8.1 Security

- **SEC-01** The app refuses to start if any required secret is missing or set to a placeholder value.
- **SEC-02** No secret in the repo: gitleaks in pre-commit and CI; `.env*` ignored, `.env.example` only.
- **SEC-03** Cookies `HttpOnly; Secure; SameSite=Lax`; HSTS (1 year); strict CSP (no inline scripts, self only, no CDNs); `X-Content-Type-Options: nosniff`; `Referrer-Policy: strict-origin-when-cross-origin`.
- **SEC-04** Logs and Sentry never contain passwords, tokens, cookies, ERP responses, roll numbers or attendance values. Verified by a log-redaction test that runs a full link + sync and scans all captured output.
- **SEC-05** ERP passwords: encrypted at the API with the worker's public key; the private key exists only in the ERP worker container.
- **SEC-06** Containers run as non-root; images built from pinned, hash-locked dependencies; `pip-audit` and `pnpm audit` pass in CI (no high or critical).
- **SEC-07** Debug mode, interactive docs (`/docs`) and stack traces are disabled in production.

### 8.2 Performance

| ID | Requirement | Measured by |
| --- | --- | --- |
| PERF-01 | API read endpoints p95 < 300 ms at 200 concurrent users | k6 against staging |
| PERF-02 | Bot reply (no ERP call) p95 < 3 s from webhook to `sendMessage` | Worker timing logs |
| PERF-03 | Manual sync result available within 60 s p95 when the ERP is healthy | `sync_jobs` timings |
| PERF-04 | A burst of 1,000 sync jobs drains without ERP concurrency ever exceeding 5 | k6 + mock ERP |
| PERF-05 | Web app first load < 200 KB JS gzipped; Lighthouse performance ≥ 90 on mobile | CI build check + manual Lighthouse |

### 8.3 Reliability

- **REL-01** Availability target 99% per month for web, API and bot.
- **REL-02** Postgres backups daily, kept 14 days. RPO 24 hours, RTO 4 hours. One restore drill before launch.
- **REL-03** A failed or malformed ERP response never changes stored attendance (SYNC-04/05).
- **REL-04** Worker crash mid-job: Arq retries the job; the per-user lock expires after 120 s.

### 8.4 Privacy

- **PRIV-01** Collect from the ERP only: ERP user ID, ERP `student_id` and semester (internal identifiers, never shown or logged), course codes and names, attendance counts, semester dates, holidays and class blocks. Every other field the ERP returns (for example, the personal details in the student-details response) is discarded on parse.
- **PRIV-02** A privacy notice at `/privacy` states what is collected, why, retention, and how to export or delete.
- **PRIV-03** A written breach-response plan exists before launch (owner, steps, who is told, within 72 hours).

### 8.5 Accessibility and usability

- **A11Y-01** Web app meets WCAG 2.2 AA (details in [UI-UX.md](UI-UX.md) section 10).
- **A11Y-02** Status is never conveyed by colour alone: every status has a text label.

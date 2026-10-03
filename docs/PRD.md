# Product Requirements Document

**Product:** HELP-me-BUNK (working name; rename pending, see [DECISIONS.md](DECISIONS.md) D-03)
**Owner:** Hardik Singh
**Status:** Draft v1, 2 Oct 2026
**Related:** [SRS](SRS.md) · [Architecture](ARCHITECTURE.md) · [UI/UX](UI-UX.md) · [Development Plan](DEVELOPMENT-PLAN.md)

---

## 1. Summary

A Telegram bot and web app that tells Acharya Institute students, per subject, how many classes they can skip and still stay at or above 75%, and how many they must attend to recover. Attendance and the class calendar come from the college ERP. Every number comes from one tested calculation engine.

This is a rebuild. The previous version leaked credentials, lost data and could not run more than one process (see the audit). The product idea stays; the code does not.

## 2. Problem

- Students must keep **each subject** at or above 75% to stay eligible. Missing the line has real consequences.
- The ERP shows raw attendance, but not the answer students need: *"If I skip this class, am I still safe? If not, how many classes do I need to attend to recover?"*
- Students work this out by hand, on the way to class, and often get it wrong. Rounding (74.95% counts as 75%) and labs that count as one class make mental maths unreliable.
- Checking the ERP website on a phone is slow. Students already live in chat apps.

## 3. Target users

| Persona | Description | Main need |
| --- | --- | --- |
| Primary: the planner | Any Acharya student who tracks attendance closely | A fast, correct yes/no on "can I skip this?" |
| Primary: the recoverer | A student below 75% in one or more subjects | "How many classes do I need to attend, and by when?" |
| Secondary: the admin | The developer operating the service | Know whether syncs are working and why one failed |

Assumed population for the MVP: up to 1,000 registered students, all from Acharya Institute, using one ERP.

## 4. Goals and non-goals

**Goals (MVP)**

1. Give a correct per-subject answer: percentage, "can skip N now" or "must attend N more".
2. Answer "can I bunk X today/tomorrow?" in Telegram within 3 seconds, in one tap or one sentence.
3. Project each subject to semester end using the ERP calendar.
4. Never show wrong or silently stale numbers; always show when data was last updated.
5. Handle student data safely: no leaked secrets, consent before linking, self-serve export and delete.

**Non-goals (MVP)**

- Supporting colleges other than Acharya.
- Marks, fees, results or any ERP data other than attendance and the calendar.
- AI/LLM chat. The bot understands a fixed set of phrasings (see [DECISIONS.md](DECISIONS.md) D-04).
- Native mobile apps.

## 5. MVP features

| ID | Feature | Interface | Priority |
| --- | --- | --- | --- |
| F1 | Account: register, login, logout, password reset | Web | Must |
| F2 | Link ERP account with explicit consent | Web | Must |
| F3 | Sync attendance and the ERP calendar (semester dates, holidays, class blocks) | Background | Must |
| F4 | Attendance status per subject: %, attended/held, can skip or must attend | Web + Telegram (`/status`) | Must |
| F5 | Bunk check for a subject's next class or a whole day | Web + Telegram (`/bunk`, free text) | Must |
| F6 | Today view: each class marked safe to skip or must attend | Web + Telegram (`/today`) | Must |
| F7 | Leave planner: skip a date range, see the impact and recovery | Web + Telegram (`/plan`) | Must |
| F8 | Semester projection: skips left per subject until semester end | Web + Telegram (`/semester`) | Must |
| F9 | Link Telegram to an account with a one-time link | Web + Telegram | Must |
| F10 | Alerts: a subject falls below 75% or reaches zero skips left | Telegram | Should |
| F11 | Morning briefing on class days | Telegram | Should |
| F12 | Settings: target %, notification toggles, unlink ERP/Telegram | Web | Must |
| F13 | Data export and account deletion | Web | Must |
| F14 | Admin health view: queue depth, sync failure rate, circuit state | Web (admin only) | Must |
| F15 | Freshness everywhere: "updated 10:30 AM", stale warning, ERP-down banner | Web + Telegram | Must |

## 6. User stories

Each story's acceptance criteria are detailed and numbered in the [SRS](SRS.md).

**Account and setup**

- US-01. As a student, I can create an account with a username, email and password, so my data is mine.
  - AC: password under 8 characters or on the breached list is rejected with a clear message.
- US-02. As a student, I can link my ERP account after reading what is stored and why, so the app can fetch my attendance.
  - AC: the link button stays disabled until I tick consent; wrong ERP credentials show "Wrong ERP username or password" within 15 seconds.
- US-03. As a student, I can connect Telegram by tapping one button, so I never type a password into Telegram.
  - AC: the link expires after 10 minutes and works once.

**Daily use**

- US-04. As a student, I send `/status` and see every subject with its %, attended/held, and "can skip N" or "attend N more", alerts first.
  - AC: every number matches the calculator's output for the stored attendance; the reply shows the last-updated time.
- US-05. As a student, I type "can I bunk DBMS today" and get yes/no, the new %, and how many classes I'd need to recover if no.
  - AC: the answer matches `/bunk` for the same subject and day.
- US-06. As a student, I send `/today` and see today's classes, each marked safe to skip or must attend.
- US-07. As a student, I plan leave from Thursday to Saturday and see each subject's % after, and what it takes to recover.
- US-08. As a student, I see how many classes I can still skip in each subject before semester end.
  - AC: when even full attendance can't reach 75%, the bot says so plainly.
- US-09. As a student, I get a Telegram alert when a subject drops below 75% or reaches zero skips left.
  - AC: one alert per state change, not one per sync.

**Trust and control**

- US-10. As a student, I always see when my data was last updated, and a warning if it's older than 6 hours.
- US-11. As a student, I can download all my data and delete my account.
  - AC: ERP link data is deleted immediately; everything else within 7 days.
- US-12. As the admin, I can see whether syncs are failing and why, without seeing anyone's credentials or attendance.

## 7. Business rules (summary)

Defined precisely in [SRS](SRS.md) section 5.

- Each subject must stay at or above the target (default 75%) on its own. Overall % is informational.
- Each separate block on the ERP calendar counts as one class, whatever its length.
- A percentage passes if it rounds to the target at one decimal place: 74.95% passes, 74.94% fails.
- Semester dates, holidays and the class schedule come from the ERP calendar.

## 8. Success metrics

| Metric | Target 8 weeks after launch | How measured |
| --- | --- | --- |
| Weekly active users (used web or bot in the week) | 300 | `user_activity_days` |
| Week-4 retention | ≥ 40% of users who linked ERP | Cohort query on `user_activity_days` |
| Calculation correctness | 100% agreement with hand-checked samples; 0 reported wrong answers | Unit tests + bug reports |
| Sync success rate (ERP healthy) | ≥ 98% | `sync_jobs` |
| Bot reply time p95 (no ERP call) | < 3 s | Worker timing logs |
| Dashboard API p95 | < 300 ms | API metrics |
| Security incidents | 0 | — |

## 9. Assumptions

| # | Assumption | If wrong |
| --- | --- | --- |
| A1 | The updated ERP offers a JSON API a server can use with the student's own login (to be confirmed in P1-05; see D-07) | Syncs fail; app serves last data; contract tests detect the change |
| A2 | The ERP exposes a calendar with semester dates, holidays and class blocks | Projections (F8) and Today (F6) need another data source |
| A3 | The college treats 74.95% as 75% and nothing lower | Change one constant; tests updated |
| A4 | Students are willing to link their ERP account | Adoption is low; a manual-entry mode would be needed |
| A5 | ERP traffic of ≤ 5 concurrent logins does not trigger blocking | Lower concurrency; sync less often |

## 10. Risks

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| College blocks the server IP or objects to the app | Medium | High | Approach the college (D-02), rename (D-03), keep ERP traffic low and honest |
| Stored ERP passwords leak | Low | Critical | Default to not storing them (D-01); if stored, worker-only key |
| ERP API changes shape | Medium | High | Contract tests, `ERP_SCHEMA_CHANGED` alert, keep last good data |
| Wrong number shown | Low | High | One integer-only calculator, boundary tests, API-served only |
| Legal exposure under DPDP Act 2023 | Medium | High | Consent, notice, export/delete, breach plan, legal advice before launch |
| Old leaked credentials still exploitable | High (not rotated) | Critical | Rotation skipped by owner decision (A-30); old credentials are never reused (A-18) |

## 11. Out of scope (MVP)

- LLM or AI chat.
- OCR or manual timetable entry (the ERP calendar replaces it).
- Other colleges or ERPs.
- Marks, fees, results.
- Social features: friends, groups, leaderboards.
- Native apps, WhatsApp, Discord.
- Payments or premium tiers.
- SSE/WebSockets (polling job status is enough).

## 12. Release criteria

The MVP ships when:

1. Every "Must" feature in section 5 meets its SRS acceptance criteria.
2. The launch checklist in the [Development Plan](DEVELOPMENT-PLAN.md) is complete.
3. Open decisions D-01, D-02 and D-03 are resolved and recorded.
4. A soft launch with 20–50 students runs for one week with no data-integrity bug.

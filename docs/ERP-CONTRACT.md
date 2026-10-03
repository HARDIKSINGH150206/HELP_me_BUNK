# ERP Contract

The Acharya ERP has no public API. This document records what the system relies on, so parsers, fixtures and the mock ERP stay in sync. **No real values in this file**: no tokens, roll numbers, names or IDs.

**Status:** the ERP has been updated. Everything below describes the ERP before the update and is **unverified (pre-update)**. P1-05 captures the new contract from scratch with `tools/erp-probe` (owner's own account, structure only). If the new login needs CAPTCHA, OTP or device verification, see D-07; we never bypass it.

Base URL: `https://acerp.acharyaerptech.in` (set via `ERP_BASE_URL`) — unverified (pre-update).

Request rules for our client:

- Honest `User-Agent: HELP-me-BUNK/<version> (+<contact URL>)`. No copied browser headers.
- 5 s connect timeout, 20 s read timeout, TLS verified.
- Only the endpoints below. Student details and internal marks endpoints exist but are **not used** (PRIV-01).

## 1. Login — unverified (pre-update)

`POST /api/authenticate`

Request body: `{ "username": "<erp username>", "password": "<erp password>" }`

| Response field | Type | Used for | Captured (P1-05) |
| --- | --- | --- | --- |
| token | string | `Authorization: Bearer` on later calls | ☐ exact field name |
| userId | ☐ exact JSON type; always stored and passed as a string | path parameter; `erp_links.erp_user_id` (text) | ☐ exact field name |

- Wrong credentials: status ☐ (expected 401) and body shape ☐.
- Token lifetime: ☐ minutes (P1-06) → `ERP_TOKEN_TTL_SECONDS`.

## 2. Attendance — unverified (pre-update)

`GET /api/academic/students/{userId}/studentAttendance`

| Field | Type | Meaning | Captured |
| --- | --- | --- | --- |
| course code | ☐ | Matches `subjects.course_code` | ☐ |
| course name | ☐ | Display name | ☐ |
| present | ☐ | `P`: classes attended | ☐ |
| total | ☐ | `T`: classes held | ☐ |

Use the exact field names captured in P1-05; anything else is a parse error (`ERP_SCHEMA_CHANGED`).

## 3. Courses — unverified (pre-update)

`GET /api/academic/students/{userId}/courses`

- Grouped by semester. Rule: use the highest semester that has at least one course (an empty future semester must not be picked).
- Fields: ☐ semester key, ☐ course code, ☐ course name.

## 4. Calendar — unverified (pre-update; to discover in P1-05)

Endpoint: ☐ (find it in the ERP web app's network tab while opening the calendar page).

Needed fields:

| Field | Captured |
| --- | --- |
| Semester start date | ☐ |
| Semester end date | ☐ |
| Holidays (date, name) | ☐ |
| Class blocks per day: date, start time, end time, course code or name | ☐ |
| Time zone of times (assumed IST) | ☐ |
| Range per request (whole semester, a month, a week?) | ☐ |

How labs appear (one block or several) must be checked against BR-07 with a real lab day.

## 5. Fixtures

Stored in `tools/mock-erp/fixtures/`, one folder per scenario, one JSON file per endpoint.

| Scenario | Purpose |
| --- | --- |
| `normal` | Typical mid-semester student |
| `below-75` | At least one subject under 75%, one at EDGE |
| `labs` | A day with a multi-hour lab block and a day with two separate blocks of one subject |
| `holiday-week` | Holidays inside the calendar range |
| `new-semester` | Semester number increased; new course list |
| `zero-classes` | A subject with `total = 0` |
| `changed-shape` | A renamed field (must cause `ERP_SCHEMA_CHANGED`) |
| `invalid-data` | `present > total` (must cause `ERP_DATA_INVALID`) |

Sanitizing rules: replace names with "Student One" etc., roll numbers with `TEST0001`, numeric IDs with small fake numbers; keep every field name, type and nesting exactly; review each file by hand and run gitleaks before committing.

## 6. Change log

| Date | Change | Detected by |
| --- | --- | --- |
| — | — | — |

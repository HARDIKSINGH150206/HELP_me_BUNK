# ERP Contract

The Acharya ERP has no public API. This document records what the system relies on, so parsers, fixtures and the mock ERP stay in sync. **No real values in this file**: no tokens, roll numbers, names or IDs. Values in `{braces}` are placeholders.

**Status (3 Oct 2026):** the endpoints below were seen in the browser's network tab on the updated ERP, using the owner's own account. The login showed **no CAPTCHA and no OTP**; responses are JSON and send `Access-Control-Allow-Origin: *`. Field names, request bodies and status codes are **not captured yet**: every ☐ is *to capture with `tools/erp-probe`* (P1-05).

## 1. Hosts

| Setting | Host | Used for |
| --- | --- | --- |
| `ERP_AUTH_URL` | `https://system-ap-south-1-lb.acerp.api.backend.acharyaerptech.in` | Login only (§3.1) |
| `ERP_API_URL` | `https://system-ap-south-1.student.api.backend.acharyaerptech.in` | Every data call (§3.2–§3.6) |

## 2. Rules for our client

- Honest `User-Agent: HELP-me-BUNK/<version> (+<contact URL>)`. No copied browser headers.
- 5 s connect timeout, 20 s read timeout, TLS verified.
- Data calls send the login token, expected as `Authorization: Bearer {token}` (☐ to capture with `tools/erp-probe`).
- Only the endpoints below. Marks, fees and every other endpoint are **not used** (PRIV-01).
- **The auid is personal data.** The auid is the student's roll number. It is sent only as the query parameter of §3.2. It is never logged (log path templates, never filled-in URLs), never put in fixtures, and never stored anywhere except `erp_links.erp_username`, and only if it turns out to be the login username (☐ to confirm).
- **IDs are never logged.** That covers `{user_id}`, `{student_id}`, `{attendance_id}` and the token.
- **Student details are read for three values only.** From §3.2 we read only `{student_id}`, `{attendance_id}` and `{semester}`. Every other field in that response (name, contact details and so on) is ignored and never stored (PRIV-01).

## 3. Endpoints

**Call chain:**
1. Log in (§3.1) and get `{token}` and `{user_id}`.
2. Get the student details by auid (§3.2) and read `{student_id}`, `{attendance_id}` and `{semester}`.
3. Make the data calls (§3.3–§3.5). These can run in parallel.

### 3.1 Login

`POST {ERP_AUTH_URL}/api/authenticate`

| Item | Expected | Captured |
| --- | --- | --- |
| Request body | JSON `{ "username": "{erp username}", "password": "{erp password}" }` | ☐ to capture with `tools/erp-probe` |
| Token field | string, sent as `Authorization: Bearer {token}` | ☐ to capture with `tools/erp-probe` |
| User ID field (`{user_id}`) | number or string; stored as a string | ☐ to capture with `tools/erp-probe` |
| Wrong credentials | status 401 (expected), body shape | ☐ to capture with `tools/erp-probe` |
| Token lifetime | minutes → `ERP_TOKEN_TTL_SECONDS` (P1-06) | ☐ to measure with `tools/erp-probe --token-lifetime` |

### 3.2 Student details (by auid)

`GET {ERP_API_URL}/api/student/getStudentDetailsBasedOnAuidAndStrudentId?auid={auid}`

"Strudent" is the ERP's own spelling; use it as is.

| Value | Expected | Captured |
| --- | --- | --- |
| `{auid}` | The roll number; probably the login username | ☐ to confirm with `tools/erp-probe` |
| `{student_id}` | ID used in every later path | ☐ field name, to capture with `tools/erp-probe` |
| `{attendance_id}` | The middle ID in §3.4. Which field it is, is unknown | ☐ to capture with `tools/erp-probe` |
| `{semester}` | Current semester, used in §3.4 | ☐ field name and type (number or label), to capture with `tools/erp-probe` |

### 3.3 Courses

`GET {ERP_API_URL}/api/academic/students/{student_id}/courses`

| Field | Meaning | Captured |
| --- | --- | --- |
| course code | Matches `subjects.course_code` | ☐ to capture with `tools/erp-probe` |
| course name | Display name | ☐ to capture with `tools/erp-probe` |
| grouping | Is the list grouped by semester? | ☐ to capture with `tools/erp-probe` |

If the courses are grouped by semester, use the group for `{semester}` from §3.2.

### 3.4 Attendance

`GET {ERP_API_URL}/api/student/getAttendanceData/{student_id}/{attendance_id}/{semester}`

| Field | Meaning | Captured |
| --- | --- | --- |
| course code | Matches `subjects.course_code` | ☐ to capture with `tools/erp-probe` |
| course name | Display name | ☐ to capture with `tools/erp-probe` |
| present | `P`: classes attended | ☐ to capture with `tools/erp-probe` |
| total | `T`: classes held | ☐ to capture with `tools/erp-probe` |

Use the exact field names once captured; anything else is a parse error (`ERP_SCHEMA_CHANGED`).

### 3.5 Calendar month (the calendar source)

`GET {ERP_API_URL}/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile?student_id={student_id}&year={YYYY}&month={M}`

One month per call: class blocks and holidays. A sync fetches every month from today to the semester end.

| Field | Captured |
| --- | --- |
| Month format (`10` or `010`?) | ☐ to capture with `tools/erp-probe` |
| Class blocks: date, start time, end time, course code or name | ☐ to capture with `tools/erp-probe` |
| Holidays: date, name | ☐ to capture with `tools/erp-probe` |
| Time zone of times (assumed IST) | ☐ to capture with `tools/erp-probe` |
| Semester start and end dates (in this response, §3.2, or elsewhere?) | ☐ to capture with `tools/erp-probe` |

How labs appear (one block or several) must be checked against BR-07 with a real lab day.

### 3.6 Timetable day (comparison only)

`GET {ERP_API_URL}/api/academic/timetable/{student_id}?date={YYYY-MM-DD}`

One day's classes. The sync uses §3.5 instead; this endpoint is probed only to cross-check one day against the month view. Field names: ☐ to capture with `tools/erp-probe`.

## 4. Open questions

All of these are to capture with `tools/erp-probe`:

1. The login request body, and the token and user ID field names in the response (§3.1).
2. The auth header on data calls: expected `Authorization: Bearer {token}` (§2).
3. Whether the auid is the login username (§3.2).
4. Which student-details field is `{attendance_id}`, and the `{student_id}` and `{semester}` field names (§3.2).
5. Response field names and nesting for courses, attendance, calendar month and timetable day (§3.3–§3.6).
6. Where the semester start and end dates come from (§3.5).
7. Token lifetime (P1-06).

## 5. Fixtures

Stored in `tools/mock-erp/fixtures/`, one folder per scenario, one JSON file per endpoint: `authenticate.json`, `student-details.json`, `courses.json`, `attendance.json`, `calendar-month-{YYYY-MM}.json`, `timetable-day.json`.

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

**Sanitizing rules:**
- Replace names with "Student One" and so on.
- Replace auids and roll numbers with `TEST0001`.
- Replace numeric IDs (`user_id`, `student_id`, `attendance_id`) with small fake numbers.
- Drop every student-details field we don't read.
- Keep every remaining field name, type and nesting exactly.
- Review each file by hand and run gitleaks before committing.

## 6. Change log

| Date | Change | Detected by |
| --- | --- | --- |
| 3 Oct 2026 | ERP updated: separate login and data hosts, new call chain (login → student details by auid → data calls); pre-update endpoints removed | Owner, browser network tab |

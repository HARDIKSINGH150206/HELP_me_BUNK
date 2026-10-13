# ERP Contract

The Acharya ERP has no public API. This document records what the system relies on, so parsers, fixtures and the mock ERP stay in sync. **No real values in this file**: no tokens, roll numbers, names or IDs. Values in `{braces}` are placeholders.

**Status (3 Oct 2026):**
- **Source.** The endpoints below were seen in the browser on the updated ERP, using the owner's own account. Field names and types come from probe runs 1 and 2 (`tools/erp-probe`, structure only).
- **Login (closes D-07).** A plain password login with no CAPTCHA, no OTP and no device check, returning a Bearer token.
- **Semester dates.** Not available from the ERP; they come from the admin-entered academic terms (A-35).
- **Still open.** Every remaining ☐ is *to capture with `tools/erp-probe`* (P1-05).

## 1. Hosts

| Setting | Host | Used for |
| --- | --- | --- |
| `ERP_AUTH_URL` | `https://system-ap-south-1-lb.acerp.api.backend.acharyaerptech.in` | Login only (§3.1) |
| `ERP_API_URL` | `https://system-ap-south-1.student.api.backend.acharyaerptech.in` | Every data call (§3.2–§3.7) |

## 2. Rules for our client

- Honest `User-Agent: HELP-me-BUNK/<version> (+<contact URL>)`. No copied browser headers.
- 5 s connect timeout, 20 s read timeout, TLS verified.
- Data calls send the login token as `Authorization: Bearer {token}` (confirmed).
- Every response seen wraps its payload as `{ "data": …, "status": int, "success": bool }`.
- Only the endpoints below. Marks, fees and every other endpoint are **not used** (PRIV-01).
- **The auid is personal data.**
  - It is the student's roll number, and the login username works as the auid (probe run 2).
  - It is sent only as the query parameter of §3.2. It is never logged (logs carry path templates, never filled-in URLs) and never put in fixtures.
  - It is stored only as `erp_links.erp_username`.
- **Internal identifiers.** `{user_id}`, `{student_id}` and `{semester}` are internal identifiers (PRIV-01). They are stored in `erp_links` (A-33), never shown to anyone and never logged. Neither is the token.
- **Read only the fields marked "read".** Responses are full of personal data we never touch:
  - Student details: address, mobile, emails, parents' details, the USN and the auid itself.
  - Calendar: staff names and IDs.
  - We read **only** the fields marked "read" below, discard everything else as soon as the response is parsed, and never store, log, or put in a fixture or test any other field (PRIV-01).

## 3. Endpoints

**Call chain:**
1. Log in (§3.1) and get `{token}` and `{user_id}`.
2. Get the student details by auid (§3.2) and read `{student_id}` and `{semester}`. Both are stored in `erp_links` (A-33). Student details are fetched again only when a data call returns 404, or when a new semester begins.
3. Make the data calls: the attendance summary (§3.3) and the calendar months (§3.6). These can run in parallel.

### 3.1 Login

`POST {ERP_AUTH_URL}/api/authenticate`

Request body: JSON `{ "username": "{erp username}", "password": "{erp password}" }` (plain password).

| Field | Type | Use |
| --- | --- | --- |
| `data.token` | string | **Read**: sent as `Authorization: Bearer {token}` |
| `data.userId` | int | **Read**: stored as a string (`erp_links.erp_user_id`) |
| `data.userName`, `data.role`, `data.roleId`, `data.userType`, `data.isImpersonation`, `data.adpStatus`, `data.book_chapter_approver_designation` | various | Not read |

- Wrong credentials: HTTP 401 with body `{ "details": string, "message": string, "timestamp": string (ISO 8601) }`. Unlike the success responses, it has no `{data, status, success}` wrapper. **None of it is read:** the client branches on the status code alone (`ERP_AUTH_INVALID`, ARCHITECTURE §9), and the body is never logged or stored. The mock sends made-up values in this shape.
- Token lifetime: ☐ to measure with `tools/erp-probe --token-lifetime` (P1-06) → `ERP_TOKEN_TTL_SECONDS`.

### 3.2 Student details (by auid)

`GET {ERP_API_URL}/api/student/getStudentDetailsBasedOnAuidAndStrudentId?auid={auid}`

"Strudent" is the ERP's own spelling; use it as is.

| Field | Type | Use |
| --- | --- | --- |
| `data[].id` | int | **Read**: `{student_id}` |
| `data[].current_sem` | int | **Read**: `{semester}` |
| Every other field (about 60, including names, address, mobile, emails, parents' details, `usn`, `auid`, fee and program details) | various | **Not read**; personal data, discarded on parse |

`data` held exactly one element in probe run 2. If it ever holds zero or more than one, the sync fails with `ERP_DATA_INVALID` rather than guess.

### 3.3 Attendance summary (what the sync reads)

`GET {ERP_API_URL}/api/student/{student_id}/attendance/{semester}`

One call returns every subject for the semester.

| Field | Type | Use |
| --- | --- | --- |
| `data.details[].course_code` | string | **Read**: matches `subjects.course_code` (trimmed) |
| `data.details[].course_name` | string | **Read**: display name |
| `data.details[].present` | int | **Read**: `P`, classes attended |
| `data.details[].total` | int | **Read**: `T`, classes held |
| `data.details[].course_id` | int | Not read in MVP |
| `data.details[].course_short_name` | string | Not read in MVP |
| `data.details[].is_university_course` | int (`0`/`1`) | Not read until D-08 is answered |
| `data.details[].percentage` | int (rounded) | **Ignored**: we compute our own (BR-03) |
| `data.overall_percentage` | float | **Ignored**: we compute our own (BR-01) |

- Use the exact field names and types above; anything else is a parse error (`ERP_SCHEMA_CHANGED`).
- **D-08:** until the college answers, every subject is judged against the target, including those with `is_university_course = 0`.

### 3.4 Courses (not called by the sync)

`GET {ERP_API_URL}/api/academic/students/{student_id}/courses`

The subject list comes from §3.3, and calendar entries match subjects by `course_code` (§3.6), so the sync does not need this endpoint. It is recorded for reference and used by the probe's `--token-lifetime`.

| Field | Type |
| --- | --- |
| `data.courses` | object keyed by semester (`"1"` … `"5"`), each a list of 2–11 courses |
| `data.courses[{semester}][].course_code`, `course_name`, `course_short_name` | string |
| `data.courses[{semester}][].course_id`, `ac_year_id`, `year_sem` | int |
| `data.courses[{semester}][].batch_id`, `batch_assignment_id`, `section_id`, `section_assignment_id`, `course_assignment_id` | int or null |
| `data.courses[{semester}][].batch_name`, `section_name`, `type`, `course_category_code`, `course_category_name`, `course_assignment_coursecode`, `total_credit` | string or null |
| `data.year_sems` | list of int |
| `data.program_type` | string |

### 3.5 Per-course class history (not used in MVP)

`GET {ERP_API_URL}/api/student/getAttendanceData/{student_id}/{course_id}/{semester}`

Documented only; neither the sync nor the probe calls it.

| Field | Meaning |
| --- | --- |
| `data.attendanceDetails[].date_of_class` | Date of the class |
| `data.attendanceDetails[].time_slot` | Time slot |
| `data.attendanceDetails[].present_status` | Attended or not |
| `data.attendanceDetails[].teaching_mode` | Teaching mode |

### 3.6 Calendar month (the calendar source)

`GET {ERP_API_URL}/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile?student_id={student_id}&year={YYYY}&month={M}`

One month per call (`month` without a leading zero).

**What is published ahead (probe run 3):**
- **Classes are published weekly:** the current week, sometimes the next. Future months had **no** class entries; the next three months returned 0, 0 and 0 class entries.
- **Holidays are published ahead:** those same months returned 5, 2 and 0 holiday entries.
- So remaining classes are estimated from the weekly pattern (D-10, SRS BR-08). ARCHITECTURE §8.2 step 4 says which months a sync fetches.

**Shape:**
- `data` is an array with one element per day of the month: index `i` is day `i + 1`. October gave 31 elements in probe run 2.
- Each day is an array of 0–6 entries, and each entry is either a class or a holiday.

**Classifying entries:** an entry is a **holiday** if it has a non-null `holiday_name`; otherwise it is a **class** (so a class entry that ever carries `holiday_name: null` stays a class). In probe run 2, class entries had no holiday fields at all.

| Class entry field | Type | Use |
| --- | --- | --- |
| `course_code` | string | **Read**: match to `subjects.course_code` after trimming whitespace (the ERP sends trailing spaces such as `"BCS501 "`) |
| `date_of_class` | string `YYYY-MM-DD` | **Read**: day of the class |
| `start_time`, `end_time` | string `HH:MM` | **Read**: no time zone in the value; taken as IST |
| `time_table_id` | int | **Read**: see the counting rule below |
| `active` | bool | **Read**: only `true` counts |
| `course_id`, `course_name`, `course_short_name`, `course_assignment_coursecode`, `batch_name`, `section_name`, `roomcode`, `is_online`, `interval_type_*`, `timeSlots`, `selected_date`, `student_id` | various | Not read |
| `present_status` (bool or null), `attendance_status` (int or null) | | Not read: `P` and `T` come only from §3.3 (BR-13) |
| `employee_name`, `emp_ids` | string | **Not read**: staff personal data |

| Holiday entry field | Type | Use |
| --- | --- | --- |
| `holiday_name` | string | **Read**: stored in `holidays.name` |
| (day index) | | **Read**: the holiday's date is the day the entry appears under |
| `from_date` | string (date-time) | Not read: time zone unknown, so the day index is used instead |
| `concat_holiday_name`, `holiday_description`, `holiday_calendar_id`, `leave_id`, `leave_type`, `leave_type_short`, `days_count`, `dept_id`, `job_type_id`, `school_*` | various | Not read |

**Counting rule (BR-07):**
- Count only class entries with `active = true`.
- One class is one distinct (`time_table_id`, `date_of_class`) pair. Duplicate entries for the same pair count once.
- Classes whose trimmed `course_code` matches no subject are stored with `subject_id = null` and excluded from projections (SRS 6.3 rule 5).

### 3.7 Timetable day (not used in MVP)

`GET {ERP_API_URL}/api/academic/timetable/{student_id}?date={YYYY-MM-DD}`

One day's classes, redundant with §3.6. It returned an empty `data` array for the day probed. Not used in MVP.

### 3.8 Semester dates: not from the ERP

No ERP response contains semester start or end dates. They come from the college's official academic calendar, entered by the admin once per semester as `academic_terms` and `term_holidays` (A-35, ARCHITECTURE §6, SRS OPS-05…OPS-07).

## 4. Open questions

1. ~~Login: the wrong-credentials status and body (§3.1).~~ Answered 13 Oct 2026: 401 `{details, message, timestamp}` (§3.1).
2. Token lifetime (P1-06).
3. **D-08:** does `is_university_course = 0` mean the subject is exempt from the 75% rule? Ask the college (P1-08). Until then, treat all subjects the same.
4. Calendar month (§3.6):
   - Does a multi-day holiday appear under every day it covers? (`days_count` was null in probe run 2.)
   - Does a student's calendar contain only their own batch's lab entries?
5. Courses are keyed `"1"` … `"5"`; check how a new semester appears there once one starts (A-33 refetch).

## 5. Fixtures

Stored in `tools/mock-erp/fixtures/`, one folder per scenario, one JSON file per endpoint:
- `authenticate.json`
- `student-details.json`
- `attendance-summary.json`
- `calendar-month-{YYYY-MM}.json`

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

**How they are made (A-43):**
- `tools/mock-erp/fixtures/generate.py` writes every file; `generate.py --check` fails if a committed file differs.
- All values are made up from this contract. No fixture is copied or edited from a real response.
- The fake semester started 1 Sep 2026 and "today" is Mon 5 Oct 2026. Classes are published up to Sat 10 Oct; later months hold holidays only (§3.6). Each subject's `total` equals its active class blocks before today, except in `invalid-data`.
- Assumption until §4 question 4 is answered: a multi-day holiday is listed under every day it covers.

**Sanitizing rules:**
- Keep only the fields marked **read** above, plus the `data`/`status`/`success` wrapper. Drop everything else; personal data never appears in a fixture, even sanitized.
- Replace auids and roll numbers with `TEST0001`.
- Replace numeric IDs (`userId`, `id`, `time_table_id`) with small fake numbers.
- Keep course codes in the ERP's format, including a trailing space on at least one, so trimming is tested.
- Keep every remaining field name, type and nesting exactly.
- Review each file by hand and run gitleaks before committing.

### Mock ERP (`tools/mock-erp`, P4-01, A-44)

- Serves these fixtures on the §3.1–§3.3 and §3.6 paths, for both hosts. Login works with any username and the password `mock-password`. Data calls need the Bearer token from that login.
- **Scenario per username:** `POST /__admin/users {"TEST0002": "below-75"}`. Other usernames get the default (`normal`), which can be changed with `POST /__admin/config {"default_scenario": …}`.
- **Faults:** `POST /__admin/config {"fault": {"kind": "status"|"slow", "status": 503, "delay_s": 2, "target": "all"|"auth"|"data"|<route>, "times": 3}}`. `times` limits the fault to the next N matching requests. A 429 carries `Retry-After: 30`. A changed shape is the `changed-shape` scenario; instant token expiry is `token_ttl_s: 0`. `POST /__admin/expire-tokens` ends every token (expiry mid-sync).
- `GET /__admin/stats` gives requests per route and status, plus in-flight and max concurrent requests (SYNC-07, PERF-04). `POST /__admin/reset` restores the defaults.
- A month with no fixture returns one empty list per day. A data call for another `student_id` or `semester` returns 404, and an `auid` other than the login username returns `data: []`.
- A wrong password gets 401 `{details, message, timestamp}` with made-up string values (§3.1). Every other error, including a data-call 401, is the wrapper with `data: null`, because those bodies are not captured; the client branches on the status code only.

## 6. Change log

| Date | Change | Detected by |
| --- | --- | --- |
| 3 Oct 2026 | ERP updated: separate login and data hosts, new call chain (login → student details by auid → data calls); pre-update endpoints removed | Owner, browser network tab |
| 3 Oct 2026 | Login and student-details fields recorded; Bearer auth and plain password login confirmed | Probe run 1 + browser |
| 3 Oct 2026 | No separate attendance ID: the middle number in `getAttendanceData` is a `course_id`. Attendance summary endpoint added as the sync source; courses fields recorded | Owner, browser |
| 3 Oct 2026 | Calendar month shape, class/holiday classification and counting rule recorded; timetable-day not used; semester dates not available from the ERP | Owner, browser |
| 3 Oct 2026 | Classes are published weekly (current week, sometimes next); future months contain holidays only (next three months: 0/5, 0/2, 0/0 class/holiday entries) | Probe run 3 (`--future-months 3`) |
| 3 Oct 2026 | Field types for login, student details, attendance summary, courses and calendar month; calendar index = day − 1; holiday date from the day index; auid = login username | Probe run 2 |
| 13 Oct 2026 | Wrong-credentials response recorded: 401 with body `{details, message, timestamp}` (strings, ISO timestamp), no data wrapper | Owner, browser network tab |

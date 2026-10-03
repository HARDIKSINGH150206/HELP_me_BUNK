# ERP Contract

The Acharya ERP has no public API. This document records what the system relies on, so parsers, fixtures and the mock ERP stay in sync. **No real values in this file**: no tokens, roll numbers, names or IDs. Values in `{braces}` are placeholders.

**Status (3 Oct 2026):**
- **Source.** The endpoints below were seen in the browser's network tab on the updated ERP, using the owner's own account. Responses are JSON and send `Access-Control-Allow-Origin: *`.
- **Login (closes D-07).** Probe run 1 confirmed a plain password login with no CAPTCHA, no OTP and no device check, and a Bearer token.
- **Fields.** The student-details, courses, attendance and calendar month fields are recorded below. Semester dates are not available from the ERP (§3.8).
- **Still open.** Every remaining ☐ is *to capture with `tools/erp-probe`* (P1-05).

## 1. Hosts

| Setting | Host | Used for |
| --- | --- | --- |
| `ERP_AUTH_URL` | `https://system-ap-south-1-lb.acerp.api.backend.acharyaerptech.in` | Login only (§3.1) |
| `ERP_API_URL` | `https://system-ap-south-1.student.api.backend.acharyaerptech.in` | Every data call (§3.2–§3.6) |

## 2. Rules for our client

- Honest `User-Agent: HELP-me-BUNK/<version> (+<contact URL>)`. No copied browser headers.
- 5 s connect timeout, 20 s read timeout, TLS verified.
- Data calls send the login token as `Authorization: Bearer {token}` (confirmed, probe run 1).
- Only the endpoints below. Marks, fees and every other endpoint are **not used** (PRIV-01).
- **The auid is personal data.**
  - It is the student's roll number, sent only as the query parameter of §3.2.
  - It is never logged: logs carry path templates, never filled-in URLs. It is never put in fixtures.
  - It is never stored anywhere except `erp_links.erp_username`, and only if it turns out to be the login username (☐ to confirm).
- **Internal identifiers.** `{user_id}`, `{student_id}` and `{semester}` are internal identifiers (PRIV-01). They are stored in `erp_links` (A-33), but never shown to anyone and never logged. Neither is the token.
- **Student details: read two fields only.**
  - The §3.2 response contains a lot of personal data: address, mobile number, parents' details and more.
  - We read **only** `data[].id` and `data[].current_sem`, and discard everything else as soon as the response is parsed.
  - No other field is ever stored, logged, put in a fixture or kept in a test (PRIV-01).
- **Login response: read two fields only.** We read only `data.token` and `data.userId`. `data.userName`, `data.role` and `data.userType` are not read, stored or logged; `data.userName` may hold the roll number.

## 3. Endpoints

**Call chain:**
1. Log in (§3.1) and get `{token}` and `{user_id}`.
2. Get the student details by auid (§3.2) and read `{student_id}` and `{semester}`. Both are stored in `erp_links` (A-33). Student details are fetched again only when a data call returns 404, or when a new semester begins.
3. Make the data calls: attendance summary (§3.3), courses (§3.4) and calendar months (§3.6). These can run in parallel.

### 3.1 Login

`POST {ERP_AUTH_URL}/api/authenticate`

| Item | Value | Captured |
| --- | --- | --- |
| Request body | JSON `{ "username": "{erp username}", "password": "{erp password}" }` | ✓ plain password, no CAPTCHA or OTP (probe run 1) |
| Token field | `data.token`, sent as `Authorization: Bearer {token}` | ✓ (probe run 1) |
| User ID field (`{user_id}`) | `data.userId`; stored as a string | ✓ (probe run 1); JSON type ☐ |
| Other fields | `data.userName`, `data.role`, `data.userType` | ✓ present; **not read** |
| Wrong credentials | status 401 (expected), body shape | ☐ to capture with `tools/erp-probe` |
| Token lifetime | minutes → `ERP_TOKEN_TTL_SECONDS` (P1-06) | ☐ to measure with `tools/erp-probe --token-lifetime` |

### 3.2 Student details (by auid)

`GET {ERP_API_URL}/api/student/getStudentDetailsBasedOnAuidAndStrudentId?auid={auid}`

"Strudent" is the ERP's own spelling; use it as is.

| Value | Field | Captured |
| --- | --- | --- |
| `{auid}` | Query parameter: the roll number, probably the login username | ☐ to confirm with `tools/erp-probe` |
| `{student_id}` | `data[].id` | ✓ (browser) |
| `{semester}` | `data[].current_sem` | ✓ (probe run 1, browser); type (number or label) ☐ |

- `data` is an array. Which element to use if it ever holds more than one: ☐ to capture with `tools/erp-probe`.
- Everything else in this response is personal data and is discarded (§2).

### 3.3 Attendance summary (what the sync reads)

`GET {ERP_API_URL}/api/student/{student_id}/attendance/{semester}`

One call returns every subject for the semester.

| Field | Meaning | Read? |
| --- | --- | --- |
| `data.details[].course_code` | Matches `subjects.course_code` | ✓ read |
| `data.details[].course_name` | Display name | ✓ read |
| `data.details[].present` | `P`: classes attended | ✓ read |
| `data.details[].total` | `T`: classes held | ✓ read |
| `data.details[].course_id` | ERP course ID (links to §3.4, §3.5) | Not read in MVP |
| `data.details[].course_short_name` | ERP's short name | Not read in MVP |
| `data.details[].is_university_course` | `0` or `1`; meaning unknown (D-08) | Not read until D-08 is answered |
| `data.details[].percentage` | ERP's own percentage | **Ignored**: we compute our own (BR-03) |
| `data.overall_percentage` | float | **Ignored**: we compute our own (BR-01) |

- JSON types of every field above: ☐ to record from the probe run 2 output (not yet pasted).
- Use the exact field names above; anything else is a parse error (`ERP_SCHEMA_CHANGED`).
- **D-08:** until the college answers, every subject is judged against the target, including those with `is_university_course = 0`.

### 3.4 Courses

`GET {ERP_API_URL}/api/academic/students/{student_id}/courses`

| Field | Meaning |
| --- | --- |
| `data.courses` | Object keyed by semester (`"1"` … `"5"`); each value is a list of courses |
| `data.courses[{semester}][].course_code` | Course code |
| `data.courses[{semester}][].course_id` | ERP course ID |
| `data.courses[{semester}][].course_name` | Course name |
| `data.courses[{semester}][].type` | Course type (values ☐) |
| `data.courses[{semester}][].section_id` | Section |
| `data.courses[{semester}][].batch_id`, `batch_name` | Batch; labs can be batch-level |
| `data.courses[{semester}][].ac_year_id` | Academic year |
| `data.year_sems` | List of semesters |

- Use `data.courses[{semester}]` with `{semester}` from §3.2.
- The subject list itself comes from §3.3. Whether courses is needed at all depends on how calendar blocks are matched to subjects (for example, by `course_id` or by batch for labs): ☐ decide once the §3.6 fields are known.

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

One month per call. A sync fetches every month from today to the semester end (the end date comes from `academic_terms`, D-09).

**Shape (probe run 2):**
- `data` is an array of days; the index is the day of the month.
- Each day is an array of entries, and an entry is either a class or a holiday.
- Use each entry's own date field (`date_of_class`, `from_date`), not the array index.
- Whether index 0 is unused: ☐ to confirm.

**Classifying entries:** an entry is a **holiday** if `holiday_name` is present (not null); otherwise it is a **class**.

| Class entry field | Use |
| --- | --- |
| `course_code` | Match to `subjects.course_code` **after trimming whitespace**; the ERP sends trailing spaces such as `"BCS501 "` |
| `course_id` | ERP course ID; not used for matching |
| `date_of_class` | Day of the class (IST) |
| `start_time`, `end_time` | Class start and end (time zone assumed IST ☐) |
| `time_table_id` | Identifies the timetable slot; see the counting rule below |
| `active` | Only `active = true` entries count |
| `batch_name`, `section_name` | Batch and section (labs can be per batch); not read in MVP |
| `present_status` | Not read: `P` and `T` come only from the attendance summary (BR-13) |

| Holiday entry field | Use |
| --- | --- |
| `holiday_name` | Holiday name, stored in `holidays.name` |
| `from_date` | Holiday date |
| `holiday_description`, `leave_type` | Not read |

**Counting rule (BR-07):**
- Count only class entries with `active = true`.
- One class is one distinct (`time_table_id`, date) pair. Duplicate entries for the same pair count once.
- Classes whose trimmed `course_code` matches no subject are stored with `subject_id = null` and excluded from projections (SRS 6.3 rule 5).

Still to confirm (☐): the field types; whether holidays span several days (only `from_date` was seen); and whether a student's calendar already contains only their own batch's lab entries.

### 3.7 Timetable day (not used in MVP)

`GET {ERP_API_URL}/api/academic/timetable/{student_id}?date={YYYY-MM-DD}`

One day's classes. Redundant with §3.6, so it is not used in MVP.

### 3.8 Semester dates: not available from the ERP

No ERP response seen so far contains the semester start or end date: not student details, attendance, courses or the calendar. Until a source is found, the dates come from an admin setting (D-09, `academic_terms` in ARCHITECTURE §6).

## 4. Open questions

1. Login: the wrong-credentials status and body, and the JSON type of `data.userId` (§3.1).
2. Whether the auid is the login username (§3.2).
3. The type of `current_sem`, and what to do if `data` holds more than one element (§3.2).
4. The JSON types of the attendance summary fields (§3.3), from the probe run 2 output.
5. **D-08:** does `is_university_course = 0` mean the subject is exempt from the 75% rule? Ask the college (P1-08). Until then, treat all subjects the same.
6. Calendar month (§3.6):
   - field types and the time zone;
   - whether index 0 is unused;
   - whether holidays can span several days;
   - whether lab entries are already limited to the student's own batch.
7. Token lifetime (P1-06).
8. ~~Where the semester dates come from~~: not available from the ERP (§3.8). Admin setting proposed in D-09.

## 5. Fixtures

Stored in `tools/mock-erp/fixtures/`, one folder per scenario, one JSON file per endpoint:
- `authenticate.json`
- `student-details.json`
- `attendance-summary.json`
- `courses.json`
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

**Sanitizing rules:**
- Replace names with "Student One" and so on.
- Replace auids and roll numbers with `TEST0001`.
- Replace numeric IDs (`user_id`, `student_id`, `course_id`, `section_id`, `batch_id`, `ac_year_id`) with small fake numbers.
- Drop every student-details field except `id` and `current_sem`, and every login field except `token` and `userId`. Personal data (addresses, phone numbers, parents' details) must never appear in a fixture, even sanitized.
- Keep every remaining field name, type and nesting exactly.
- Review each file by hand and run gitleaks before committing.

## 6. Change log

| Date | Change | Detected by |
| --- | --- | --- |
| 3 Oct 2026 | ERP updated: separate login and data hosts, new call chain (login → student details by auid → data calls); pre-update endpoints removed | Owner, browser network tab |
| 3 Oct 2026 | Login and student-details fields recorded; Bearer auth and plain password login confirmed | Probe run 1 + browser |
| 3 Oct 2026 | No separate attendance ID: the middle number in `getAttendanceData` is a `course_id`. Attendance summary endpoint added as the sync source; courses fields recorded; per-course history documented (not used) | Owner, browser |
| 3 Oct 2026 | Calendar month shape, class/holiday classification and counting rule recorded; timetable-day not used; semester dates not available from the ERP | Probe run 2 + browser |

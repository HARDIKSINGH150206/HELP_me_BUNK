// The API, mocked in the browser for the axe pass. Invented sample data only.
import type { Page, Route } from "@playwright/test";

export const OS = "00000000-0000-0000-0000-000000000001";
const DS = "00000000-0000-0000-0000-000000000002";
const TODAY = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
const NOW = new Date().toISOString();

const ME = {
  username: "student_1",
  email: "s1@example.test",
  target_pct: 75,
  is_admin: true,
  created_at: NOW,
  telegram: { active: true, alerts_on: true, briefing_on: false },
};

const SUBJECTS = [
  {
    subject_id: OS,
    course_code: "CS501",
    name: "Operating Systems",
    present: 26,
    total: 35,
    percent: "74.3%",
    percent_tenths: 743,
    status: "BELOW",
    can_skip_now: 0,
    must_attend: 1,
  },
  {
    subject_id: DS,
    course_code: "CS502",
    name: "Database Systems",
    present: 32,
    total: 39,
    percent: "82.1%",
    percent_tenths: 821,
    status: "OK",
    can_skip_now: 3,
    must_attend: 0,
  },
];

const RESULT = {
  subject_id: OS,
  course_code: "CS501",
  name: "Operating Systems",
  classes_missed: 2,
  before_percent: "74.3%",
  before_tenths: 743,
  after_percent: "70.3%",
  after_tenths: 703,
  present_after: 26,
  total_after: 37,
  status_after: "BELOW",
  can_skip_after: 0,
  must_attend_after: 7,
  recovery_possible: true,
  estimated: true,
};

type Body = object | null;

export interface MockOptions {
  signedIn?: boolean;
  linked?: boolean;
  stale?: boolean;
  sessionExpired?: boolean;
}

export async function mockApi(page: Page, opts: MockOptions = {}): Promise<void> {
  const { signedIn = true, linked = true, stale = false, sessionExpired = false } = opts;
  const routes: Record<string, () => [number, Body]> = {
    "GET /api/v1/health": () => [200, { status: "ok" }],
    "GET /api/v1/me": () =>
      signedIn ? [200, ME] : [401, { error: { code: "AUTH_REQUIRED", message: "Please log in." } }],
    "GET /api/v1/erp/link": () => [
      200,
      {
        linked,
        status: linked ? "active" : null,
        last_synced_at: linked ? NOW : null,
        credential_mode: "token_only",
        session_expired: sessionExpired,
        pending_job_id: null,
      },
    ],
    "GET /api/v1/attendance": () => [
      200,
      {
        target_pct: 75,
        synced_at: NOW,
        stale,
        overall_percent: "77.9%",
        overall_tenths: 779,
        syncing_job_id: null,
        subjects: SUBJECTS,
      },
    ],
    "GET /api/v1/calendar/today": () => [
      200,
      {
        day: TODAY,
        holiday: null,
        classes: [
          {
            starts_at: `${TODAY}T09:00:00+05:30`,
            ends_at: `${TODAY}T10:00:00+05:30`,
            course_code: "CS501",
            subject_id: OS,
            name: "Operating Systems",
            safe_to_skip: false,
            subject_status: "BELOW",
          },
          {
            starts_at: `${TODAY}T11:00:00+05:30`,
            ends_at: `${TODAY}T12:00:00+05:30`,
            course_code: "CS502",
            subject_id: DS,
            name: "Database Systems",
            safe_to_skip: true,
            subject_status: "OK",
          },
        ],
      },
    ],
    "GET /api/v1/calendar": () => [200, { from: TODAY, to: TODAY, classes: [], holidays: [] }],
    "GET /api/v1/attendance/semester": () => [
      200,
      {
        projection_status: "ESTIMATED",
        semester_end: "2027-05-14",
        subjects: [
          {
            subject_id: OS,
            course_code: "CS501",
            name: "Operating Systems",
            remaining: 12,
            skips_left_semester: 2,
            schedule_unknown: false,
            estimated: true,
          },
        ],
      },
    ],
    "GET /api/v1/attendance/history": () => [
      200,
      {
        since: TODAY,
        days: [780, 760, 743].map((t, i) => ({
          day: `2026-10-0${String(i + 1)}`,
          overall_tenths: t,
          subjects: [{ course_code: "CS501", present: 26, total: 35, percent_tenths: t }],
        })),
      },
    ],
    "POST /api/v1/attendance/simulate": () => [
      200,
      {
        projection_status: "ESTIMATED",
        semester_end: "2027-05-14",
        target_pct: 75,
        summary: { stay_ok: 1, total_affected: 2 },
        unaffected: [],
        results: [RESULT],
      },
    ],
    "GET /api/v1/admin/health": () => [
      200,
      {
        queue_depth: { erp: 3, default: 1, cron: 0 },
        succeeded_last_hour: 39,
        failed_last_hour: 1,
        success_rate_tenths: 975,
        failures_by_code: { ERP_UNAVAILABLE: 1 },
        sync_p95_ms: 4200,
        circuit: "closed",
        last_schema_changed_at: null,
        linked_users: 42,
        invalid_links: 2,
        unmatched_blocks: 0,
      },
    ],
    "GET /api/v1/admin/terms": () => [
      200,
      [
        {
          id: "0192f000-0000-7000-8000-0000000000aa",
          semester_no: 5,
          starts_on: "2026-08-01",
          ends_on: "2026-12-15",
          notes: null,
          is_current: true,
          holidays: [],
        },
      ],
    ],
  };
  await page.route("**/api/v1/**", async (route: Route) => {
    const request = route.request();
    const key = `${request.method()} ${new URL(request.url()).pathname}`;
    const handler = routes[key];
    const [status, body] = handler
      ? handler()
      : [404, { error: { code: "NOT_FOUND", message: "Not found." } }];
    await route.fulfill({ status, json: body });
  });
}

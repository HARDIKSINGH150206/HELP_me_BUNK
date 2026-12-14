// Invented sample data for the dashboard and subject pages, shaped like the API's.
import type { Attendance } from "@/api/types";

import { type Handler, ME } from "../fakeApi";

export const OS = "00000000-0000-0000-0000-000000000001";
export const DS = "00000000-0000-0000-0000-000000000002";
export const JOB = "0192f000-0000-7000-8000-000000000009";

export const ATTENDANCE: Attendance = {
  target_pct: 75,
  synced_at: "2026-10-05T08:30:00+05:30",
  stale: false,
  overall_percent: "77.9%",
  overall_tenths: 779,
  syncing_job_id: null,
  subjects: [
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
  ],
};

export const TODAY = { day: "2026-10-05", holiday: null, classes: [] };

export function link(extra: object = {}) {
  return () =>
    Response.json({
      linked: true,
      status: "active",
      last_synced_at: ATTENDANCE.synced_at,
      credential_mode: "token_only",
      session_expired: false,
      pending_job_id: null,
      ...extra,
    });
}

export function job(status: string, error_code: string | null = null): Handler {
  return () =>
    Response.json({
      job_id: JOB,
      kind: "sync",
      status,
      error_code,
      created_at: "2026-10-05T09:30:00+05:30",
      started_at: null,
      finished_at: null,
    });
}

export function routes(
  overrides: Record<string, Handler> = {},
): Record<string, Handler> {
  return {
    "GET /api/v1/me": () => Response.json(ME),
    "GET /api/v1/erp/link": link(),
    "GET /api/v1/attendance": () => Response.json(ATTENDANCE),
    "GET /api/v1/calendar/today": () => Response.json(TODAY),
    ...overrides,
  };
}

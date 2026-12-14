// Invented sample data, shaped like the API's responses.
import type { Simulated, Subject, Today } from "@/api/types";

export const SUBJECT: Subject = {
  subject_id: "00000000-0000-0000-0000-000000000001",
  course_code: "CS501",
  name: "Operating Systems",
  present: 26,
  total: 35,
  percent: "74.3%",
  percent_tenths: 743,
  status: "BELOW",
  can_skip_now: 0,
  must_attend: 1,
};

export const TODAY: Today = {
  day: "2026-10-05",
  holiday: null,
  classes: [
    {
      starts_at: "2026-10-05T09:00:00+05:30",
      ends_at: "2026-10-05T10:00:00+05:30",
      course_code: "CS501",
      subject_id: SUBJECT.subject_id,
      name: "Operating Systems",
      safe_to_skip: false,
      subject_status: "BELOW",
    },
    {
      starts_at: "2026-10-05T11:00:00+05:30",
      ends_at: "2026-10-05T12:00:00+05:30",
      course_code: "CS502",
      subject_id: "00000000-0000-0000-0000-000000000002",
      name: "Database Systems",
      safe_to_skip: true,
      subject_status: "OK",
    },
  ],
};

export const RESULT: Simulated = {
  subject_id: SUBJECT.subject_id,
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

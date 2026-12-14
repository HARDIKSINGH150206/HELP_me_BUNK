import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { addDays, todayIst } from "@/lib/format";

import { fakeApi, type Handler } from "./fakeApi";
import { ATTENDANCE, routes } from "./fixtures/attendance";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const OS = "00000000-0000-0000-0000-000000000001";

function semester(
  remaining: number | null,
  status = "ESTIMATED",
  skips: number | string = 2,
) {
  return () =>
    Response.json({
      projection_status: status,
      semester_end: "2026-12-15",
      subjects:
        status === "ESTIMATED"
          ? [
              {
                subject_id: OS,
                course_code: "CS501",
                name: "Operating Systems",
                remaining,
                skips_left_semester: remaining === null ? null : skips,
                schedule_unknown: remaining === null,
                estimated: true,
              },
            ]
          : [],
    });
}

const simulate: Handler = (body) => {
  const count = (body as { count: number }).count;
  return Response.json({
    projection_status: "ESTIMATED",
    semester_end: "2026-12-15",
    target_pct: 75,
    summary: { stay_ok: 0, total_affected: 1 },
    unaffected: [],
    results: [
      {
        subject_id: OS,
        course_code: "CS501",
        name: "Operating Systems",
        classes_missed: count,
        before_percent: "74.3%",
        before_tenths: 743,
        after_percent: count === 1 ? "72.2%" : "70.3%",
        after_tenths: count === 1 ? 722 : 703,
        present_after: 26,
        total_after: 35 + count,
        status_after: "BELOW",
        can_skip_after: 0,
        must_attend_after: count === 1 ? 4 : 7,
        recovery_possible: true,
        estimated: true,
      },
    ],
  });
};

function detail(extra: Record<string, Handler> = {}): Record<string, Handler> {
  const from = todayIst();
  return routes({
    "GET /api/v1/attendance/semester": semester(12),
    "POST /api/v1/attendance/simulate": simulate,
    "GET /api/v1/attendance/history": () =>
      Response.json({
        since: "2026-08-01",
        days: [780, 760, 743].map((t, i) => ({
          day: `2026-10-0${String(i + 1)}`,
          overall_tenths: t,
          subjects: [
            { course_code: "CS501", present: 26, total: 35, percent_tenths: t },
          ],
        })),
      }),
    [`GET /api/v1/calendar`]: () =>
      Response.json({
        from,
        to: addDays(from, 6),
        holidays: [],
        classes: [
          {
            starts_at: `${addDays(from, 2)}T09:00:00+05:30`,
            ends_at: `${addDays(from, 2)}T10:00:00+05:30`,
            course_code: "CS501",
            subject_id: OS,
            name: "Operating Systems",
          },
        ],
      }),
    ...extra,
  });
}

describe("subject detail (UI-UX §4.5)", () => {
  it("shows the numbers, the semester outlook, upcoming classes and history", async () => {
    fakeApi(detail());
    renderAt(`/subjects/${OS}`);
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Operating Systems",
      }),
    ).toBeTruthy();
    expect(screen.getByText("74.3%")).toBeTruthy();
    expect(screen.getByText("26 of 35 attended")).toBeTruthy();
    expect(screen.getByText("Attend 1 more to get back to 75%")).toBeTruthy();
    expect(
      await screen.findByText(
        "About 12 classes left · you can skip about 2 more",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText("Estimated from your weekly timetable"),
    ).toBeTruthy();
    expect(await screen.findByText(/· 09:00$/)).toBeTruthy();
    expect(
      await screen.findByRole("img", {
        name: "Attendance from 78.0% to 74.3%, target 75%",
      }),
    ).toBeTruthy();
    expect(document.title).toBe("Operating Systems · HELP-me-BUNK");
  });

  it("simulates skips through the API", async () => {
    const calls = fakeApi(detail());
    renderAt(`/subjects/${OS}`);
    expect(
      await screen.findByText("After: 72.2% · BELOW · attend 4 to recover"),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Increase Skip next" }));
    expect(
      await screen.findByText("After: 70.3% · BELOW · attend 7 to recover"),
    ).toBeTruthy();
    const bodies = calls
      .filter((c) => c.route.endsWith("/simulate"))
      .map((c) => c.body);
    expect(bodies).toContainEqual({ subject_id: OS, count: 2 });
  });

  it("caps the stepper at the classes left and hides it at none (BR-10)", async () => {
    fakeApi(detail({ "GET /api/v1/attendance/semester": semester(3) }));
    renderAt(`/subjects/${OS}`);
    const input = await screen.findByLabelText<HTMLInputElement>("Skip next");
    expect(input.max).toBe("3");
    cleanup();
    fakeApi(
      detail({
        "GET /api/v1/attendance/semester": semester(0, "ESTIMATED", 0),
      }),
    );
    renderAt(`/subjects/${OS}`);
    await screen.findByText(/classes left/);
    expect(screen.queryByLabelText("Skip next")).toBeNull();
  });

  it("explains a missing projection", async () => {
    fakeApi(
      detail({
        "GET /api/v1/attendance/semester": semester(null, "TERM_NOT_SET"),
      }),
    );
    renderAt(`/subjects/${OS}`);
    expect(await screen.findByText("Semester dates not set yet.")).toBeTruthy();
  });

  it("says when recovery isn't possible", async () => {
    fakeApi(
      detail({
        "GET /api/v1/attendance/semester": semester(
          5,
          "ESTIMATED",
          "CANNOT_RECOVER",
        ),
      }),
    );
    renderAt(`/subjects/${OS}`);
    expect(
      await screen.findByText(
        "Even attending every remaining class leaves you below 75%",
      ),
    ).toBeTruthy();
  });

  it("handles a subject that isn't on the list", async () => {
    fakeApi(detail());
    renderAt("/subjects/00000000-0000-0000-0000-00000000ffff");
    expect(
      await screen.findByText("That subject isn't on your list."),
    ).toBeTruthy();
    expect(ATTENDANCE.subjects).toHaveLength(2);
  });
});

import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { presetRange } from "@/features/plan/presets";
import { addDays, todayIst } from "@/lib/format";
import { rangeError } from "@/routes/student/Plan";

import { error, fakeApi, type Handler } from "./fakeApi";
import { OS, routes } from "./fixtures/attendance";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const END = addDays(todayIst(), 60);

const semester: Handler = () =>
  Response.json({ projection_status: "ESTIMATED", semester_end: END, subjects: [] });

function result(overrides: object = {}) {
  return {
    projection_status: "ESTIMATED",
    semester_end: END,
    target_pct: 75,
    summary: { stay_ok: 1, total_affected: 2 },
    unaffected: [
      { subject_id: "00000000-0000-0000-0000-000000000003", course_code: "CS599", name: "Open Elective" },
    ],
    results: [
      {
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
      },
    ],
    ...overrides,
  };
}

describe("plan presets (UI-UX §4.6; same as the bot, A-61)", () => {
  it.each([
    ["today", "2026-10-05", "2026-10-05"],
    ["tomorrow", "2026-10-06", "2026-10-06"],
    ["next3", "2026-10-05", "2026-10-07"],
    ["week", "2026-10-05", "2026-10-11"],
  ] as const)("%s from Monday 5 Oct", (preset, from, to) => {
    expect(presetRange(preset, "2026-10-05")).toEqual({ from, to });
  });

  it("this week on a Sunday is just Sunday", () => {
    expect(presetRange("week", "2026-10-11")).toEqual({ from: "2026-10-11", to: "2026-10-11" });
  });
});

describe("custom range checks (UI-UX §9)", () => {
  const today = "2026-10-05";
  it.each([
    [{ from: "2026-10-05", to: "2026-11-05" }, "Choose up to 31 days."],
    [{ from: "2026-10-01", to: "2026-10-06" }, "Pick dates between 5 Oct and 15 Dec."],
    [{ from: "2026-12-10", to: "2026-12-20" }, "Pick dates between 5 Oct and 15 Dec."],
    [{ from: "2026-10-09", to: "2026-10-08" }, "The last day can't be before the first."],
    [{ from: "2026-10-05", to: "2026-11-04" }, null],
    [{ from: "", to: "" }, null],
  ])("%o", (range, message) => {
    expect(rangeError(range, today, "2026-12-15")).toBe(message);
  });
});

describe("Plan screen (UI-UX §4.6)", () => {
  it("shows today's plan from the API: summary, table and Not affected", async () => {
    const calls = fakeApi(
      routes({
        "GET /api/v1/attendance/semester": semester,
        "POST /api/v1/attendance/simulate": () => Response.json(result()),
      }),
    );
    renderAt("/plan");
    expect(await screen.findByText("Safe: 1 of 2 subjects stay above 75%.")).toBeTruthy();
    const row = screen.getByRole("row", { name: /Operating Systems/ });
    expect(row.textContent).toContain("Attend 7");
    expect(screen.getByRole("heading", { name: "Not affected" })).toBeTruthy();
    expect(screen.getByText("Open Elective")).toBeTruthy();
    const today = todayIst();
    expect(calls.find((c) => c.route.endsWith("/simulate"))?.body).toEqual({ from: today, to: today });
    expect(screen.getByRole("button", { name: "Today" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("asks the API again for another choice", async () => {
    const calls = fakeApi(
      routes({
        "GET /api/v1/attendance/semester": semester,
        "POST /api/v1/attendance/simulate": () => Response.json(result()),
      }),
    );
    renderAt("/plan");
    await screen.findByText(/Safe:/);
    fireEvent.click(screen.getByRole("button", { name: "Next 3 days" }));
    const today = todayIst();
    await vi.waitFor(() => {
      expect(calls.map((c) => c.body)).toContainEqual({ from: today, to: addDays(today, 2) });
    });
  });

  it("checks a custom range before asking", async () => {
    const calls = fakeApi(
      routes({
        "GET /api/v1/attendance/semester": semester,
        "POST /api/v1/attendance/simulate": () => Response.json(result()),
      }),
    );
    renderAt("/plan");
    await screen.findByText(/Safe:/);
    fireEvent.click(screen.getByRole("button", { name: "Custom" }));
    const today = todayIst();
    fireEvent.change(screen.getByLabelText("From"), { target: { value: today } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: addDays(today, 40) } });
    expect(await screen.findByText("Choose up to 31 days.")).toBeTruthy();
    const asked = calls.filter((c) => c.route.endsWith("/simulate")).length;
    fireEvent.change(screen.getByLabelText("To"), { target: { value: addDays(today, 3) } });
    await vi.waitFor(() => {
      expect(calls.filter((c) => c.route.endsWith("/simulate")).length).toBe(asked + 1);
    });
  });

  it("says when there are no classes, and when recovery can't be estimated", async () => {
    fakeApi(
      routes({
        "GET /api/v1/attendance/semester": semester,
        "POST /api/v1/attendance/simulate": () =>
          Response.json(result({ results: [], summary: { stay_ok: 0, total_affected: 0 } })),
      }),
    );
    renderAt("/plan");
    expect(await screen.findByText("No classes on these days.")).toBeTruthy();
    cleanup();
    fakeApi(
      routes({
        "GET /api/v1/attendance/semester": semester,
        "POST /api/v1/attendance/simulate": () =>
          Response.json(result({ projection_status: "TERM_NOT_SET" })),
      }),
    );
    renderAt("/plan");
    expect(await screen.findByText("Recovery: Semester dates not set yet.")).toBeTruthy();
  });

  it("shows the API's range error in the UI-UX words", async () => {
    fakeApi(
      routes({
        "GET /api/v1/attendance/semester": semester,
        "POST /api/v1/attendance/simulate": () =>
          error(422, "VALIDATION_ERROR", "Pick at most 31 days.", { to: "range_too_long" }),
      }),
    );
    renderAt("/plan");
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Choose up to 31 days.")).toBeTruthy();
  });
});

describe("Plan screen, half-filled custom range", () => {
  it("waits for both dates without breaking", async () => {
    fakeApi(
      routes({
        "GET /api/v1/attendance/semester": semester,
        "POST /api/v1/attendance/simulate": () => Response.json(result()),
      }),
    );
    renderAt("/plan");
    await screen.findByText(/Safe:/);
    fireEvent.click(screen.getByRole("button", { name: "Custom" }));
    fireEvent.change(screen.getByLabelText("From"), { target: { value: todayIst() } });
    expect(screen.getByRole("heading", { level: 1, name: "Plan" })).toBeTruthy();
    expect(screen.queryByText(/Safe:/)).toBeNull();
  });
});

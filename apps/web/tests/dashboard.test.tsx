import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { error, fakeApi } from "./fakeApi";
import {
  ATTENDANCE,
  DS,
  JOB,
  job,
  link,
  OS,
  routes,
} from "./fixtures/attendance";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("dashboard (UI-UX §4.4)", () => {
  it("shows freshness, summary, today and the cards in the API's order", async () => {
    fakeApi(routes());
    renderAt("/dashboard");
    expect(await screen.findByText("Updated 8:30 AM")).toBeTruthy();
    expect(screen.getByText("1 subject needs attention")).toBeTruthy();
    expect(screen.getByText("Overall (for information): 77.9%")).toBeTruthy();
    expect(screen.getByText("No classes today")).toBeTruthy();
    const cards = within(
      screen.getByRole("region", { name: "Subjects" }),
    ).getAllByRole("link");
    expect(cards.map((c) => c.getAttribute("href"))).toEqual([
      `/subjects/${OS}`,
      `/subjects/${DS}`,
    ]);
  });

  it("says when every subject is on track", async () => {
    fakeApi(
      routes({
        "GET /api/v1/attendance": () =>
          Response.json({ ...ATTENDANCE, subjects: [ATTENDANCE.subjects[1]] }),
      }),
    );
    renderAt("/dashboard");
    expect(await screen.findByText("All subjects on track")).toBeTruthy();
  });

  it("refreshes stale data and reloads it when the sync ends", async () => {
    let synced = false;
    const calls = fakeApi(
      routes({
        "GET /api/v1/attendance": () =>
          Response.json({ ...ATTENDANCE, stale: !synced }),
        "POST /api/v1/sync": () =>
          Response.json({ job_id: JOB }, { status: 202 }),
        [`GET /api/v1/sync/${JOB}`]: () => {
          synced = true;
          return job("succeeded")(undefined);
        },
      }),
    );
    renderAt("/dashboard");
    expect(await screen.findByText(/Data is \d+ hours? old/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("Updated")).toBeTruthy(); // toast
    await waitFor(() => {
      expect(screen.getByText("Updated 8:30 AM")).toBeTruthy();
    });
    expect(
      calls.filter((c) => c.route === "GET /api/v1/attendance").length,
    ).toBeGreaterThan(1);
  });

  it("shows the cooldown as the API words it", async () => {
    fakeApi(
      routes({
        "POST /api/v1/sync": () =>
          error(429, "SYNC_COOLDOWN", "You can sync again in 7 minutes."),
      }),
    );
    renderAt("/dashboard");
    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByText("You can sync again in 7 minutes."),
    ).toBeTruthy();
  });

  it("asks for the ERP password when the session expired (ERP-08)", async () => {
    const calls = fakeApi(
      routes({
        "GET /api/v1/erp/link": link({ session_expired: true }),
        "GET /api/v1/attendance": () =>
          Response.json({ ...ATTENDANCE, stale: true }),
        "POST /api/v1/erp/refresh": () =>
          Response.json({ job_id: JOB }, { status: 202 }),
        [`GET /api/v1/sync/${JOB}`]: job("running"),
      }),
    );
    renderAt("/dashboard");
    expect(
      await screen.findByText("Enter your ERP password to refresh"),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Enter password" }));
    const dialog = screen.getByRole("dialog", {
      name: "Refresh your ERP session",
    });
    fireEvent.change(within(dialog).getByLabelText("ERP password"), {
      target: { value: "erp-secret" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("Syncing…")).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(
      calls.find((c) => c.route === "POST /api/v1/erp/refresh")?.body,
    ).toEqual({
      erp_password: "erp-secret",
    });
  });

  it("shows the ERP-down banner when a sync fails that way", async () => {
    fakeApi(
      routes({
        "POST /api/v1/sync": () =>
          Response.json({ job_id: JOB }, { status: 202 }),
        [`GET /api/v1/sync/${JOB}`]: job("failed", "ERP_UNAVAILABLE"),
      }),
    );
    renderAt("/dashboard");
    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByText(
        "The college ERP isn't responding. Showing your last saved data.",
      ),
    ).toBeTruthy();
  });

  it("follows an auto-sync the API started (SYNC-10)", async () => {
    fakeApi(
      routes({
        "GET /api/v1/attendance": () =>
          Response.json({ ...ATTENDANCE, syncing_job_id: JOB }),
        [`GET /api/v1/sync/${JOB}`]: job("running"),
      }),
    );
    renderAt("/dashboard");
    expect(await screen.findByText("Syncing…")).toBeTruthy();
  });

  it("shows the first sync and the empty state (UI-UX §8)", async () => {
    fakeApi(
      routes({
        "GET /api/v1/attendance": () =>
          Response.json({ ...ATTENDANCE, synced_at: null, subjects: [] }),
      }),
    );
    renderAt("/dashboard");
    expect(await screen.findByText("Getting your attendance…")).toBeTruthy();
    cleanup();
    fakeApi(
      routes({
        "GET /api/v1/attendance": () =>
          Response.json({ ...ATTENDANCE, subjects: [] }),
      }),
    );
    renderAt("/dashboard");
    expect(
      await screen.findByText("No subjects found for this semester yet."),
    ).toBeTruthy();
  });

  it("sends a student without a linked ERP to onboarding (UI-UX §3)", async () => {
    fakeApi(routes({ "GET /api/v1/erp/link": link({ linked: false }) }));
    renderAt("/dashboard");
    expect(await screen.findByText("Step 1 of 3")).toBeTruthy();
  });

  it("has the Home, Plan and Settings navigation", async () => {
    fakeApi(routes());
    renderAt("/dashboard");
    await screen.findByText("Updated 8:30 AM");
    const navs = screen.getAllByRole("navigation", { name: "Main" });
    expect(navs).toHaveLength(2); // top bar and bottom tab bar; CSS shows one
    for (const nav of navs) {
      expect(
        within(nav)
          .getAllByRole("link")
          .map((l) => l.textContent),
      ).toEqual(["Home", "Plan", "Settings"]);
      expect(
        within(nav)
          .getByRole("link", { name: "Home" })
          .getAttribute("aria-current"),
      ).toBe("page");
    }
  });
});

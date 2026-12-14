import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ERP_DOWN, WRONG_ERP } from "@/features/onboarding/messages";
import { CONSENT, TELEGRAM_POLL_MS } from "@/routes/onboarding/Onboarding";

import { fakeApi, ME } from "./fakeApi";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const JOB = "0192f000-0000-7000-8000-000000000001";
const DEEP_LINK = "https://t.me/helpmebunk_test_bot?start=abcdefghijklmnopqrstuvwxyz012345";

function link(linked: boolean, pending: string | null = null) {
  return () =>
    Response.json({
      linked,
      status: linked ? "active" : null,
      last_synced_at: null,
      credential_mode: "token_only",
      session_expired: false,
      pending_job_id: pending,
    });
}

function job(status: string, error_code: string | null = null) {
  return () =>
    Response.json({
      job_id: JOB,
      kind: "link",
      status,
      error_code,
      created_at: "2026-10-05T09:30:00+05:30",
      started_at: null,
      finished_at: null,
    });
}

function telegramRoutes(connected: () => boolean) {
  return {
    "GET /api/v1/me": () =>
      Response.json({
        ...ME,
        telegram: connected() ? { active: true, alerts_on: true, briefing_on: false } : null,
      }),
    "POST /api/v1/telegram/link": () => Response.json({ deep_link: DEEP_LINK, expires_in_s: 600 }),
  };
}

function fillErp(password = "erp-secret") {
  fireEvent.change(screen.getByLabelText("ERP username"), { target: { value: "seed-student" } });
  fireEvent.change(screen.getByLabelText("ERP password"), { target: { value: password } });
}

describe("onboarding (UI-UX §4.3)", () => {
  it("walks through how it works, linking and Telegram", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let telegram = false;
    const calls = fakeApi({
      ...telegramRoutes(() => telegram),
      "GET /api/v1/erp/link": link(false),
      "POST /api/v1/erp/link": () => Response.json({ job_id: JOB }, { status: 202 }),
      [`GET /api/v1/sync/${JOB}`]: job("succeeded"),
    });
    renderAt("/onboarding");

    expect(await screen.findByText("Step 1 of 3")).toBeTruthy();
    expect(screen.getByText("We don't keep your ERP password.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByText("Step 2 of 3")).toBeTruthy();
    fillErp();
    const submit = screen.getByRole<HTMLButtonElement>("button", { name: "Link ERP" });
    expect(submit.disabled).toBe(true); // consent first (ERP-01)
    expect(screen.getByText("Tick the box to continue.")).toBeTruthy();
    fireEvent.click(screen.getByLabelText(CONSENT));
    expect(submit.disabled).toBe(false);
    fireEvent.click(submit);

    expect(await screen.findByText("Step 3 of 3")).toBeTruthy();
    expect(calls.find((c) => c.route === "POST /api/v1/erp/link")?.body).toEqual({
      erp_username: "seed-student",
      erp_password: "erp-secret",
      consent: true,
    });
    const open = await screen.findByRole("link", { name: "Open Telegram" });
    expect(open.getAttribute("href")).toBe(DEEP_LINK);
    expect(screen.getByTitle("QR code to open the bot in Telegram")).toBeTruthy();
    expect(screen.getByText("This link works once and expires in 10 minutes.")).toBeTruthy();

    telegram = true;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(TELEGRAM_POLL_MS);
    });
    expect(await screen.findByText(/^Connected\./)).toBeTruthy();
  });

  it("shows wrong ERP credentials on the form and keeps the input", async () => {
    fakeApi({
      ...telegramRoutes(() => false),
      "GET /api/v1/erp/link": link(false),
      "POST /api/v1/erp/link": () => Response.json({ job_id: JOB }, { status: 202 }),
      [`GET /api/v1/sync/${JOB}`]: job("failed", "ERP_AUTH_INVALID"),
    });
    renderAt("/onboarding");
    fireEvent.click(await screen.findByRole("button", { name: "Continue" }));
    fillErp();
    fireEvent.click(screen.getByLabelText(CONSENT));
    fireEvent.click(screen.getByRole("button", { name: "Link ERP" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getAllByText(WRONG_ERP).length).toBeGreaterThan(0);
    expect(screen.getByText("Step 2 of 3")).toBeTruthy();
    expect(screen.getByLabelText<HTMLInputElement>("ERP password").value).toBe("erp-secret");
  });

  it("clears the password after three wrong tries (UI-UX §9)", async () => {
    fakeApi({
      ...telegramRoutes(() => false),
      "GET /api/v1/erp/link": link(false),
      "POST /api/v1/erp/link": () => Response.json({ job_id: JOB }, { status: 202 }),
      [`GET /api/v1/sync/${JOB}`]: job("failed", "ERP_AUTH_INVALID"),
    });
    renderAt("/onboarding");
    fireEvent.click(await screen.findByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByLabelText(CONSENT));
    for (let i = 1; i <= 3; i++) {
      fillErp();
      fireEvent.click(screen.getByRole("button", { name: "Link ERP" }));
      await screen.findByLabelText("ERP password");
      await waitFor(() => {
        expect(screen.getAllByText(WRONG_ERP).length).toBeGreaterThan(0);
      });
    }
    expect(screen.getByLabelText<HTMLInputElement>("ERP password").value).toBe("");
  });

  it("explains an ERP that is down and stays on step 2", async () => {
    fakeApi({
      ...telegramRoutes(() => false),
      "GET /api/v1/erp/link": link(false),
      "POST /api/v1/erp/link": () => Response.json({ job_id: JOB }, { status: 202 }),
      [`GET /api/v1/sync/${JOB}`]: job("failed", "ERP_UNAVAILABLE"),
    });
    renderAt("/onboarding");
    fireEvent.click(await screen.findByRole("button", { name: "Continue" }));
    fillErp();
    fireEvent.click(screen.getByLabelText(CONSENT));
    fireEvent.click(screen.getByRole("button", { name: "Link ERP" }));
    expect((await screen.findByRole("alert")).textContent).toContain(ERP_DOWN);
    expect(screen.getByText("Step 2 of 3")).toBeTruthy();
  });

  it("resumes a link job that is still running", async () => {
    fakeApi({
      ...telegramRoutes(() => false),
      "GET /api/v1/erp/link": link(false, JOB),
      [`GET /api/v1/sync/${JOB}`]: job("running"),
    });
    renderAt("/onboarding");
    expect(await screen.findByRole("heading", { name: "Linking your ERP account" })).toBeTruthy();
    expect(screen.getByText("Signing in to the ERP")).toBeTruthy();
    expect(screen.getByText("Done")).toBeTruthy();
  });

  it("starts at Telegram when the ERP is already linked", async () => {
    fakeApi({ ...telegramRoutes(() => false), "GET /api/v1/erp/link": link(true) });
    renderAt("/onboarding");
    expect(await screen.findByText("Step 3 of 3")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Skip for now" }));
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
  });

  it("goes to the dashboard when everything is set up", async () => {
    fakeApi({ ...telegramRoutes(() => true), "GET /api/v1/erp/link": link(true) });
    renderAt("/onboarding");
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
  });
});

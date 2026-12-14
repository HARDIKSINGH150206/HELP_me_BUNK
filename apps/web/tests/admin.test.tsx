import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { error, fakeApi, type Handler, ME } from "./fakeApi";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ADMIN = { ...ME, is_admin: true };
const TERM_ID = "0192f000-0000-7000-8000-0000000000aa";

const HEALTH = {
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
};

function term(extra: object = {}) {
  return {
    id: TERM_ID,
    semester_no: 5,
    starts_on: "2026-08-01",
    ends_on: "2026-12-15",
    notes: null,
    is_current: true,
    holidays: [{ day: "2026-10-02", name: "Gandhi Jayanti" }],
    ...extra,
  };
}

function admin(extra: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    "GET /api/v1/me": () => Response.json(ADMIN),
    "GET /api/v1/admin/health": () => Response.json(HEALTH),
    "GET /api/v1/admin/terms": () => Response.json([term()]),
    ...extra,
  };
}

async function open() {
  renderAt("/admin");
  await screen.findByRole("heading", { level: 1, name: "Admin" });
}

describe("Admin (UI-UX §4.9)", () => {
  it("shows the health tiles and failures, no per-user data", async () => {
    fakeApi(admin());
    await open();
    expect(await screen.findByText("97.5%")).toBeTruthy();
    expect(screen.getByText("erp 3 · default 1 · cron 0")).toBeTruthy();
    expect(screen.getByText("Closed (ERP OK)")).toBeTruthy();
    expect(screen.getByText("42")).toBeTruthy();
    expect(screen.getByRole("cell", { name: "ERP_UNAVAILABLE" })).toBeTruthy();
    expect(screen.getByText(/Last ERP_SCHEMA_CHANGED: never/)).toBeTruthy();
  });

  it("refuses students who aren't admins", async () => {
    fakeApi({ "GET /api/v1/me": () => Response.json(ME) });
    await open();
    expect(screen.getByText("You can't open this page.")).toBeTruthy();
  });

  it("lists terms with their holidays count and current flag", async () => {
    fakeApi(admin());
    await open();
    const row = await screen.findByRole("row", { name: /^5 / });
    expect(row.textContent).toContain("Sat 1 Aug");
    expect(row.textContent).toContain("Tue 15 Dec");
    expect(row.textContent).toContain("Yes");
  });

  it("adds a term", async () => {
    const calls = fakeApi(
      admin({
        "POST /api/v1/admin/terms": () =>
          Response.json(term(), { status: 201 }),
      }),
    );
    await open();
    fireEvent.click(await screen.findByRole("button", { name: "Add term" }));
    const form = screen.getByRole("form", { name: "Add term" });
    fireEvent.click(
      within(form).getByRole("button", { name: "Increase Semester" }),
    );
    fireEvent.change(within(form).getByLabelText("Starts on"), {
      target: { value: "2027-01-04" },
    });
    fireEvent.change(within(form).getByLabelText("Last working day"), {
      target: { value: "2027-05-14" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Save term" }));
    expect(await screen.findByText("Term saved")).toBeTruthy();
    expect(
      calls.find((c) => c.route === "POST /api/v1/admin/terms")?.body,
    ).toEqual({
      semester_no: 2,
      starts_on: "2027-01-04",
      ends_on: "2027-05-14",
      notes: null,
    });
  });

  it("shows the UI-UX words for a conflict (409)", async () => {
    fakeApi(
      admin({
        ["PATCH /api/v1/admin/terms/" + TERM_ID]: () =>
          error(
            409,
            "TERM_CONFLICT",
            "This semester already has a term on these dates.",
          ),
      }),
    );
    await open();
    fireEvent.click(
      await screen.findByRole("button", { name: "Edit semester 5" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Save term" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "This semester already has a term on these dates.",
    );
  });

  it("checks the dates before saving", async () => {
    const calls = fakeApi(admin());
    await open();
    fireEvent.click(await screen.findByRole("button", { name: "Add term" }));
    const form = screen.getByRole("form", { name: "Add term" });
    fireEvent.change(within(form).getByLabelText("Starts on"), {
      target: { value: "2027-05-14" },
    });
    fireEvent.change(within(form).getByLabelText("Last working day"), {
      target: { value: "2027-05-14" },
    });
    fireEvent.change(within(form).getByLabelText("Starts on"), {
      target: { value: "2027-06-01" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Save term" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The last working day can't be before the start.",
    );
    expect(calls.some((c) => c.route === "POST /api/v1/admin/terms")).toBe(
      false,
    );
  });

  it("deletes a term after a confirmation naming it", async () => {
    const calls = fakeApi(
      admin({
        ["DELETE /api/v1/admin/terms/" + TERM_ID]: () =>
          new Response(null, { status: 204 }),
      }),
    );
    await open();
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete semester 5" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Delete this term?" });
    expect(dialog.textContent).toContain(
      "Semester 5, Sat 1 Aug to Tue 15 Dec, and its 1 term holiday",
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.route === `DELETE /api/v1/admin/terms/${TERM_ID}`),
      ).toBe(true);
    });
  });

  it("adds and removes term holidays", async () => {
    const calls = fakeApi(
      admin({
        [`POST /api/v1/admin/terms/${TERM_ID}/holidays`]: () =>
          Response.json(
            { day: "2026-11-14", name: "Exam day" },
            { status: 201 },
          ),
        [`DELETE /api/v1/admin/terms/${TERM_ID}/holidays/2026-10-02`]: () =>
          new Response(null, { status: 204 }),
      }),
    );
    await open();
    fireEvent.click(
      await screen.findByRole("button", { name: "Holidays for semester 5" }),
    );
    const panel = screen.getByRole("region", {
      name: "Term holidays · semester 5",
    });
    expect(within(panel).getByText("Fri 2 Oct · Gandhi Jayanti")).toBeTruthy();
    const date = within(panel).getByLabelText("Date");
    expect(date.getAttribute("min")).toBe("2026-08-01");
    expect(date.getAttribute("max")).toBe("2026-12-15");
    fireEvent.change(date, { target: { value: "2026-11-14" } });
    fireEvent.change(within(panel).getByLabelText("Name"), {
      target: { value: "Exam day" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Add holiday" }));
    fireEvent.click(
      within(panel).getByRole("button", { name: "Remove Gandhi Jayanti" }),
    );
    await waitFor(() => {
      expect(calls.map((c) => c.route)).toContain(
        `DELETE /api/v1/admin/terms/${TERM_ID}/holidays/2026-10-02`,
      );
    });
    expect(calls.find((c) => c.route.endsWith("/holidays"))?.body).toEqual({
      day: "2026-11-14",
      name: "Exam day",
    });
  });
});

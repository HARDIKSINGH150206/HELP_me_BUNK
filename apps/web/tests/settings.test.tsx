import {
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LAST_UPDATED } from "@/routes/Privacy";

import { error, fakeApi, type Handler, ME } from "./fakeApi";
import { link, routes } from "./fixtures/attendance";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});

const TELEGRAM = { active: true, alerts_on: true, briefing_on: false };

function settings(extra: Record<string, Handler> = {}, me: object = ME) {
  return routes({
    "GET /api/v1/me": () => Response.json(me),
    "PATCH /api/v1/me/settings": () => Response.json(me),
    ...extra,
  });
}

async function open() {
  renderAt("/settings");
  await screen.findByRole("heading", { level: 1, name: "Settings" });
}

function section(name: string) {
  return screen.getByRole("region", { name });
}

describe("Settings (UI-UX §4.7)", () => {
  it("shows the profile and ERP status", async () => {
    fakeApi(settings());
    await open();
    expect(within(section("Profile")).getByText("student_1")).toBeTruthy();
    expect(
      within(section("Profile")).getByText("s1@example.test"),
    ).toBeTruthy();
    expect(
      await within(section("ERP")).findByText("Linked · last synced 8:30 AM"),
    ).toBeTruthy();
    expect(
      within(section("Attendance target")).getByText(
        "Your college rule is 75%.",
      ),
    ).toBeTruthy();
  });

  it("saves the target after a pause (ATT-06)", async () => {
    const calls = fakeApi(settings());
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Increase Target" }));
    fireEvent.click(screen.getByRole("button", { name: "Increase Target" }));
    await waitFor(() => {
      expect(
        calls
          .filter((c) => c.route === "PATCH /api/v1/me/settings")
          .map((c) => c.body),
      ).toEqual([{ target_pct: 77 }]);
    });
    expect(await screen.findByText("Saved")).toBeTruthy();
  });

  it("unlinks the ERP after confirming (ERP-09)", async () => {
    let linked = true;
    const calls = fakeApi(
      settings({
        "GET /api/v1/erp/link": () => link({ linked })(),
        "DELETE /api/v1/erp/link": () => {
          linked = false;
          return new Response(null, { status: 204 });
        },
      }),
    );
    await open();
    fireEvent.click(
      within(section("ERP")).getByRole("button", { name: "Unlink" }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Unlink your ERP account?",
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Unlink" }));
    expect(await screen.findByText("Step 1 of 3")).toBeTruthy();
    expect(calls.some((c) => c.route === "DELETE /api/v1/erp/link")).toBe(true);
  });

  it("refreshes from the ERP with the password ([token_only], ERP-08)", async () => {
    const calls = fakeApi(
      settings({
        "POST /api/v1/erp/refresh": () =>
          Response.json(
            { job_id: "0192f000-0000-7000-8000-00000000000a" },
            { status: 202 },
          ),
      }),
    );
    await open();
    fireEvent.click(
      await within(section("ERP")).findByRole("button", {
        name: "Refresh from ERP",
      }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Refresh your ERP session",
    });
    fireEvent.change(within(dialog).getByLabelText("ERP password"), {
      target: { value: "erp-secret" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("Refreshing from the ERP…")).toBeTruthy();
    expect(
      calls.find((c) => c.route === "POST /api/v1/erp/refresh")?.body,
    ).toEqual({
      erp_password: "erp-secret",
    });
  });

  it("connects Telegram from Settings", async () => {
    fakeApi(
      settings({
        "POST /api/v1/telegram/link": () =>
          Response.json({
            deep_link: "https://t.me/helpmebunk_test_bot?start=x",
            expires_in_s: 600,
          }),
      }),
    );
    await open();
    fireEvent.click(
      within(section("Telegram")).getByRole("button", { name: "Connect" }),
    );
    expect(
      await screen.findByRole("link", { name: "Open Telegram" }),
    ).toBeTruthy();
  });

  it("toggles alerts and the briefing, and disconnects (BOT-19)", async () => {
    const calls = fakeApi(
      settings(
        {
          "DELETE /api/v1/telegram/link": () =>
            new Response(null, { status: 204 }),
        },
        { ...ME, telegram: TELEGRAM },
      ),
    );
    await open();
    const tg = section("Telegram");
    fireEvent.click(within(tg).getByLabelText("Alerts"));
    fireEvent.click(within(tg).getByLabelText("Morning briefing (07:30)"));
    fireEvent.click(within(tg).getByRole("button", { name: "Disconnect" }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.route === "DELETE /api/v1/telegram/link"),
      ).toBe(true);
    });
    const patches = calls
      .filter((c) => c.route === "PATCH /api/v1/me/settings")
      .map((c) => c.body);
    expect(patches).toEqual([{ alerts_on: false }, { briefing_on: true }]);
  });

  it("sets the theme (UI-UX §11.2)", async () => {
    fakeApi(settings());
    await open();
    fireEvent.change(screen.getByLabelText("Theme"), {
      target: { value: "dark" },
    });
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(localStorage.getItem("theme")).toBe("dark");
  });

  it("downloads my data (ACC-01)", async () => {
    const create = vi.fn(() => "blob:x");
    vi.stubGlobal(
      "URL",
      Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() }),
    );
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
      () => undefined,
    );
    const calls = fakeApi(
      settings({ "GET /api/v1/me/export": () => Response.json({ user: {} }) }),
    );
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Download my data" }));
    await waitFor(() => {
      expect(create).toHaveBeenCalled();
    });
    expect(calls.some((c) => c.route === "GET /api/v1/me/export")).toBe(true);
  });

  it("deletes the account with the password (ACC-02)", async () => {
    let deleted = false;
    const calls = fakeApi(
      settings({
        "GET /api/v1/me": () =>
          deleted
            ? error(401, "AUTH_REQUIRED", "Please log in.")
            : Response.json(ME),
        "DELETE /api/v1/me": (body) => {
          if ((body as { password: string }).password !== "right-password") {
            return error(
              401,
              "INVALID_CREDENTIALS",
              "Wrong username or password.",
            );
          }
          deleted = true;
          return new Response(null, { status: 204 });
        },
      }),
    );
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Delete account" }));
    const dialog = screen.getByRole("dialog", { name: "Delete your account?" });
    expect(
      within(dialog).getByText(/Everything else is deleted within 7 days/),
    ).toBeTruthy();
    const field = within(dialog).getByLabelText("Your password");
    fireEvent.change(field, { target: { value: "wrong" } });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete account" }),
    );
    expect(
      await within(dialog).findByText("Wrong username or password."),
    ).toBeTruthy();
    fireEvent.change(field, { target: { value: "right-password" } });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete account" }),
    );
    expect(
      await screen.findByText("Your account has been deleted."),
    ).toBeTruthy();
    expect(calls.filter((c) => c.route === "DELETE /api/v1/me")).toHaveLength(
      2,
    );
  });

  it("logs out", async () => {
    let out = false;
    fakeApi(
      settings({
        "GET /api/v1/me": () =>
          out
            ? error(401, "AUTH_REQUIRED", "Please log in.")
            : Response.json(ME),
        "POST /api/v1/auth/logout": () => {
          out = true;
          return new Response(null, { status: 204 });
        },
      }),
    );
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Log in" }),
    ).toBeTruthy();
  });
});

describe("Privacy notice (UI-UX §4.8, PRIV-02)", () => {
  it("is public and covers what, why, who, where, how long, export/delete and contact", async () => {
    fakeApi({
      "GET /api/v1/me": () => error(401, "AUTH_REQUIRED", "Please log in."),
    });
    renderAt("/privacy");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Privacy notice" }),
    ).toBeTruthy();
    for (const name of [
      "What we collect",
      "Why",
      "Who can see it",
      "Where it is stored",
      "How long we keep it",
      "Download or delete your data",
      "Contact",
    ]) {
      expect(screen.getByRole("heading", { level: 2, name })).toBeTruthy();
    }
    expect(screen.getByText(`Last updated ${LAST_UPDATED}`)).toBeTruthy();
    expect(
      screen.getByText(/never read or keep your marks, fees, results/),
    ).toBeTruthy();
  });
});

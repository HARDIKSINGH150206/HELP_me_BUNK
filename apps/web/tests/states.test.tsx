import { act, cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LOAD_ERROR } from "@/components";

import { error, fakeApi } from "./fakeApi";
import { ATTENDANCE, link, routes } from "./fixtures/attendance";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// UI-UX §8: the states every screen shares.
describe("shared states (UI-UX §8)", () => {
  it("shows the offline banner while the browser is offline", async () => {
    fakeApi(routes());
    const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
    renderAt("/dashboard");
    await screen.findByText("Updated 8:30 AM");
    expect(screen.queryByText("You're offline. Showing the last data loaded.")).toBeNull();
    online.mockReturnValue(false);
    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(screen.getByText("You're offline. Showing the last data loaded.")).toBeTruthy();
    expect(screen.getByText("Updated 8:30 AM")).toBeTruthy(); // the last data stays
    online.mockReturnValue(true);
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    expect(screen.queryByText("You're offline. Showing the last data loaded.")).toBeNull();
  });

  it("offers Retry when loading fails, and retrying works", async () => {
    let fail = true;
    fakeApi(
      routes({
        "GET /api/v1/attendance": () =>
          fail ? error(500, "INTERNAL_ERROR", "Something went wrong.") : Response.json(ATTENDANCE),
      }),
    );
    renderAt("/dashboard");
    expect(await screen.findByText(LOAD_ERROR, {}, { timeout: 4000 })).toBeTruthy();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Updated 8:30 AM")).toBeTruthy();
  });

  it("asks to re-link when the ERP refused the stored password (ERP-10)", async () => {
    fakeApi(routes({ "GET /api/v1/erp/link": link({ status: "invalid" }) }));
    renderAt("/dashboard");
    expect(
      await screen.findByText("Your ERP password has changed. Re-link your ERP account."),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Re-link" }));
    expect(screen.getByRole("dialog", { name: "Refresh your ERP session" })).toBeTruthy();
  });
});

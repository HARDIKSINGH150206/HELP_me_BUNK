import { cleanup, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// UI-UX §10: skip-to-content link and "<Screen> · HELP-me-BUNK" titles.
describe("RootLayout", () => {
  it("has a skip link to the main landmark", () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(Response.json({ status: "ok" }))));
    renderAt("/");
    const skip = screen.getByRole("link", { name: "Skip to content" });
    expect(skip.getAttribute("href")).toBe("#main");
    expect(screen.getByRole("main").id).toBe("main");
  });

  it("titles pages as '<Screen> · HELP-me-BUNK'", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(Response.json({ status: "ok" }))));
    renderAt("/");
    await waitFor(() => {
      expect(document.title).toBe("Home · HELP-me-BUNK");
    });
  });

  it("shows a not-found page for unknown routes", async () => {
    renderAt("/no-such-page");
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeTruthy();
    await waitFor(() => {
      expect(document.title).toBe("Page not found · HELP-me-BUNK");
    });
  });
});

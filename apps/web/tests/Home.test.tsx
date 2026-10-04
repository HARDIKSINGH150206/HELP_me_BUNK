import { cleanup, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// ARCHITECTURE §12: the SPA reads the API through the typed same-origin client.
describe("Home", () => {
  it("shows the API status from /api/v1/health", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(Response.json({ status: "ok" })));
    vi.stubGlobal("fetch", fetchMock);
    renderAt("/");
    expect(await screen.findByText("API: ok")).toBeTruthy();
    const request = fetchMock.mock.calls[0] as unknown as [Request];
    expect(new URL(request[0].url).pathname).toBe("/api/v1/health");
  });

  it("says when the API is unreachable", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null, { status: 503 }))));
    renderAt("/");
    expect(await screen.findByText("API unreachable")).toBeTruthy();
  });
});

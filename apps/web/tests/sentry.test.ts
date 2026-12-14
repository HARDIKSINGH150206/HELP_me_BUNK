// @vitest-environment node
import { describe, expect, it } from "vitest";

import { scrubWebEvent, startSentry } from "@/lib/sentry";

const SECRET = "hunter2-web-secret";

// SEC-04 / A-78: the web app's Sentry events keep the error's type and place only.
describe("web Sentry scrubbing", () => {
  it("drops what SEC-04 forbids", () => {
    const event = scrubWebEvent({
      request: { url: `https://bunk.example/reset?token=${SECRET}`, headers: { Cookie: SECRET } },
      user: { email: "s@example.test", ip_address: "192.0.2.1" },
      exception: { values: [{ type: "TypeError", value: `bad ${SECRET}` }] },
      breadcrumbs: [
        { category: "fetch", data: { url: `https://bunk.example/api/v1/telegram/link?code=${SECRET}` } },
        { category: "ui.input", message: SECRET, data: { password: SECRET, present: 26 } },
      ],
      extra: { token: SECRET, percent: "74.3" },
    });
    const sent = JSON.stringify(event);
    expect(sent).not.toContain(SECRET);
    expect(sent).not.toContain("s@example.test");
    expect(sent).not.toContain("74.3");
    expect(event.request).toEqual({ url: "https://bunk.example/reset" });
    expect((event.exception as { values: { type: string }[] }).values[0]?.type).toBe("TypeError");
  });

  it("is off without a DSN", async () => {
    expect(await startSentry("")).toBe(false);
    expect(await startSentry(undefined)).toBe(false);
  });
});

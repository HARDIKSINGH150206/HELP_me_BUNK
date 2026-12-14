// A fetch stub for page tests: routes "METHOD /api/v1/path" to handlers and records
// the JSON bodies sent. Unknown routes answer 404, like the API.
import { vi } from "vitest";

export type Handler = (body: unknown) => Response | Promise<Response>;

export function error(status: number, code: string, message: string, fields?: object): Response {
  return Response.json({ error: { code, message, ...(fields ? { fields } : {}) } }, { status });
}

export function fakeApi(routes: Record<string, Handler>) {
  const calls: { route: string; body: unknown }[] = [];
  const fetch = vi.fn(async (raw: Request | string, init?: RequestInit) => {
    const input = typeof raw === "string" ? new Request(new URL(raw, location.origin), init) : raw;
    const url = new URL(input.url);
    const route = `${input.method} ${url.pathname}`;
    const text = await input.text();
    const body: unknown = text ? JSON.parse(text) : undefined;
    calls.push({ route, body });
    const handler = routes[route];
    return handler ? handler(body) : error(404, "NOT_FOUND", "Not found.");
  });
  vi.stubGlobal("fetch", fetch);
  return calls;
}

export const ME = {
  username: "student_1",
  email: "s1@example.test",
  target_pct: 75,
  is_admin: false,
  created_at: "2026-10-01T10:00:00+05:30",
  telegram: null,
};

export const signedOut = () => error(401, "AUTH_REQUIRED", "Please log in.");
export const unlinked = () =>
  Response.json({
    linked: false,
    status: null,
    last_synced_at: null,
    credential_mode: "token_only",
    session_expired: false,
    pending_job_id: null,
  });

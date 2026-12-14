// Sentry for the web app (ARCHITECTURE §15; SEC-04; A-78). Off unless VITE_SENTRY_DSN is
// set at build time; then loaded as its own chunk, so it never counts against the
// first-load budget (PERF-05). The scrubbing matches the backend's.

const FILTERED = "[Filtered]";
const SENSITIVE =
  /password|token|cookie|secret|authorization|^erp_|^(present|total|percent|percent_tenths|text|data|body|query_string|cookies|chat_id|username|email|ip_address)$/i;

type Json = Record<string, unknown>;

function scrub(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(scrub);
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Json).map(([k, v]) => [
        k,
        SENSITIVE.test(k) ? FILTERED : scrub(v),
      ]),
    );
  }
  return value;
}

/** Scheme and host only: paths and queries can hold codes and tokens. */
function bareUrl(url: unknown): string {
  try {
    return new URL(String(url)).origin;
  } catch {
    return FILTERED;
  }
}

/** `beforeSend`: keep the error's type and where it happened, drop everything else a
    student typed or the API returned. Pure, so it is unit-tested. */
export function scrubWebEvent<T extends Json>(event: T): T {
  const e = event as Json;
  const request = e.request as Json | undefined;
  if (request) {
    const url = typeof request.url === "string" ? request.url : "";
    let path: string;
    try {
      path = new URL(url).pathname;
    } catch {
      path = "";
    }
    e.request = { url: bareUrl(url) + path };
  }
  delete e.user;
  const exception = e.exception as { values?: Json[] } | undefined;
  for (const ex of exception?.values ?? []) {
    if ("value" in ex) ex.value = FILTERED;
  }
  const crumbs = e.breadcrumbs as Json[] | undefined;
  if (Array.isArray(crumbs)) {
    e.breadcrumbs = crumbs.map((c) => {
      const data = { ...((c.data as Json | undefined) ?? {}) };
      if ("url" in data) data.url = bareUrl(data.url);
      return { ...c, message: undefined, data: scrub(data) };
    });
  }
  for (const key of ["extra", "contexts", "tags"]) {
    if (key in e) e[key] = scrub(e[key]);
  }
  return event;
}

export const RELEASE = "helpmebunk@0.1.0"; // keep in step with package.json

/** Start Sentry if a DSN was built in. Returns whether it started. */
export async function startSentry(
  dsn: string | undefined = import.meta.env.VITE_SENTRY_DSN as
    string | undefined,
): Promise<boolean> {
  if (!dsn) return false;
  const Sentry = await import("@sentry/react");
  Sentry.init({
    dsn,
    environment: import.meta.env.MODE,
    release: RELEASE,
    dataCollection: {
      userInfo: false,
      cookies: false,
      httpHeaders: false,
      httpBodies: [],
      urlQueryParams: false,
    },
    integrations: [], // no session replay, no tracing
    beforeSend: (event) =>
      scrubWebEvent(event as unknown as Json) as unknown as typeof event,
  });
  return true;
}

import createClient from "openapi-fetch";

import type { paths } from "./schema";

// Same-origin /api/v1 (proxied by Vite in dev, Nginx in production).
// fetch is looked up per call, not captured at import, so tests can stub it.
export const api = createClient<paths>({
  baseUrl: globalThis.location.origin,
  fetch: (request) => globalThis.fetch(request),
});

export type Health = paths["/api/v1/health"]["get"]["responses"][200]["content"]["application/json"];

export async function getHealth(): Promise<Health> {
  // The spec declares no error responses, so check the HTTP status directly.
  const { data, response } = await api.GET("/api/v1/health");
  if (!response.ok || data === undefined) {
    throw new Error("API unreachable");
  }
  return data;
}

import { useQuery } from "@tanstack/react-query";

import { getHealth } from "@/api/client";
import { usePageTitle } from "@/lib/usePageTitle";

// Placeholder until the real screens (P7). Proves the typed client, the /api
// proxy and TanStack Query work together.
export function Home() {
  usePageTitle("Home");
  const health = useQuery({ queryKey: ["health"], queryFn: getHealth });

  let status = "Checking the API…";
  if (health.isSuccess) status = `API: ${health.data.status ?? "unknown"}`;
  if (health.isError) status = "API unreachable";

  return (
    <section className="rounded-card border border-border bg-surface p-6">
      <h1 className="text-h1">Attendance planner</h1>
      <p className="mt-2 text-text-muted">The web app is being built.</p>
      <p role="status" className="mt-4 text-small">
        {status}
      </p>
    </section>
  );
}

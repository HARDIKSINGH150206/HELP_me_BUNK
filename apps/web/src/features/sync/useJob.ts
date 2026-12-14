import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";

export const POLL_MS = 2000; // UI-UX §4.3
export const GIVE_UP_MS = 150_000; // one 30 s retry plus ERP timeouts can pass 90 s

export type JobView =
  | { state: "running"; status: "queued" | "running" }
  | { state: "succeeded" }
  | { state: "failed"; code: string | null }
  | { state: "timeout" };

/** Polls `GET /sync/{job_id}` every 2 s until it ends, giving up 150 s after the
    job id first appears. */
export function useJob(jobId: string | null): JobView | null {
  const [timedOutFor, setTimedOutFor] = useState<string | null>(null);
  const timedOut = jobId !== null && timedOutFor === jobId;
  const query = useQuery({
    queryKey: ["job", jobId],
    enabled: jobId !== null && !timedOut,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/sync/{job_id}", {
          params: { path: { job_id: jobId ?? "" } },
        }),
      ),
    refetchInterval: (q) => {
      const status = q.state.data?.status;
      return status === "succeeded" || status === "failed" ? false : POLL_MS;
    },
    retry: 2,
  });
  useEffect(() => {
    if (jobId === null) return;
    const timer = setTimeout(() => {
      setTimedOutFor(jobId);
    }, GIVE_UP_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [jobId]);

  if (jobId === null) return null;
  const job = query.data;
  if (job?.status === "succeeded") return { state: "succeeded" };
  if (job?.status === "failed")
    return { state: "failed", code: job.error_code };
  if (timedOut || query.isError) return { state: "timeout" };
  return {
    state: "running",
    status: job?.status === "running" ? "running" : "queued",
  };
}

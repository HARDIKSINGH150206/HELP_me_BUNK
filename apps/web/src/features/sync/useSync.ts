// Refreshing from the ERP on the dashboard (SRS SYNC-01/02/03, SYNC-10, ERP-08;
// UI-UX §4.4, §8): the freshness bar's state, Refresh, and the [token_only]
// password refresh.
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "@/api/client";
import { ApiError, unwrap } from "@/api/errors";
import type { Attendance } from "@/api/types";
import { type Freshness, useToast } from "@/components";
import { ERP_LINK_KEY } from "@/features/auth/session";
import { useErpLink } from "@/features/attendance/queries";
import { linkFailure, WRONG_ERP } from "@/features/onboarding/messages";
import { hoursSince, timeIst } from "@/lib/format";

import { useJob } from "./useJob";

const ERP_DOWN = new Set([
  "ERP_UNAVAILABLE",
  "ERP_RATE_LIMITED",
  "CIRCUIT_OPEN",
]);

export function useSync(attendance: Attendance | undefined) {
  const client = useQueryClient();
  const toast = useToast();
  const link = useErpLink();
  const [started, setStarted] = useState<string | null>(null);
  // An error from starting a sync (POST /sync or /erp/refresh), e.g. ERP_SESSION_EXPIRED.
  const [startError, setStartError] = useState<string | null>(null);
  // A sync we started, or the auto-sync GET /attendance reported (SYNC-10).
  const jobId = started ?? attendance?.syncing_job_id ?? null;
  const job = useJob(jobId);
  const jobFailure =
    job?.state === "failed"
      ? job.code
      : job?.state === "timeout"
        ? "JOB_TIMEOUT"
        : null;
  const failure = startError ?? jobFailure;

  // Once per finished job: reload the data and say how it went.
  const handled = useRef<string | null>(null);
  useEffect(() => {
    if (
      jobId === null ||
      job === null ||
      job.state === "running" ||
      handled.current === jobId
    ) {
      return;
    }
    handled.current = jobId;
    void client.invalidateQueries({ queryKey: ["attendance"] });
    void client.invalidateQueries({ queryKey: ["calendar"] });
    void client.invalidateQueries({ queryKey: ERP_LINK_KEY });
    if (job.state === "succeeded") {
      toast("Updated");
      return;
    }
    const code = job.state === "failed" ? job.code : "JOB_TIMEOUT";
    if (code === "ERP_AUTH_INVALID") toast(WRONG_ERP, "error");
    else if (
      code !== null &&
      !ERP_DOWN.has(code) &&
      code !== "ERP_SESSION_EXPIRED"
    ) {
      toast(linkFailure(code), "error");
    }
  }, [jobId, job, client, toast]);

  const start = useCallback(
    async (request: () => Promise<{ job_id: string }>) => {
      try {
        setStartError(null);
        const { job_id } = await request();
        setStarted(job_id);
      } catch (err) {
        if (err instanceof ApiError && err.code === "ERP_SESSION_EXPIRED") {
          setStartError(err.code);
          return;
        }
        toast(
          err instanceof Error
            ? err.message
            : "Something went wrong. Please try again.",
          "error",
        );
        throw err;
      }
    },
    [toast],
  );

  /** Refresh (POST /sync): 10-minute cooldown and ERP-08 come back as messages. */
  const refresh = useCallback(async () => {
    await start(() => unwrap(api.POST("/api/v1/sync"))).catch(() => undefined);
  }, [start]);

  /** [token_only] POST /erp/refresh with the ERP password (ERP-08). */
  const refreshWithPassword = useCallback(
    (password: string) =>
      start(() =>
        unwrap(
          api.POST("/api/v1/erp/refresh", { body: { erp_password: password } }),
        ),
      ),
    [start],
  );

  let state: Freshness | null = null;
  if (attendance) {
    const expired =
      failure === "ERP_SESSION_EXPIRED" ||
      (link.data?.session_expired === true &&
        attendance.stale &&
        (failure === null || failure === "ERP_AUTH_INVALID"));
    if (job?.state === "running") state = { kind: "syncing" };
    else if (failure !== null && ERP_DOWN.has(failure))
      state = { kind: "erp_down" };
    else if (expired) state = { kind: "session_expired" };
    else if (attendance.synced_at === null) state = { kind: "syncing" };
    else if (attendance.stale)
      state = { kind: "stale", hours: hoursSince(attendance.synced_at) };
    else state = { kind: "normal", updatedAt: timeIst(attendance.synced_at) };
  }
  return { state, refresh, refreshWithPassword };
}

import { CircleAlert, Clock, KeyRound, Loader2, RefreshCw } from "lucide-react";

import { cx } from "@/lib/cx";
import { plural } from "@/lib/format";

import { Button } from "./Button";

export type Freshness =
  | { kind: "normal"; updatedAt: string }
  | { kind: "syncing" }
  | { kind: "stale"; hours: number }
  | { kind: "erp_down" }
  | { kind: "session_expired" };

export interface FreshnessBarProps {
  state: Freshness;
  onRefresh?: () => void;
  /** [token_only] opens the ERP password dialog. */
  onEnterPassword?: () => void;
}

/** UI-UX §4.4: normal, syncing, stale, ERP down, session expired. Sync status is
    announced (`role="status"`, §10). */
export function FreshnessBar({ state, onRefresh, onEnterPassword }: FreshnessBarProps) {
  const refresh = onRefresh ? (
    <Button variant="ghost" icon={<RefreshCw aria-hidden="true" size={20} />} onClick={onRefresh}>
      Refresh
    </Button>
  ) : null;
  const tone =
    state.kind === "stale"
      ? "border-edge bg-edge-bg text-edge"
      : state.kind === "erp_down"
        ? "border-below bg-below-bg text-below"
        : "border-border bg-surface text-text";
  return (
    <div
      role="status"
      className={cx(
        "flex min-h-11 flex-wrap items-center justify-between gap-2 rounded-card border px-4 py-1",
        tone,
      )}
    >
      {state.kind === "normal" ? (
        <>
          <span className="inline-flex items-center gap-2 text-small">
            <Clock aria-hidden="true" size={20} />
            Updated {state.updatedAt}
          </span>
          {refresh}
        </>
      ) : null}
      {state.kind === "syncing" ? (
        <span className="inline-flex items-center gap-2 text-small">
          <Loader2 aria-hidden="true" size={20} className="animate-spin" />
          Syncing…
        </span>
      ) : null}
      {state.kind === "stale" ? (
        <>
          <span className="inline-flex items-center gap-2 text-small">
            <Clock aria-hidden="true" size={20} />
            Data is {plural(state.hours, "hour")} old
          </span>
          {refresh}
        </>
      ) : null}
      {state.kind === "erp_down" ? (
        <span className="inline-flex items-center gap-2 text-small">
          <CircleAlert aria-hidden="true" size={20} />
          The college ERP isn&apos;t responding. Showing your last saved data.
        </span>
      ) : null}
      {state.kind === "session_expired" ? (
        <>
          <span className="inline-flex items-center gap-2 text-small">
            <KeyRound aria-hidden="true" size={20} />
            Enter your ERP password to refresh
          </span>
          {onEnterPassword ? (
            <Button variant="secondary" onClick={onEnterPassword}>
              Enter password
            </Button>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

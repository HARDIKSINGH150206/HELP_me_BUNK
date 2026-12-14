import { cx } from "@/lib/cx";

export interface ProgressBarProps {
  /** The API's percentage in tenths (743 = 74.3%); null when there are no classes. */
  tenths: number | null;
  /** The API's display string, e.g. "74.3%". */
  label: string;
  target: number;
  tone?: "ok" | "edge" | "below" | "none";
  className?: string;
}

const FILL = { ok: "bg-ok", edge: "bg-edge", below: "bg-below", none: "bg-border" };

/** UI-UX §7: the current % with a target marker; `role="meter"` (§10). */
export function ProgressBar({ tenths, label, target, tone = "none", className }: ProgressBarProps) {
  const width = tenths === null ? 0 : Math.min(100, tenths / 10);
  return (
    <div
      role="meter"
      aria-label="Attendance"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={tenths === null ? undefined : tenths / 10}
      aria-valuetext={`${label}, target ${String(target)}%`}
      className={cx("relative h-2 w-full rounded-full bg-bg", className)}
    >
      <div className={cx("h-full rounded-full", FILL[tone])} style={{ width: `${String(width)}%` }} />
      <div
        aria-hidden="true"
        data-testid="target-marker"
        className="absolute -top-1 h-4 w-0.5 bg-text"
        style={{ left: `${String(target)}%` }}
      />
    </div>
  );
}

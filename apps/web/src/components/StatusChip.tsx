import { CircleAlert, CircleCheck, CircleMinus, TriangleAlert } from "lucide-react";

import type { Status } from "@/api/types";
import { cx } from "@/lib/cx";

const STYLE: Record<Status, { label: string; className: string; Icon: typeof CircleCheck }> = {
  OK: { label: "OK", className: "bg-ok-bg text-ok", Icon: CircleCheck },
  EDGE: { label: "EDGE", className: "bg-edge-bg text-edge", Icon: TriangleAlert },
  BELOW: { label: "BELOW", className: "bg-below-bg text-below", Icon: CircleAlert },
  NO_CLASSES: {
    label: "NO CLASSES",
    className: "bg-bg text-text-muted border border-border",
    Icon: CircleMinus,
  },
};

/** UI-UX §7: icon plus text, so colour is never the only signal (§10). */
export function StatusChip({ status, className }: { status: Status; className?: string }) {
  const { label, className: tone, Icon } = STYLE[status];
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-caption whitespace-nowrap",
        tone,
        className,
      )}
    >
      <Icon aria-hidden="true" size={14} />
      {label}
    </span>
  );
}

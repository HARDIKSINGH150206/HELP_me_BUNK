import { CircleAlert, Info, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

import { cx } from "@/lib/cx";

export type BannerTone = "info" | "warning" | "error";

const TONES = {
  info: { className: "border-border bg-surface text-text", Icon: Info },
  warning: { className: "border-edge bg-edge-bg text-edge", Icon: TriangleAlert },
  error: { className: "border-below bg-below-bg text-below", Icon: CircleAlert },
};

/** UI-UX §7: info, warning, error. Errors are announced (`role="alert"`). */
export function Banner({
  tone = "info",
  children,
  action,
}: {
  tone?: BannerTone;
  children: ReactNode;
  action?: ReactNode;
}) {
  const { className, Icon } = TONES[tone];
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cx("flex flex-wrap items-center gap-3 rounded-card border px-4 py-3", className)}
    >
      <Icon aria-hidden="true" size={20} className="shrink-0" />
      <div className="flex-1 text-small">{children}</div>
      {action}
    </div>
  );
}

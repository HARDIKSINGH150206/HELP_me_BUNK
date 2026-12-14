import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

/** UI-UX §7: an icon, one sentence, one action. */
export function EmptyState({
  icon: Icon,
  message,
  action,
}: {
  icon: LucideIcon;
  message: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-card border border-border bg-surface px-6 py-10 text-center">
      <Icon aria-hidden="true" size={32} className="text-text-muted" />
      <p className="text-body">{message}</p>
      {action}
    </div>
  );
}

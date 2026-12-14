import { cx } from "@/lib/cx";

/** UI-UX §7, §8: grey placeholders shaped like what is loading (no page spinners). */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cx("animate-pulse rounded-input bg-border", className)} />;
}

/** A subject card's shape (UI-UX §4.4). The list wrapper announces "Loading". */
export function SubjectCardSkeleton() {
  return (
    <div aria-hidden="true" className="rounded-card border border-border bg-surface p-4">
      <Skeleton className="h-5 w-2/3" />
      <Skeleton className="mt-2 h-4 w-1/4" />
      <Skeleton className="mt-4 h-7 w-1/3" />
      <Skeleton className="mt-3 h-2 w-full" />
      <Skeleton className="mt-3 h-4 w-1/2" />
    </div>
  );
}

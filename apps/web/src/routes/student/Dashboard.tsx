import { BookOpen } from "lucide-react";
import { useState } from "react";

import {
  Banner,
  Button,
  EmptyState,
  LoadError,
  FreshnessBar,
  Skeleton,
  SubjectCard,
  SubjectCardSkeleton,
  TodayStrip,
} from "@/components";
import { useAttendance, useErpLink, useToday } from "@/features/attendance/queries";
import { PasswordDialog } from "@/features/sync/PasswordDialog";
import { useSync } from "@/features/sync/useSync";
import { percentLabel, plural } from "@/lib/format";
import { usePageTitle } from "@/lib/usePageTitle";

/** UI-UX §4.4: freshness, summary, today, then one card per subject in the API's order. */
export function Dashboard() {
  usePageTitle("Dashboard");
  const attendance = useAttendance();
  const today = useToday();
  const sync = useSync(attendance.data);
  const link = useErpLink();
  // UI-UX §8 ERP_AUTH_INVALID: the ERP refused the stored password (ERP-10); a refresh
  // with the new password re-links (A-49).
  const relink = link.data?.status === "invalid";
  const [asking, setAsking] = useState(false);

  if (attendance.isError) {
    return (
      <>
        <h1 className="sr-only">Dashboard</h1>
        <LoadError onRetry={attendance.refetch} />
      </>
    );
  }
  const data = attendance.data;
  const attention = data?.subjects.filter(
    (s) => s.status === "BELOW" || s.status === "EDGE",
  );
  return (
    <div className="flex flex-col gap-6">
      <h1 className="sr-only">Dashboard</h1>
      {relink ? (
        <Banner
          tone="error"
          action={
            <Button
              variant="secondary"
              onClick={() => {
                setAsking(true);
              }}
            >
              Re-link
            </Button>
          }
        >
          Your ERP password has changed. Re-link your ERP account.
        </Banner>
      ) : null}
      {sync.state ? (
        <FreshnessBar
          state={sync.state}
          onRefresh={() => void sync.refresh()}
          onEnterPassword={() => {
            setAsking(true);
          }}
        />
      ) : (
        <Skeleton className="h-11 w-full" />
      )}
      {!data ? (
        <div
          aria-busy="true"
          aria-label="Loading"
          className="grid gap-4 md:grid-cols-2"
        >
          <SubjectCardSkeleton />
          <SubjectCardSkeleton />
        </div>
      ) : data.synced_at === null ? (
        <FirstSync />
      ) : data.subjects.length === 0 ? (
        <EmptyState
          icon={BookOpen}
          message="No subjects found for this semester yet."
        />
      ) : (
        <>
          <section aria-label="Summary">
            <p className="text-h2">
              {attention && attention.length > 0
                ? `${plural(attention.length, "subject")} need${attention.length === 1 ? "s" : ""} attention`
                : "All subjects on track"}
            </p>
            <p className="text-small text-text-muted">
              Overall (for information): {percentLabel(data.overall_percent)}
            </p>
          </section>
          {today.data ? (
            <TodayStrip today={today.data} />
          ) : (
            <Skeleton className="h-11 w-full" />
          )}
          <section aria-label="Subjects" className="grid gap-4 md:grid-cols-2">
            {data.subjects.map((s) => (
              <SubjectCard
                key={s.subject_id}
                subject={s}
                target={data.target_pct}
              />
            ))}
          </section>
        </>
      )}
      <PasswordDialog
        open={asking}
        onClose={() => {
          setAsking(false);
        }}
        onSubmit={sync.refreshWithPassword}
      />
    </div>
  );
}

/** UI-UX §8 "First sync running". */
function FirstSync() {
  return (
    <section
      aria-label="Getting your attendance"
      className="rounded-card border border-border bg-surface p-4"
    >
      <p className="text-h2">Getting your attendance…</p>
      <ul className="mt-2 list-disc pl-5 text-small text-text-muted">
        <li>Signing in to the ERP</li>
        <li>Reading attendance</li>
        <li>Reading your class calendar</li>
      </ul>
    </section>
  );
}

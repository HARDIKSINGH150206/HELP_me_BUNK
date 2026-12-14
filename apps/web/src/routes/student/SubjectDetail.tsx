import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import type { Simulated, Subject } from "@/api/types";
import {
  Banner,
  EmptyState,
  Skeleton,
  Sparkline,
  StatusChip,
  Stepper,
} from "@/components";
import {
  useAttendance,
  useCalendar,
  useHistory,
  useSemester,
} from "@/features/attendance/queries";
import {
  actionLine,
  addDays,
  clockIst,
  dateIst,
  dayLabel,
  plural,
  todayIst,
} from "@/lib/format";
import { usePageTitle } from "@/lib/usePageTitle";

export const SIMULATE_DEBOUNCE_MS = 300; // UI-UX §4.5
const SIMULATE_MAX = 10;

/** UI-UX §4.5: numbers on the left, upcoming classes and history on the right (≥1024 px). */
export function SubjectDetail() {
  const { id = "" } = useParams();
  const attendance = useAttendance();
  const subject = attendance.data?.subjects.find((s) => s.subject_id === id);
  usePageTitle(subject?.name ?? "Subject");

  if (attendance.isError) {
    return (
      <Banner tone="error">Something went wrong. Please try again.</Banner>
    );
  }
  if (!attendance.data) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading"
        className="flex flex-col gap-3"
      >
        <Skeleton className="h-8 w-2/3" />
        <Skeleton className="h-16 w-1/3" />
      </div>
    );
  }
  if (!subject) {
    return (
      <EmptyState
        icon={ArrowLeft}
        message="That subject isn't on your list."
        action={
          <Link to="/dashboard" className="text-primary underline">
            Back to the dashboard
          </Link>
        }
      />
    );
  }
  const target = attendance.data.target_pct;
  return (
    <div className="flex flex-col gap-6">
      <Link
        to="/dashboard"
        className="inline-flex min-h-11 items-center gap-2 text-small text-primary"
      >
        <ArrowLeft aria-hidden="true" size={20} />
        Dashboard
      </Link>
      <header className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-h1">{subject.name}</h1>
          <p className="text-small text-text-muted">{subject.course_code}</p>
        </div>
        <StatusChip status={subject.status} />
      </header>
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="flex flex-col gap-6">
          <section aria-label="Attendance">
            <p className="text-display">
              {subject.status === "NO_CLASSES" ? "-" : subject.percent}
            </p>
            <p className="text-body text-text-muted">
              {String(subject.present)} of {String(subject.total)} attended
            </p>
            <p className="mt-1 text-body">
              {actionLine(
                subject.status,
                subject.can_skip_now,
                subject.must_attend,
                target,
              )}
            </p>
          </section>
          <Outlook subject={subject} target={target} />
        </div>
        <div className="flex flex-col gap-6">
          <Upcoming subjectId={subject.subject_id} />
          <History courseCode={subject.course_code} target={target} />
        </div>
      </div>
    </div>
  );
}

/** Simulate and "This semester" (UI-UX §4.5; ATT-02, ATT-03). */
function Outlook({ subject, target }: { subject: Subject; target: number }) {
  const semester = useSemester();
  const projection = semester.data?.subjects.find(
    (s) => s.subject_id === subject.subject_id,
  );
  const remaining = projection?.remaining ?? null; // null: not on the calendar
  const max =
    remaining === null ? SIMULATE_MAX : Math.min(SIMULATE_MAX, remaining);
  return (
    <>
      {semester.data && max > 0 ? (
        <Simulate subject={subject} max={max} />
      ) : null}
      <section aria-labelledby="semester" className="flex flex-col gap-1">
        <h2 id="semester" className="text-h2">
          This semester
        </h2>
        {!semester.data ? <Skeleton className="h-5 w-2/3" /> : null}
        {semester.data?.projection_status === "TERM_NOT_SET" ? (
          <p className="text-body">Semester dates not set yet.</p>
        ) : null}
        {semester.data?.projection_status === "NOT_ENOUGH_TIMETABLE_DATA" ? (
          <p className="text-body">Not enough timetable data yet.</p>
        ) : null}
        {semester.data?.projection_status === "ESTIMATED" && projection ? (
          <>
            <p className="text-body">
              {projection.remaining === null
                ? "This subject isn't on your timetable yet."
                : projection.skips_left_semester === "CANNOT_RECOVER"
                  ? `Even attending every remaining class leaves you below ${String(target)}%`
                  : `About ${plural(projection.remaining, "class", "classes")} left · you can skip about ${String(projection.skips_left_semester ?? 0)} more`}
            </p>
            <p className="text-small text-text-muted">
              Estimated from your weekly timetable
            </p>
          </>
        ) : null}
      </section>
    </>
  );
}

function afterLine(r: Simulated): string {
  const tail =
    r.status_after === "BELOW"
      ? r.recovery_possible === false
        ? "can't recover before the semester ends"
        : `attend ${String(r.must_attend_after)} to recover`
      : r.status_after === "EDGE"
        ? "no skips left"
        : `can still skip ${String(r.can_skip_after)}`;
  return `After: ${r.after_percent} · ${r.status_after} · ${tail}`;
}

/** "Skip next [n] class(es)" → POST /attendance/simulate, debounced 300 ms (UI-UX §4.5). */
function Simulate({ subject, max }: { subject: Subject; max: number }) {
  const [count, setCount] = useState(1);
  const [debounced, setDebounced] = useState(1);
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebounced(count);
    }, SIMULATE_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [count]);
  const result = useQuery({
    queryKey: ["simulate", subject.subject_id, debounced],
    queryFn: () =>
      unwrap(
        api.POST("/api/v1/attendance/simulate", {
          body: { subject_id: subject.subject_id, count: debounced },
        }),
      ),
  });
  const row = result.data?.results.find(
    (r) => r.subject_id === subject.subject_id,
  );
  return (
    <section aria-labelledby="simulate" className="flex flex-col gap-2">
      <h2 id="simulate" className="text-h2">
        Simulate
      </h2>
      <Stepper
        label="Skip next"
        value={Math.min(count, max)}
        min={1}
        max={max}
        onChange={setCount}
        unit="class(es)"
      />
      <p role="status" className="min-h-6 text-body">
        {row ? afterLine(row) : null}
        {result.isError ? "Couldn't work that out. Please try again." : null}
      </p>
    </section>
  );
}

/** The next 7 days from the calendar (UI-UX §4.5). */
function Upcoming({ subjectId }: { subjectId: string }) {
  const from = todayIst();
  const calendar = useCalendar(from, addDays(from, 6));
  const classes =
    calendar.data?.classes.filter((c) => c.subject_id === subjectId) ?? [];
  return (
    <section aria-labelledby="upcoming" className="flex flex-col gap-2">
      <h2 id="upcoming" className="text-h2">
        Upcoming classes
      </h2>
      {!calendar.data ? <Skeleton className="h-16 w-full" /> : null}
      {calendar.data && classes.length === 0 ? (
        <p className="text-small text-text-muted">
          No classes in the next 7 days.
        </p>
      ) : null}
      {classes.length > 0 ? (
        <ul className="flex flex-col gap-1 text-body">
          {classes.map((c) => (
            <li key={c.starts_at}>
              {dayLabel(dateIst(c.starts_at))} · {clockIst(c.starts_at)}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

/** Daily % this semester with the target line (UI-UX §4.5; ATT-05). */
function History({
  courseCode,
  target,
}: {
  courseCode: string;
  target: number;
}) {
  const history = useHistory();
  const points =
    history.data?.days.map(
      (d) =>
        d.subjects.find((s) => s.course_code === courseCode)?.percent_tenths ??
        null,
    ) ?? [];
  const known = points.filter((p): p is number => p !== null);
  const first = known[0];
  const last = known[known.length - 1];
  const label =
    first !== undefined && last !== undefined
      ? `Attendance from ${(first / 10).toFixed(1)}% to ${(last / 10).toFixed(1)}%, target ${String(target)}%`
      : "No history yet";
  return (
    <section aria-labelledby="history" className="flex flex-col gap-2">
      <h2 id="history" className="text-h2">
        History
      </h2>
      {!history.data ? <Skeleton className="h-12 w-full" /> : null}
      {history.data && known.length < 2 ? (
        <p className="text-small text-text-muted">Not enough history yet.</p>
      ) : null}
      {known.length >= 2 ? (
        <Sparkline points={points} target={target} label={label} />
      ) : null}
    </section>
  );
}

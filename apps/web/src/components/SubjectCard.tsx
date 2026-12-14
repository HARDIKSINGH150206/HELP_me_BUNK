import { Link } from "react-router";

import type { Subject } from "@/api/types";
import { actionLine, percentLabel } from "@/lib/format";

import { ProgressBar } from "./ProgressBar";
import { StatusChip } from "./StatusChip";

const TONE = { OK: "ok", EDGE: "edge", BELOW: "below", NO_CLASSES: "none" } as const;

/** UI-UX §4.4: name, code, status, %, "26 of 35", bar with target, action line.
    The whole card links to the subject detail. */
export function SubjectCard({ subject, target }: { subject: Subject; target: number }) {
  const s = subject;
  return (
    <Link
      to={`/subjects/${s.subject_id}`}
      className="block rounded-card border border-border bg-surface p-4 text-text no-underline hover:border-primary"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-h2">{s.name}</h3>
          <p className="text-small text-text-muted">{s.course_code}</p>
        </div>
        <StatusChip status={s.status} />
      </div>
      <div className="mt-3 flex items-baseline justify-between">
        <span className="text-h1">{percentLabel(s.percent)}</span>
        <span className="text-small text-text-muted">
          {String(s.present)} of {String(s.total)}
        </span>
      </div>
      <ProgressBar
        className="mt-2"
        tenths={s.percent_tenths}
        label={percentLabel(s.percent)}
        target={target}
        tone={TONE[s.status]}
      />
      <p className="mt-3 text-small">
        {actionLine(s.status, s.can_skip_now, s.must_attend, target)}
      </p>
    </Link>
  );
}

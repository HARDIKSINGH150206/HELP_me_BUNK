import type { Simulated } from "@/api/types";
import { percentLabel } from "@/lib/format";

import { StatusChip } from "./StatusChip";

/** "To recover" in words (UI-UX §4.6), from the API's fields. */
export function toRecover(r: Simulated): string {
  if (r.status_after !== "BELOW") return "-";
  if (r.recovery_possible === false) return "Not possible before semester end";
  return `Attend ${String(r.must_attend_after)}`;
}

/** UI-UX §4.6: one row per affected subject; stacked cards under 480 px (§11.4). */
export function ResultsTable({ results }: { results: Simulated[] }) {
  return (
    <>
      <table className="hidden w-full border-collapse text-left text-small min-[480px]:table">
        <thead>
          <tr className="border-b border-border text-text-muted">
            <th scope="col" className="py-2 pr-3 font-semibold">Subject</th>
            <th scope="col" className="py-2 pr-3 font-semibold">Classes missed</th>
            <th scope="col" className="py-2 pr-3 font-semibold">Now</th>
            <th scope="col" className="py-2 pr-3 font-semibold">After</th>
            <th scope="col" className="py-2 pr-3 font-semibold">Status after</th>
            <th scope="col" className="py-2 font-semibold">To recover</th>
          </tr>
        </thead>
        <tbody>
          {results.map((r) => (
            <tr key={r.subject_id} className="border-b border-border">
              <th scope="row" className="py-2 pr-3 font-semibold">{r.name}</th>
              <td className="py-2 pr-3">{r.classes_missed}</td>
              <td className="py-2 pr-3">{percentLabel(r.before_percent)}</td>
              <td className="py-2 pr-3">{percentLabel(r.after_percent)}</td>
              <td className="py-2 pr-3"><StatusChip status={r.status_after} /></td>
              <td className="py-2">{toRecover(r)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="flex flex-col gap-3 min-[480px]:hidden" aria-label="Plan results">
        {results.map((r) => (
          <li key={r.subject_id} className="rounded-card border border-border bg-surface p-4">
            <div className="flex items-start justify-between gap-2">
              <span className="font-semibold">{r.name}</span>
              <StatusChip status={r.status_after} />
            </div>
            <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-small">
              <dt className="text-text-muted">Classes missed</dt>
              <dd>{r.classes_missed}</dd>
              <dt className="text-text-muted">Now → after</dt>
              <dd>
                {percentLabel(r.before_percent)} → {percentLabel(r.after_percent)}
              </dd>
              <dt className="text-text-muted">To recover</dt>
              <dd>{toRecover(r)}</dd>
            </dl>
          </li>
        ))}
      </ul>
    </>
  );
}

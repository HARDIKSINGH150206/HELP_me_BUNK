import { useQuery } from "@tanstack/react-query";
import { CalendarCheck } from "lucide-react";
import { useState } from "react";

import { api } from "@/api/client";
import { ApiError, unwrap } from "@/api/errors";
import {
  Banner,
  Button,
  type DateRange,
  DateRangePicker,
  EmptyState,
  ResultsTable,
  Skeleton,
} from "@/components";
import { useSemester } from "@/features/attendance/queries";
import { type Preset, PRESETS, presetRange } from "@/features/plan/presets";
import { dayLabel, dayMonth, daysInclusive, plural, todayIst } from "@/lib/format";
import { usePageTitle } from "@/lib/usePageTitle";

export const MAX_DAYS = 31; // SRS ATT-03

/** UI-UX §9 words for a custom range, checked before asking the API. */
export function rangeError(range: DateRange, today: string, end: string | null): string | null {
  if (range.from === "" || range.to === "") return null;
  const between = end
    ? `Pick dates between ${dayMonth(today)} and ${dayMonth(end)}.`
    : "Pick dates from today on.";
  if (range.from < today || (end !== null && range.to > end)) return between;
  if (range.to < range.from) return "The last day can't be before the first.";
  if (daysInclusive(range.from, range.to) > MAX_DAYS) return "Choose up to 31 days.";
  return null;
}

/** The API's range reasons in the same words (ATT-03 validation). */
function apiRangeError(err: unknown, today: string, end: string | null): string {
  if (err instanceof ApiError && err.code === "VALIDATION_ERROR") {
    const reason = Object.values(err.fields)[0];
    if (reason === "range_too_long") return "Choose up to 31 days.";
    if (reason === "after_semester_end" || reason === "in_past") {
      return end ? `Pick dates between ${dayMonth(today)} and ${dayMonth(end)}.` : err.message;
    }
    return err.message;
  }
  return "Something went wrong. Please try again.";
}

/** UI-UX §4.6: pick days off, see each affected subject before and after. */
export function Plan() {
  usePageTitle("Plan");
  const today = todayIst();
  const semester = useSemester();
  const end = semester.data?.semester_end ?? null;
  const [preset, setPreset] = useState<Preset | "custom">("today");
  const [custom, setCustom] = useState<DateRange>({ from: "", to: "" });

  const range = preset === "custom" ? custom : presetRange(preset, today);
  const localError = preset === "custom" ? rangeError(custom, today, end) : null;
  const ready = range.from !== "" && range.to !== "" && localError === null;

  const plan = useQuery({
    queryKey: ["plan", range.from, range.to],
    enabled: ready,
    queryFn: () =>
      unwrap(
        api.POST("/api/v1/attendance/simulate", { body: { from: range.from, to: range.to } }),
      ),
    retry: false,
  });

  const span = !ready
    ? ""
    : range.from === range.to
      ? dayLabel(range.from)
      : `${dayLabel(range.from)} – ${dayLabel(range.to)}`;
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-h1">Plan</h1>
      <div role="group" aria-label="Days off" className="flex flex-wrap gap-2">
        {[...PRESETS, { key: "custom" as const, label: "Custom" }].map(({ key, label }) => (
          <Button
            key={key}
            variant={preset === key ? "primary" : "secondary"}
            aria-pressed={preset === key}
            onClick={() => {
              setPreset(key);
            }}
            className="rounded-full"
          >
            {label}
          </Button>
        ))}
      </div>
      {preset === "custom" ? (
        <DateRangePicker
          value={custom}
          onChange={setCustom}
          min={today}
          max={end ?? undefined}
          error={localError ?? undefined}
        />
      ) : null}
      {ready ? (
        <section aria-labelledby="results" className="flex flex-col gap-4">
          <h2 id="results" className="text-h2">
            {span}
          </h2>
          {plan.isPending ? (
            <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-2">
              <Skeleton className="h-5 w-1/2" />
              <Skeleton className="h-24 w-full" />
            </div>
          ) : null}
          {plan.isError ? (
            <Banner tone="error">{apiRangeError(plan.error, today, end)}</Banner>
          ) : null}
          {plan.data?.results.length === 0 ? (
            <EmptyState icon={CalendarCheck} message="No classes on these days." />
          ) : null}
          {plan.data && plan.data.results.length > 0 ? (
            <>
              <p className="text-body font-semibold">
                Safe: {String(plan.data.summary.stay_ok)} of{" "}
                {plural(plan.data.summary.total_affected, "subject")} stay above{" "}
                {String(plan.data.target_pct)}%.
              </p>
              <ResultsTable results={plan.data.results} />
              {plan.data.projection_status === "TERM_NOT_SET" ? (
                <p className="text-small text-text-muted">
                  Recovery: Semester dates not set yet.
                </p>
              ) : null}
              {plan.data.projection_status === "NOT_ENOUGH_TIMETABLE_DATA" ? (
                <p className="text-small text-text-muted">
                  Recovery: Not enough timetable data yet.
                </p>
              ) : null}
            </>
          ) : null}
          {plan.data?.unaffected.length ? (
            <div>
              <h3 className="text-small font-semibold text-text-muted">Not affected</h3>
              <ul className="mt-1 flex flex-wrap gap-2 text-small">
                {plan.data.unaffected.map((s) => (
                  <li key={s.subject_id} className="rounded-full border border-border px-3 py-1">
                    {s.name}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

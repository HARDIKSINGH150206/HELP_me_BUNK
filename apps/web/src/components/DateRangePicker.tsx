import { useId } from "react";

export interface DateRange {
  from: string; // YYYY-MM-DD
  to: string;
}

export interface DateRangePickerProps {
  value: DateRange;
  onChange: (value: DateRange) => void;
  /** Semester bounds (UI-UX §7): earliest and latest allowed day. */
  min?: string | undefined;
  max?: string | undefined;
  error?: string | undefined;
}

/** UI-UX §7: two native date inputs, limited to the semester. The API checks the
    range too (max 31 days); this only guides the picker. */
export function DateRangePicker({ value, onChange, min, max, error }: DateRangePickerProps) {
  const id = useId();
  const errorId = error ? `${id}-error` : undefined;
  const field = (which: "from" | "to", label: string) => (
    <div className="flex flex-1 flex-col gap-1">
      <label htmlFor={`${id}-${which}`} className="text-small font-semibold">
        {label}
      </label>
      <input
        id={`${id}-${which}`}
        type="date"
        value={value[which]}
        min={which === "to" && value.from ? value.from : min}
        max={max}
        aria-describedby={errorId}
        aria-invalid={error ? true : undefined}
        onChange={(e) => {
          onChange({ ...value, [which]: e.currentTarget.value });
        }}
        className="min-h-11 rounded-input border border-border bg-surface px-3 text-body"
      />
    </div>
  );
  return (
    <fieldset className="flex flex-col gap-1">
      <legend className="sr-only">Dates</legend>
      <div className="flex flex-col gap-3 sm:flex-row">
        {field("from", "From")}
        {field("to", "To")}
      </div>
      {error ? (
        <p id={errorId} className="text-small text-below">
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}

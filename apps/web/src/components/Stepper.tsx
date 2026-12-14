import { Minus, Plus } from "lucide-react";
import { useId } from "react";

export interface StepperProps {
  label: string;
  value: number;
  min: number;
  max: number;
  onChange: (value: number) => void;
  /** Text after the number, e.g. "class(es)" or "%". */
  unit?: string;
}

/** UI-UX §7: a number with − / + buttons (target %, simulate count). Typed values are
    clamped to [min, max]. */
export function Stepper({ label, value, min, max, onChange, unit }: StepperProps) {
  const id = useId();
  const set = (n: number) => {
    if (Number.isFinite(n)) onChange(Math.min(max, Math.max(min, Math.round(n))));
  };
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-small font-semibold">
        {label}
      </label>
      <div className="flex items-center gap-2">
        <button
          type="button"
          aria-label={`Decrease ${label}`}
          disabled={value <= min}
          onClick={() => {
            set(value - 1);
          }}
          className="flex size-11 items-center justify-center rounded-input border border-border bg-surface disabled:opacity-50"
        >
          <Minus aria-hidden="true" size={20} />
        </button>
        <input
          id={id}
          type="number"
          inputMode="numeric"
          min={min}
          max={max}
          value={value}
          onChange={(e) => {
            set(e.currentTarget.valueAsNumber);
          }}
          className="min-h-11 w-20 rounded-input border border-border bg-surface px-3 text-center text-body"
        />
        <button
          type="button"
          aria-label={`Increase ${label}`}
          disabled={value >= max}
          onClick={() => {
            set(value + 1);
          }}
          className="flex size-11 items-center justify-center rounded-input border border-border bg-surface disabled:opacity-50"
        >
          <Plus aria-hidden="true" size={20} />
        </button>
        {unit ? <span className="text-body text-text-muted">{unit}</span> : null}
      </div>
    </div>
  );
}

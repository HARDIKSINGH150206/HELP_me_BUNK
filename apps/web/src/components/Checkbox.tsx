import { type InputHTMLAttributes, type ReactNode, useId } from "react";

import { cx } from "@/lib/cx";

export interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  label: ReactNode;
  error?: string;
}

/** UI-UX §7: used for consent; the whole label is clickable. */
export function Checkbox({ label, error, id, className, ...rest }: CheckboxProps) {
  const auto = useId();
  const inputId = id ?? auto;
  const errorId = error ? `${inputId}-error` : undefined;
  return (
    <div className={cx("flex flex-col gap-1", className)}>
      <label htmlFor={inputId} className="flex min-h-11 cursor-pointer items-start gap-3 py-2">
        <input
          id={inputId}
          type="checkbox"
          aria-describedby={errorId}
          aria-invalid={error ? true : undefined}
          className="mt-0.5 size-5 shrink-0 accent-primary"
          {...rest}
        />
        <span className="text-body">{label}</span>
      </label>
      {error ? (
        <p id={errorId} className="text-small text-below">
          {error}
        </p>
      ) : null}
    </div>
  );
}

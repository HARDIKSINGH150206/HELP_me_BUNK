import { Eye, EyeOff } from "lucide-react";
import { type InputHTMLAttributes, type ReactNode, useId, useState } from "react";

import { cx } from "@/lib/cx";

export interface TextFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "id"> {
  label: string;
  helper?: string | undefined;
  error?: string | undefined;
  id?: string | undefined;
  /** A control shown inside the input's right edge (the password toggle). */
  trailing?: ReactNode;
}

/** UI-UX §7: label above, helper and error below, tied with `aria-describedby`. */
export function TextField({
  label,
  helper,
  error,
  id,
  trailing,
  className,
  ...rest
}: TextFieldProps) {
  const auto = useId();
  const inputId = id ?? auto;
  const helperId = helper ? `${inputId}-helper` : undefined;
  const errorId = error ? `${inputId}-error` : undefined;
  const describedBy = [errorId, helperId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cx("flex flex-col gap-1", className)}>
      <label htmlFor={inputId} className="text-small font-semibold">
        {label}
      </label>
      <div className="relative">
        <input
          id={inputId}
          aria-describedby={describedBy}
          aria-invalid={error ? true : undefined}
          className={cx(
            "min-h-11 w-full rounded-input border bg-surface px-3 text-body text-text",
            error ? "border-below" : "border-border",
            trailing ? "pr-12" : null,
          )}
          {...rest}
        />
        {trailing ? <div className="absolute inset-y-0 right-0 flex">{trailing}</div> : null}
      </div>
      {error ? (
        <p id={errorId} className="text-small text-below">
          {error}
        </p>
      ) : null}
      {helper ? (
        <p id={helperId} className="text-small text-text-muted">
          {helper}
        </p>
      ) : null}
    </div>
  );
}

/** A TextField with a show/hide toggle (UI-UX §4.3). */
export function PasswordField(props: Omit<TextFieldProps, "type" | "trailing">) {
  const [shown, setShown] = useState(false);
  const auto = useId();
  const id = props.id ?? auto;
  const toggle = (
    <button
      type="button"
      onClick={() => {
        setShown((s) => !s);
      }}
      aria-label={shown ? "Hide password" : "Show password"}
      aria-pressed={shown}
      aria-controls={id}
      className="flex min-h-11 min-w-11 items-center justify-center rounded-input text-text-muted"
    >
      {shown ? <EyeOff aria-hidden="true" size={20} /> : <Eye aria-hidden="true" size={20} />}
    </button>
  );
  return <TextField {...props} id={id} type={shown ? "text" : "password"} trailing={toggle} />;
}

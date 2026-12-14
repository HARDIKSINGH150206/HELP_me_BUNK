import { CircleAlert } from "lucide-react";
import { useEffect, useRef } from "react";

export interface ErrorSummaryProps {
  /** `[input id, message]` for each field error. */
  errors: [string, string][];
  /** A form-level message (e.g. "Wrong username or password."). */
  message?: string | null;
  /** Changes on every submit, so the summary takes focus again (UI-UX §10). */
  focusKey: number;
}

/** UI-UX §10: the error summary, focused on submit, each error linking to its field. */
export function ErrorSummary({ errors, message, focusKey }: ErrorSummaryProps) {
  const ref = useRef<HTMLDivElement>(null);
  const show = errors.length > 0 || Boolean(message);
  useEffect(() => {
    if (show && focusKey > 0) ref.current?.focus();
  }, [show, focusKey]);
  if (!show) return null;
  return (
    <div
      ref={ref}
      tabIndex={-1}
      role="alert"
      className="rounded-card border border-below bg-below-bg px-4 py-3 text-below"
    >
      <p className="flex items-center gap-2 text-small font-semibold">
        <CircleAlert aria-hidden="true" size={20} />
        {message ?? "Please fix the following:"}
      </p>
      {errors.length > 0 ? (
        <ul className="mt-1 list-disc pl-9 text-small">
          {errors.map(([id, text]) => (
            <li key={id}>
              <a
                href={`#${id}`}
                className="underline"
                onClick={(e) => {
                  e.preventDefault();
                  document.getElementById(id)?.focus();
                }}
              >
                {text}
              </a>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

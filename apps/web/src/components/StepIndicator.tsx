import { Check } from "lucide-react";

import { cx } from "@/lib/cx";

/** UI-UX §4.3, §7: "1 of 3" with the step names; the current one is marked for
    screen readers with `aria-current`. */
export function StepIndicator({ steps, current }: { steps: string[]; current: number }) {
  return (
    <nav aria-label="Progress">
      <p className="text-small text-text-muted">
        Step {current + 1} of {steps.length}
      </p>
      <ol className="mt-2 flex gap-2">
        {steps.map((name, i) => (
          <li
            key={name}
            aria-current={i === current ? "step" : undefined}
            className={cx(
              "flex flex-1 items-center gap-1 border-t-4 pt-2 text-caption",
              i < current && "border-ok text-ok",
              i === current && "border-primary text-text",
              i > current && "border-border text-text-muted",
            )}
          >
            {i < current ? <Check aria-hidden="true" size={14} /> : null}
            {name}
          </li>
        ))}
      </ol>
    </nav>
  );
}

import { Loader2 } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";

import { cx } from "@/lib/cx";

export type ButtonVariant = "primary" | "secondary" | "danger" | "ghost";

const VARIANTS: Record<ButtonVariant, string> = {
  primary: "bg-primary text-on-primary border-transparent hover:opacity-90",
  secondary: "bg-surface text-text border-border hover:bg-bg",
  danger: "bg-below text-on-primary border-transparent hover:opacity-90",
  ghost: "bg-transparent text-primary border-transparent hover:bg-bg",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  /** Shows a spinner, keeps the label for screen readers and blocks clicks. */
  loading?: boolean;
  icon?: ReactNode;
}

/** UI-UX §7: four variants, a loading state, at least 44 px tall. */
export function Button({
  variant = "primary",
  loading = false,
  icon,
  disabled,
  className,
  children,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled === true || loading}
      aria-busy={loading || undefined}
      className={cx(
        "inline-flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-input border px-4 text-body font-semibold",
        "disabled:cursor-not-allowed disabled:opacity-60",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    >
      {loading ? <Loader2 aria-hidden="true" size={20} className="animate-spin" /> : icon}
      {children}
    </button>
  );
}

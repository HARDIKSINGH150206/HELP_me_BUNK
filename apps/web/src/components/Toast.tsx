import { CircleAlert, CircleCheck, X } from "lucide-react";
import { createContext, type ReactNode, use, useCallback, useMemo, useRef, useState } from "react";

import { cx } from "@/lib/cx";

type Tone = "success" | "error";
interface ToastItem {
  id: number;
  message: string;
  tone: Tone;
}

const ToastContext = createContext<((message: string, tone?: Tone) => void) | null>(null);
export const TOAST_MS = 5000;

/** UI-UX §7: toasts in a `role="status"` region (§10), gone after 5 seconds. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const next = useRef(0);
  const dismiss = useCallback((id: number) => {
    setItems((all) => all.filter((t) => t.id !== id));
  }, []);
  const show = useCallback(
    (message: string, tone: Tone = "success") => {
      const id = (next.current += 1);
      setItems((all) => [...all, { id, message, tone }]);
      setTimeout(() => {
        dismiss(id);
      }, TOAST_MS);
    },
    [dismiss],
  );
  const value = useMemo(() => show, [show]);
  return (
    <ToastContext value={value}>
      {children}
      <div
        role="status"
        aria-live="polite"
        className="fixed inset-x-4 bottom-4 z-50 flex flex-col items-center gap-2"
      >
        {items.map((t) => (
          <div
            key={t.id}
            className={cx(
              "flex w-full max-w-md items-center gap-2 rounded-card border bg-surface px-4 py-2 shadow-xl",
              t.tone === "error" ? "border-below text-below" : "border-border text-text",
            )}
          >
            {t.tone === "error" ? (
              <CircleAlert aria-hidden="true" size={20} />
            ) : (
              <CircleCheck aria-hidden="true" size={20} className="text-ok" />
            )}
            <span className="flex-1 text-small">{t.message}</span>
            <button
              type="button"
              aria-label="Dismiss"
              onClick={() => {
                dismiss(t.id);
              }}
              className="flex size-11 items-center justify-center text-text-muted"
            >
              <X aria-hidden="true" size={16} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext>
  );
}

export function useToast(): (message: string, tone?: Tone) => void {
  const show = use(ToastContext);
  if (show === null) throw new Error("useToast needs a ToastProvider");
  return show;
}

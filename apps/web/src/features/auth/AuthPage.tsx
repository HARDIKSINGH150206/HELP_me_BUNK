import type { ReactNode } from "react";

import { usePageTitle } from "@/lib/usePageTitle";

/** UI-UX §4.2: single-column forms, max-width 400 px. */
export function AuthPage({ title, children }: { title: string; children: ReactNode }) {
  usePageTitle(title);
  return (
    <div className="mx-auto flex max-w-[400px] flex-col gap-6">
      <h1 className="text-h1">{title}</h1>
      {children}
    </div>
  );
}

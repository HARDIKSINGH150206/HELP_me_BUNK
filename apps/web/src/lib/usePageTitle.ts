import { useEffect } from "react";

export const APP_NAME = "HELP-me-BUNK";

/** Sets the document title to "<Screen> · HELP-me-BUNK" (UI-UX §10). */
export function usePageTitle(screen: string): void {
  useEffect(() => {
    document.title = `${screen} · ${APP_NAME}`;
  }, [screen]);
}

import { Outlet } from "react-router";

import { APP_NAME } from "@/lib/usePageTitle";

export function RootLayout() {
  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:rounded-input focus:bg-surface focus:px-4 focus:py-2"
      >
        Skip to content
      </a>
      <header className="border-b border-border bg-surface">
        <div className="mx-auto flex h-14 max-w-[960px] items-center px-4 md:px-6">
          <span className="text-h2">{APP_NAME}</span>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto max-w-[960px] px-4 py-6 md:px-6">
        <Outlet />
      </main>
    </>
  );
}

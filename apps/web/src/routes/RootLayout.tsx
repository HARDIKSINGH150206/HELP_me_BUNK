import { CalendarRange, House, Settings } from "lucide-react";
import { NavLink, Outlet } from "react-router";

import { Banner } from "@/components";
import { useMe } from "@/features/auth/session";
import { cx } from "@/lib/cx";
import { APP_NAME } from "@/lib/usePageTitle";
import { useOnline } from "@/lib/useOnline";

const NAV = [
  { to: "/dashboard", label: "Home", Icon: House },
  { to: "/plan", label: "Plan", Icon: CalendarRange },
  { to: "/settings", label: "Settings", Icon: Settings },
];

/** UI-UX §3: a top bar from 768 px and a bottom tab bar below it, for signed-in
    students; a skip link first (§10). */
export function RootLayout() {
  const me = useMe();
  const signedIn = Boolean(me.data);
  const online = useOnline();
  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:rounded-input focus:bg-surface focus:px-4 focus:py-2"
      >
        Skip to content
      </a>
      <header className="border-b border-border bg-surface">
        <div className="mx-auto flex h-14 max-w-[960px] items-center justify-between px-4 md:px-6">
          <span className="text-h2">{APP_NAME}</span>
          {signedIn ? (
            <nav aria-label="Main" className="hidden md:block">
              <ul className="flex gap-1">
                {NAV.map(({ to, label, Icon }) => (
                  <li key={to}>
                    <NavLink
                      to={to}
                      className={({ isActive }) =>
                        cx(
                          "inline-flex min-h-11 items-center gap-2 rounded-input px-3 text-small font-semibold",
                          isActive ? "bg-bg text-primary" : "text-text-muted",
                        )
                      }
                    >
                      <Icon aria-hidden="true" size={20} />
                      {label}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </nav>
          ) : null}
        </div>
      </header>
      <main
        id="main"
        tabIndex={-1}
        className={cx(
          "mx-auto max-w-[960px] px-4 py-6 md:px-6",
          signedIn && "pb-24 md:pb-6",
        )}
      >
        {!online ? (
          <div className="mb-4">
            <Banner tone="warning">You&apos;re offline. Showing the last data loaded.</Banner>
          </div>
        ) : null}
        <Outlet />
      </main>
      {signedIn ? (
        <nav
          aria-label="Main"
          className="fixed inset-x-0 bottom-0 border-t border-border bg-surface md:hidden"
        >
          <ul className="grid h-14 grid-cols-3">
            {NAV.map(({ to, label, Icon }) => (
              <li key={to}>
                <NavLink
                  to={to}
                  className={({ isActive }) =>
                    cx(
                      "flex h-full flex-col items-center justify-center text-caption",
                      isActive ? "text-primary" : "text-text-muted",
                    )
                  }
                >
                  <Icon aria-hidden="true" size={20} />
                  {label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
      ) : null}
    </>
  );
}

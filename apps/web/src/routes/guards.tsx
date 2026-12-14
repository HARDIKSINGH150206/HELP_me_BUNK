import { Navigate, Outlet, useLocation } from "react-router";

import { Banner, Skeleton } from "@/components";
import { useMe } from "@/features/auth/session";

function Loading() {
  return (
    <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-3">
      <Skeleton className="h-8 w-1/2" />
      <Skeleton className="h-24 w-full" />
    </div>
  );
}

/** Student pages: no session → /login, coming back here afterwards (UI-UX §3). */
export function RequireAuth() {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) return <Loading />;
  if (me.isError) return <Banner tone="error">Something went wrong. Please try again.</Banner>;
  if (me.data === null) {
    const next = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  return <Outlet />;
}

/** Login and register: a signed-in student goes to the dashboard instead. */
export function RedirectIfSignedIn() {
  const me = useMe();
  if (me.isPending) return <Loading />;
  if (me.data) return <Navigate to="/dashboard" replace />;
  return <Outlet />;
}

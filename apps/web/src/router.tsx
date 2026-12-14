import type { RouteObject } from "react-router";

import { Home } from "@/routes/Home";
import { NotFound } from "@/routes/NotFound";
import { RootLayout } from "@/routes/RootLayout";

// The component gallery (P7-01) exists only in dev builds; Vite drops this branch,
// and its lazy chunk, from production.
const devRoutes: RouteObject[] = import.meta.env.DEV
  ? [
      {
        path: "dev/components",
        lazy: async () => ({ Component: (await import("@/routes/dev/Components")).Components }),
      },
    ]
  : [];

// The full route table (UI-UX §3) arrives with its screens in Phase 7.
export const routes: RouteObject[] = [
  {
    element: <RootLayout />,
    children: [
      { index: true, element: <Home /> },
      ...devRoutes,
      { path: "*", element: <NotFound /> },
    ],
  },
];

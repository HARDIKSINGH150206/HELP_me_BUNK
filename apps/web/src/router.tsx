import type { RouteObject } from "react-router";

import { Admin } from "@/routes/admin/Admin";
import { Forgot } from "@/routes/auth/Forgot";
import { Login } from "@/routes/auth/Login";
import { Register } from "@/routes/auth/Register";
import { Reset } from "@/routes/auth/Reset";
import { RedirectIfSignedIn, RequireAuth, RequireLinked } from "@/routes/guards";
import { Home } from "@/routes/Home";
import { NotFound } from "@/routes/NotFound";
import { Onboarding } from "@/routes/onboarding/Onboarding";
import { Privacy } from "@/routes/Privacy";
import { RootLayout } from "@/routes/RootLayout";
import { Dashboard } from "@/routes/student/Dashboard";
import { Plan } from "@/routes/student/Plan";
import { Settings } from "@/routes/student/Settings";
import { SubjectDetail } from "@/routes/student/SubjectDetail";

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

// UI-UX §3. Screens not built yet are placeholders until their Phase 7 task.
export const routes: RouteObject[] = [
  {
    element: <RootLayout />,
    children: [
      { index: true, element: <Home /> },
      {
        element: <RedirectIfSignedIn />,
        children: [
          { path: "login", element: <Login /> },
          { path: "register", element: <Register /> },
        ],
      },
      { path: "forgot", element: <Forgot /> },
      { path: "privacy", element: <Privacy /> },
      { path: "reset", element: <Reset /> },
      {
        element: <RequireAuth />,
        children: [
          { path: "onboarding", element: <Onboarding /> },
          { path: "admin", element: <Admin /> },
          {
            element: <RequireLinked />,
            children: [
              { path: "dashboard", element: <Dashboard /> },
              { path: "subjects/:id", element: <SubjectDetail /> },
              { path: "plan", element: <Plan /> },
              { path: "settings", element: <Settings /> },
            ],
          },
        ],
      },
      ...devRoutes,
      { path: "*", element: <NotFound /> },
    ],
  },
];

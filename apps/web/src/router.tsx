import type { RouteObject } from "react-router";

import { Home } from "@/routes/Home";
import { NotFound } from "@/routes/NotFound";
import { RootLayout } from "@/routes/RootLayout";

// The full route table (UI-UX §3) arrives with its screens in Phase 7.
export const routes: RouteObject[] = [
  {
    element: <RootLayout />,
    children: [
      { index: true, element: <Home /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

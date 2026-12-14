import "@fontsource-variable/inter";
import "./styles.css";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";

import { ToastProvider } from "./components";
import { startSentry } from "./lib/sentry";
import { applyTheme, storedTheme } from "./lib/theme";
import { routes } from "./router";

applyTheme(storedTheme()); // before the first paint, so a chosen theme doesn't flash
void startSentry(); // only with VITE_SENTRY_DSN, as a separate chunk (A-78)

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
});
const router = createBrowserRouter(routes);

const root = document.getElementById("root");
if (root === null) throw new Error("#root is missing from index.html");

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
);

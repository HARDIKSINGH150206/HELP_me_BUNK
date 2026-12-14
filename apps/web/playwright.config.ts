import { defineConfig, devices } from "@playwright/test";

// Browser tests (ARCHITECTURE §15 tests).
// - Default (`pnpm e2e`): axe on every screen against a mocked API (e2e/mockApi.ts); no
//   backend needed (P7-08).
// - `E2E_STACK=1 pnpm e2e`: the full student journey against the real stack with the mock
//   ERP (P8-04, e2e/stack/). Start it first: `make e2e-up` from the repo root.
const stack = Boolean(process.env.E2E_STACK);

export default defineConfig({
  testDir: stack ? "./e2e/stack" : "./e2e",
  testIgnore: stack ? [] : ["**/stack/**"],
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL: "http://localhost:5173", trace: "retain-on-failure" },
  projects: stack
    ? [{ name: "stack", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 } } }]
    : [
        { name: "mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 360, height: 800 } } },
        { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 } } },
      ],
  webServer: {
    command: "pnpm dev",
    url: "http://localhost:5173",
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
});

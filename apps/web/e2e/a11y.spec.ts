// P7-08 / UI-UX §10: every screen, at 360 px and desktop (the projects), in light and
// dark, has no serious or critical axe violations (WCAG 2.2 AA tags).
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

import { mockApi, type MockOptions, OS } from "./mockApi";

const SCREENS: { name: string; path: string; ready: string; mock?: MockOptions }[] = [
  { name: "home", path: "/", ready: "HELP-me-BUNK", mock: { signedIn: false } },
  { name: "login", path: "/login", ready: "Log in", mock: { signedIn: false } },
  { name: "register", path: "/register", ready: "Create account", mock: { signedIn: false } },
  { name: "forgot", path: "/forgot", ready: "Reset your password", mock: { signedIn: false } },
  { name: "reset", path: "/reset?token=x", ready: "Set a new password", mock: { signedIn: false } },
  { name: "privacy", path: "/privacy", ready: "Privacy notice", mock: { signedIn: false } },
  { name: "onboarding", path: "/onboarding", ready: "How it works", mock: { linked: false } },
  { name: "dashboard", path: "/dashboard", ready: "Overall (for information)" },
  { name: "dashboard stale", path: "/dashboard", ready: "old", mock: { stale: true } },
  { name: "subject", path: `/subjects/${OS}`, ready: "attended" },
  { name: "plan", path: "/plan", ready: "Safe:" },
  { name: "settings", path: "/settings", ready: "Attendance target" },
  { name: "admin", path: "/admin", ready: "Academic terms" },
];

async function audit(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  const serious = result.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(
    serious.map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join(", ")})`),
  ).toEqual([]);
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme });
    for (const screen of SCREENS) {
      test(`${screen.name} has no serious axe violations`, async ({ page }) => {
        await mockApi(page, screen.mock);
        await page.goto(screen.path);
        await expect(page.getByText(screen.ready).first()).toBeVisible();
        await audit(page);
      });
    }

    test("a dialog has no serious axe violations", async ({ page }) => {
      await mockApi(page, { stale: true, sessionExpired: true });
      await page.goto("/dashboard");
      await page.getByRole("button", { name: "Enter password" }).click();
      await expect(page.getByRole("dialog")).toBeVisible();
      await audit(page);
    });
  });
}

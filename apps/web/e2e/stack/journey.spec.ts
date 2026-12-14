// P8-04: one student's whole journey against the real stack (api, worker-erp,
// worker-bot, Postgres, Redis) with the mock ERP. Nothing is mocked in the browser.
// Run with `make e2e` from the repo root (it starts and stops the stack).
import { expect, test } from "@playwright/test";

const ERP_USERNAME = "test0001"; // the mock ERP's username
const ERP_PASSWORD = "mock-password"; // the mock ERP's fixed fake password (A-44)

test("register → onboarding → dashboard → subject → plan → settings → delete", async ({
  page,
}) => {
  test.setTimeout(180_000);
  const id = `e2e_${String(Date.now()).slice(-9)}`;
  const password = `E2e-${id}-long-passphrase`;

  // Register (UI-UX §4.2).
  await page.goto("/register");
  await page.getByLabel("Username").fill(id);
  await page.getByLabel("Email").fill(`${id}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();

  // Onboarding (UI-UX §4.3): how it works → link ERP → skip Telegram.
  await expect(page.getByText("Step 1 of 3")).toBeVisible();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("ERP username").fill(ERP_USERNAME);
  await page.getByLabel("ERP password").fill(ERP_PASSWORD);
  const link = page.getByRole("button", { name: "Link ERP" });
  await expect(link).toBeDisabled(); // consent first (ERP-01)
  await page.getByLabel(/I agree that HELP-me-BUNK may sign in to the ERP/).check();
  await link.click();
  await expect(page.getByText("Step 3 of 3")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("link", { name: "Open Telegram" })).toBeVisible();
  await page.getByRole("button", { name: "Skip for now" }).click();

  // Dashboard (UI-UX §4.4): the first sync's data from the mock ERP.
  await expect(page.getByText(/^Updated /)).toBeVisible({ timeout: 30_000 });
  const subjects = page.getByRole("region", { name: "Subjects" }).getByRole("link");
  await expect(subjects.first()).toBeVisible();
  expect(await subjects.count()).toBeGreaterThan(1);
  await expect(page.getByText(/^Overall \(for information\): \d+\.\d%$/)).toBeVisible();

  // Subject detail (UI-UX §4.5) and the simulator.
  await subjects.first().click();
  await expect(page.getByText(/ of \d+ attended$/)).toBeVisible();
  await expect(page.getByText(/^After: \d+\.\d% · /)).toBeVisible({ timeout: 10_000 });

  // Plan (UI-UX §4.6): this week, with or without classes.
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Plan" }).click();
  await page.getByRole("button", { name: "This week" }).click();
  await expect(page.getByText(/^Safe: \d+ of \d+ subjects? stay above 75%\.$|^No classes on these days\.$/)).toBeVisible();

  // Settings (UI-UX §4.7): the target, then delete the account (ACC-02).
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Settings" }).click();
  await expect(page.getByText("Linked · last synced")).toBeVisible();
  await page.getByRole("button", { name: "Increase Target" }).click();
  await expect(page.getByText("Saved")).toBeVisible();
  await page.getByRole("button", { name: "Delete account" }).click();
  const dialog = page.getByRole("dialog", { name: "Delete your account?" });
  await dialog.getByLabel("Your password").fill(password);
  await dialog.getByRole("button", { name: "Delete account" }).click();
  await expect(page.getByText("Your account has been deleted.")).toBeVisible();

  // The old login no longer works.
  await page.getByLabel("Username").fill(id);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toContainText("Wrong username or password.");
});

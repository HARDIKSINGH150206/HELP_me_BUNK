// Guards the axe pass itself: it must catch a real violation, and dark mode must
// really switch the page colours (P7-08).
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { mockApi } from "./mockApi";

test("axe reports a real violation", async ({ page }) => {
  await page.setContent('<main><img src="x.png"><button></button></main>');
  const result = await new AxeBuilder({ page }).analyze();
  expect(result.violations.map((v) => v.id)).toEqual(
    expect.arrayContaining(["image-alt", "button-name"]),
  );
});

test.describe("dark theme", () => {
  test.use({ colorScheme: "dark" });
  test("uses the dark tokens", async ({ page }) => {
    await mockApi(page, { signedIn: false });
    await page.goto("/login");
    await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
    const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(bg).toBe("rgb(11, 18, 32)"); // --color-bg dark, #0B1220
  });
});

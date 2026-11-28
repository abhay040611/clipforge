import { expect, test } from "@playwright/test";

const bg = (page: import("@playwright/test").Page) => page.evaluate(() => getComputedStyle(document.body).backgroundColor);

test("theme switch: system -> light -> dark, remembered across reloads, no flash", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/");
  const toggle = page.getByTestId("theme-toggle");
  await expect(toggle).toHaveAttribute("data-theme-value", "system");
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBeUndefined();
  const darkBg = await bg(page);

  await toggle.click(); // -> light
  await expect(toggle).toHaveAttribute("data-theme-value", "light");
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe("light");
  await expect.poll(() => bg(page)).not.toBe(darkBg);
  const lightBg = await bg(page);

  await page.reload(); // remembered, and applied before React runs (the inline script)
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe("light");
  expect(await bg(page)).toBe(lightBg);

  await toggle.click(); // -> dark
  await expect(toggle).toHaveAttribute("data-theme-value", "dark");
  await expect.poll(() => bg(page)).toBe(darkBg);

  await toggle.click(); // -> system: follows the OS setting
  await expect(toggle).toHaveAttribute("data-theme-value", "system");
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(() => bg(page)).toBe(lightBg);
});

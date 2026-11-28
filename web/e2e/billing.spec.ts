import { expect, test } from "@playwright/test";
import { call, mailLink } from "./helpers";

// Phase 9 (browser side). The e2e stack has no payment-provider keys, so this checks the honest "not set up" state
// and that nothing in the browser can add credits. Webhook replay, signature and idempotency checks are in
// backend/tests/test_billing.py.
test("billing page shows plans, and the browser alone can never add credits", async ({ page }) => {
  const email = `bill-${Date.now()}@example.com`;
  const password = "Forge-Ahead-Clips-2026";
  await page.goto("/login");
  await call(page, "POST", "/auth/signup", { email, password });
  await page.waitForTimeout(300);
  await call(page, "POST", "/auth/verify-email", { token: mailLink(email) });
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Billing" }).click();

  await expect(page.getByRole("heading", { name: "Plans & billing" })).toBeVisible();
  await expect(page.getByTestId("current-plan")).toContainText("Free");
  for (const name of ["Free", "Starter", "Pro", "Business"]) await expect(page.getByTestId("plans").getByText(name, { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Payments aren't set up on this server yet")).toBeVisible();
  await expect(page.getByTestId("subscribe-pro")).toBeDisabled();

  // a crafted "success" from the browser is refused and changes nothing
  const forged = await page.request.post("/api/v1/webhooks/razorpay", { data: { event: "subscription.charged" } });
  expect(forged.status()).toBe(400);
  const r = await page.request.post("/api/v1/billing/checkout", {
    data: { plan: "pro", interval: "month", provider: "razorpay" },
    headers: { "X-CSRF-Token": (await page.context().cookies()).find((c) => c.name === "cf_csrf")!.value } });
  expect(r.status()).toBe(503);
  await expect(page.getByTestId("credits")).toContainText("30");
});

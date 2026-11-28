import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { call, mailLink } from "./helpers";

const PASSWORD = "Forge-Ahead-Clips-2026";

async function signedIn(page: Page, email: string) {
  await page.goto("/login");
  await call(page, "POST", "/auth/signup", { email, password: PASSWORD });
  await page.waitForTimeout(300);
  await call(page, "POST", "/auth/verify-email", { token: mailLink(email) });
  await call(page, "POST", "/auth/login", { email, password: PASSWORD });
}

/** Promote a user directly in the e2e database (there is deliberately no API to become an admin). */
function makeAdmin(email: string) {
  execFileSync("docker", ["exec", "clipforge-ai-postgres-1", "sh", "-c",
    `psql -U "$POSTGRES_USER" -d clipforge_e2e -v ON_ERROR_STOP=1 -c "UPDATE users SET role='admin' WHERE email='${email}'"`]);
}

test("pages carry a Content-Security-Policy", async ({ page }) => {
  const res = await page.goto("/");
  const csp = res!.headers()["content-security-policy"];
  expect(csp).toContain("default-src 'self'");
  expect(csp).toContain("frame-ancestors 'none'");
  expect(csp).toContain("object-src 'none'");
  expect(res!.headers()["x-frame-options"]).toBe("DENY");
});

test("usage page and signed-in devices with sign-out", async ({ page, browser }) => {
  const email = `devices-${Date.now()}@example.com`;
  await signedIn(page, email);
  await page.goto("/usage");
  await expect(page.getByRole("heading", { name: "Usage" })).toBeVisible();
  await expect(page.getByText("No usage in this period")).toBeVisible();

  // a second device signs in
  const other = await browser.newContext({ baseURL: test.info().project.use.baseURL });
  const p2 = await other.newPage();
  await p2.goto("/login");
  await call(p2, "POST", "/auth/login", { email, password: PASSWORD });

  await page.goto("/settings/account");
  await expect(page.getByText("this device")).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign out device" })).toHaveCount(1);
  await page.getByRole("button", { name: "Sign out device" }).click();
  await expect(page.getByRole("button", { name: "Sign out device" })).toHaveCount(0);
  expect((await p2.request.get("/api/v1/me")).status()).toBe(401);
  await other.close();
});

test("admin overview, users and jobs; normal users are kept out", async ({ page }) => {
  const email = `admin-${Date.now()}@example.com`;
  await signedIn(page, email);
  expect((await page.request.get("/api/v1/admin/health")).status()).toBe(403);
  await page.goto("/admin");
  await expect(page.getByText("Admins only")).toBeVisible();

  makeAdmin(email);
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Health" })).toBeVisible();
  for (const name of ["database", "redis", "storage"]) {
    await expect(page.locator("div", { hasText: new RegExp(`^${name}$`, "i") }).first()).toBeVisible();
  }
  await expect(page.getByText("Allow new uploads (turn off for maintenance)")).toBeVisible();
  await page.getByRole("button", { name: "Stop stuck jobs" }).click();
  await expect(page.getByText("No stuck jobs.")).toBeVisible();

  await page.getByRole("link", { name: "Users", exact: true }).click();
  await page.getByLabel("Search by email").fill(email);
  await expect(page.getByRole("cell", { name: email })).toBeVisible();

  await page.getByRole("link", { name: "Jobs", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Jobs" })).toBeVisible();
});

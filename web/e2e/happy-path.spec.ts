import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

// Phase 7 exit test: signup -> verify -> login -> upload -> processing -> clips -> export, in a real browser,
// against the real API, worker, database, storage, transcription and renderer. Nothing is mocked.
const E2E = path.resolve(__dirname, "..", "..", "work", "e2e");
const VIDEO = path.join(E2E, "talk.mp4");

function latestLink(email: string): string {
  const dir = path.join(E2E, "mail");
  const mails = fs.readdirSync(dir).filter((f) => f.endsWith(".txt")).sort().reverse();
  for (const f of mails) {
    const body = fs.readFileSync(path.join(dir, f), "utf8");
    if (body.includes(`To: ${email}`)) {
      const m = body.match(/https?:\/\/\S*verify-email\?token=[\w-]+/);
      if (m) return m[0];
    }
  }
  throw new Error(`no verification email for ${email}`);
}

test("new user goes from signup to a downloaded clip", async ({ page, request }) => {
  const email = `e2e-${Date.now()}@example.com`;
  const password = "Forge-Ahead-Clips-2026";

  // landing -> signup
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Clips worth watching/ })).toBeVisible();
  await page.waitForTimeout(900); // let the entrance animation finish before the screenshot
  await page.screenshot({ path: path.join(E2E, "shots", "1-landing.png"), fullPage: true });

  await page.getByRole("link", { name: "Start free" }).first().click();
  await page.getByLabel("Name (optional)").fill("E2E Tester");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();

  // verify via the emailed link
  await expect.poll(() => { try { return latestLink(email); } catch { return ""; } }).not.toBe("");
  await page.goto(latestLink(email).replace(/^https?:\/\/[^/]+/, ""));
  await expect(page.getByText("Your email is confirmed")).toBeVisible();

  // sign in -> dashboard with 30 free credits
  await page.getByRole("link", { name: "Sign in" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  await expect(page.getByTestId("credits")).toContainText("30");
  await page.screenshot({ path: path.join(E2E, "shots", "2-dashboard.png"), fullPage: true });


  // upload (resumable multipart straight to storage) and start processing
  await page.getByRole("link", { name: "Upload video" }).click();
  await page.getByTestId("file-input").setInputFiles(VIDEO);
  await page.getByLabel("Project name").fill("E2E episode");
  await page.screenshot({ path: path.join(E2E, "shots", "3-upload.png"), fullPage: true });

  await page.getByRole("button", { name: "Upload and find clips" }).click();

  // processing screen: real progress through transcription and moment detection
  await expect(page.getByRole("heading", { name: "E2E episode" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("step-Transcribe")).toContainText("Done", { timeout: 4 * 60_000 });
  await expect(page.getByTestId("step-Find moments")).toContainText("Done", { timeout: 2 * 60_000 });
  const cards = page.getByTestId("candidates");
  await expect(cards).toBeVisible();
  await expect(cards.getByText("editorial estimate").first()).toBeVisible();
  await expect(cards.getByText("Hook").first()).toBeVisible(); // 10-dimension score breakdown
  await page.screenshot({ path: path.join(E2E, "shots", "4-candidates.png"), fullPage: true });


  // make a clip from the top candidate -> automatic edit -> open it
  await cards.getByTestId("make-clip").first().click();
  await expect(cards.getByTestId("open-clip").first()).toBeVisible({ timeout: 4 * 60_000 });
  await cards.getByTestId("open-clip").first().click();

  // clip page: player, passed QC, downloadable MP4
  await expect(page.getByTestId("clip-player")).toBeVisible();
  await expect(page.getByText("Passed")).toBeVisible();
  await page.screenshot({ path: path.join(E2E, "shots", "5-clip.png"), fullPage: true });

  const href = await page.getByTestId("download").getAttribute("href");
  expect(href).toBeTruthy();
  const res = await request.get(href!);
  expect(res.status()).toBe(200);
  expect((await res.body()).subarray(4, 8).toString()).toBe("ftyp"); // a real MP4

  // export center lists it
  await page.getByRole("link", { name: "Exports" }).first().click();
  await expect(page.getByRole("cell", { name: /v1/ })).toBeVisible();
});

test("protected pages send signed-out visitors to login", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login\?next=%2Fdashboard/);
});

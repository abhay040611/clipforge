// Design review screenshots (cloud migration M6): the same pages in dark and light, optionally the current site too.
//   node scripts/design-shots.mjs <baseUrl> <outDir> <label> [themes=dark,light]
// Signs in with the email/password in LOGIN_FILE (never printed). Uses the installed Microsoft Edge.
import { chromium } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const [base, out, label, themesArg = "dark,light"] = process.argv.slice(2);
const login = fs.readFileSync(process.env.LOGIN_FILE, "utf8");
const email = login.match(/Email: (\S+)/)[1];
const password = login.match(/Password: (\S+)/)[1];
fs.mkdirSync(out, { recursive: true });

const browser = await chromium.launch({ channel: "msedge" });
for (const theme of themesArg.split(",")) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: theme === "light" ? "light" : "dark" });
  await ctx.addInitScript((t) => { try { localStorage.setItem("cf-theme", t); } catch {} }, theme);
  const page = await ctx.newPage();
  const shot = async (name) => {
    await page.waitForTimeout(Number(process.env.SHOT_WAIT_MS || 900));
    await page.screenshot({ path: path.join(out, `${label}-${theme}-${name}.png`) });
  };
  await page.goto(`${base}/`, { waitUntil: "networkidle" }); await shot("1-landing");
  await page.goto(`${base}/login`, { waitUntil: "networkidle" }); await shot("2-login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.waitForURL(/dashboard/, { timeout: 20000 });
  await page.waitForLoadState("networkidle"); await shot("3-dashboard");
  const clipLink = page.locator('a[href^="/clips/"]').first();
  const href = await clipLink.getAttribute("href").catch(() => null);
  if (href) {
    await page.goto(`${base}${href}`, { waitUntil: "networkidle" }); await shot("4-clip");
    await page.goto(`${base}${href.split("?")[0]}/edit`, { waitUntil: "networkidle" });
    await page.getByTestId("editor").waitFor({ timeout: 20000 }).catch(() => {});
    await shot("5-editor");
  }
  await page.goto(`${base}/admin`, { waitUntil: "networkidle" }); await shot("6-admin");
  await ctx.close();
}
await browser.close();
console.log("screenshots in", out);

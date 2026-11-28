import type { APIRequestContext, Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

export const E2E = path.resolve(__dirname, "..", "..", "work", "e2e");
export const VIDEO = path.join(E2E, "talk.mp4");

export function mailLink(email: string, kind = "verify-email"): string {
  const dir = path.join(E2E, "mail");
  for (const f of fs.readdirSync(dir).filter((x) => x.endsWith(".txt")).sort().reverse()) {
    const body = fs.readFileSync(path.join(dir, f), "utf8");
    if (body.includes(`To: ${email}`)) {
      const m = body.match(new RegExp(`https?://\\S*${kind}\\?token=([\\w-]+)`));
      if (m) return m[1];
    }
  }
  throw new Error(`no ${kind} email for ${email}`);
}

async function csrf(page: Page) {
  const c = (await page.context().cookies()).find((x) => x.name === "cf_csrf");
  return { "X-CSRF-Token": c?.value || "" };
}

async function call<T>(page: Page, method: string, url: string, data?: unknown): Promise<T> {
  const req: APIRequestContext = page.request;
  const res = await req.fetch(`/api/v1${url}`, { method, data, headers: method === "GET" ? {} : await csrf(page) });
  if (!res.ok()) throw new Error(`${method} ${url} -> ${res.status()} ${await res.text()}`);
  return (await res.json()) as T;
}

async function waitJob(page: Page, id: string, timeoutMs = 5 * 60_000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const j = await call<{ status: string; error: string | null; result: Record<string, unknown> }>(page, "GET", `/jobs/${id}`);
    if (j.status === "succeeded") return j;
    if (j.status === "failed" || j.status === "cancelled") throw new Error(`job ${id} ${j.status}: ${j.error}`);
    await page.waitForTimeout(1500);
  }
  throw new Error(`job ${id} timed out`);
}

/** Signed-in user with one finished clip, created through the API (the UI path has its own test). */
export async function userWithClip(page: Page, email: string): Promise<string> {
  const password = "Forge-Ahead-Clips-2026";
  await page.goto("/login");
  await call(page, "POST", "/auth/signup", { email, password });
  await page.waitForTimeout(300);
  await call(page, "POST", "/auth/verify-email", { token: mailLink(email) });
  await call(page, "POST", "/auth/login", { email, password });

  const project = await call<{ id: string }>(page, "POST", "/projects", { name: "Editor test" });
  const data = fs.readFileSync(VIDEO);
  const up = await call<{ asset_id: string; part_size: number; parts: number }>(page, "POST", "/uploads",
    { project_id: project.id, filename: "talk.mp4", size_bytes: data.length, multipart: true });
  const parts: { n: number; etag: string }[] = [];
  for (let n = 1; n <= up.parts; n++) {
    const { urls } = await call<{ urls: Record<string, string> }>(page, "POST", `/uploads/${up.asset_id}/parts`, { part_numbers: [n] });
    const res = await page.request.put(urls[String(n)], { data: data.subarray((n - 1) * up.part_size, n * up.part_size) });
    parts.push({ n, etag: res.headers()["etag"] });
  }
  await call(page, "POST", `/uploads/${up.asset_id}/complete`, { parts });
  const analyze = await call<{ id: string }>(page, "POST", "/jobs",
    { kind: "analyze", asset_id: up.asset_id, auto_moments: { preset: "podcast_viral", count: 3 } });
  await waitJob(page, analyze.id);
  let moments: { id: string; status: string } | undefined;
  for (let i = 0; i < 40 && !moments; i++) {
    moments = (await call<{ id: string; kind: string; status: string }[]>(page, "GET", "/jobs")).find((j) => j.kind === "moments");
    if (!moments) await page.waitForTimeout(500);
  }
  await waitJob(page, moments!.id);
  const cands = await call<{ id: string }[]>(page, "GET", `/jobs/${moments!.id}/candidates`);
  const edit = await call<{ id: string }>(page, "POST", "/clips", { candidate_id: cands[0].id, aspect: "9:16" });
  const done = await waitJob(page, edit.id);
  return done.result.clip_id as string;
}

export { call };

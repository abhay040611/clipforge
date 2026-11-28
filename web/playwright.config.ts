import { defineConfig } from "@playwright/test";
import path from "node:path";

// End-to-end tests run against an isolated stack (see backend/benchmarks/e2e_stack.py):
// API on :8100 + Celery worker with their own database/bucket/queue, and Next.js dev on :3100.
// Uses the Microsoft Edge already installed on Windows (no browser download).
const backend = path.resolve(__dirname, "..", "backend");
const python = path.join(backend, ".venv", process.platform === "win32" ? "Scripts\\python.exe" : "bin/python");

export default defineConfig({
  testDir: "./e2e",
  timeout: 8 * 60_000,
  expect: { timeout: 15_000 },
  retries: 0,
  workers: 1,
  reporter: [["list"], ["html", { open: "never", outputFolder: "../work/e2e/report" }]],
  outputDir: "../work/e2e/results",
  use: {
    baseURL: "http://localhost:3100",
    channel: "msedge",
    trace: "retain-on-failure",
    video: "off", // video needs a separate Playwright ffmpeg download; traces + screenshots cover failures
    screenshot: "only-on-failure",
  },
  webServer: [
    {
      command: `"${python}" -m benchmarks.e2e_stack`,
      cwd: backend,
      url: "http://127.0.0.1:8100/api/v1/health",
      timeout: 180_000,
      reuseExistingServer: false,
      stdout: "pipe",
    },
    {
      command: "npm run dev -- --port 3100",
      url: "http://localhost:3100",
      timeout: 180_000,
      reuseExistingServer: false,
      env: { API_URL: "http://127.0.0.1:8100" },
    },
  ],
});

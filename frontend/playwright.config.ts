import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests against the real app: the production build of this site and the FastAPI
 * backend with fresh databases and a scripted language model (`backend/tests/e2e_server.py`).
 * Run with `npm run e2e`; it builds the site first. The backend needs its `.venv`.
 *
 * Browser: Edge on Windows (installed with Windows), elsewhere Playwright's Chromium
 * (`npx playwright install chromium`). `E2E_BROWSER_CHANNEL` picks another installed one.
 */

const API_PORT = 8020;
const WEB_PORT = 3210;
const python = process.platform === "win32" ? ".venv\\Scripts\\python.exe" : ".venv/bin/python";
const channel =
  process.env.E2E_BROWSER_CHANNEL ?? (process.platform === "win32" ? "msedge" : undefined);

export default defineConfig({
  testDir: "e2e",
  // One backend for all tests; each test is its own visitor, but one at a time keeps it simple.
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "desktop", use: { ...devices["Desktop Chrome"], channel } }],
  webServer: [
    {
      command: `${python} -m tests.e2e_server --port ${API_PORT}`,
      cwd: "../backend",
      url: `http://127.0.0.1:${API_PORT}/api/v1/health`,
      timeout: 120_000,
      reuseExistingServer: false,
    },
    {
      command: `npm run build && npx next start -H 127.0.0.1 -p ${WEB_PORT}`,
      url: `http://127.0.0.1:${WEB_PORT}/chat`,
      env: { KBBOT_API_URL: `http://127.0.0.1:${API_PORT}`, KBBOT_TENANT: "demo" },
      timeout: 300_000,
      reuseExistingServer: false,
    },
  ],
});

import { defineConfig, devices } from "@playwright/test";

// The real thing: Postgres, the API, the worker and the web app, with the offline stand-in model (no keys).
// Needs a local Postgres; set E2E_DATABASE_URL, or it uses retriv_e2e on localhost for the current user.
export default defineConfig({
  testDir: "e2e-fullstack",
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  timeout: 90_000,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: { baseURL: "http://localhost:4174", trace: "retain-on-failure", ...devices["Desktop Chrome"] },
  webServer: {
    command: "npm run build && node e2e-fullstack/stack.mjs",
    url: "http://localhost:4174/api/health",
    reuseExistingServer: false,
    timeout: 180_000,
    stdout: "pipe",
  },
});

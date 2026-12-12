import { defineConfig, devices } from "@playwright/test";

// Checks a deployed address (a VM, staging, or your own machine). Nothing is started:
//   REMOTE_URL=https://<your-domain> REMOTE_ADMIN_EMAIL=... REMOTE_ADMIN_PASSWORD=... \
//     npx playwright test -c playwright.remote.config.ts
// Set REMOTE_ASK=1 to also upload a small file and ask a real question (this spends a little on the model).
export default defineConfig({
  testDir: "e2e-remote",
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 120_000,
  reporter: "list",
  use: { baseURL: process.env.REMOTE_URL, trace: "retain-on-failure", screenshot: "only-on-failure", ...devices["Desktop Chrome"] },
});

import { defineConfig } from "@playwright/test";

// Deploys Retriv to the shared VM, then checks it. Every step runs through `az ssh` inside one folder on the VM:
//   npx playwright test -c playwright.deploy.config.ts                 # deploy and verify
//   DEPLOY_ACTION=down npx playwright test -c playwright.deploy.config.ts   # remove my containers and my folder
// Optional: ANTHROPIC_API_KEY (real answers; otherwise the stand-in model is used so nothing is spent),
// DEPLOY_FOLDER (default retriv), COMPOSE_PROJECT_NAME (default retriv), DEPLOY_ADMIN_EMAIL (default admin@example.com).
// Required: DEPLOY_RESOURCE_GROUP and DEPLOY_VM_NAME, the Azure resource group and VM to deploy to (see docs/deployment.md).
export default defineConfig({
  testDir: "e2e-deploy",
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 60 * 60_000, // the first build on the VM takes a while
  reporter: "list",
});

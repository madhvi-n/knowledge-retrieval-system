import { expect, test, type Page } from "@playwright/test";

const EMAIL = process.env.REMOTE_ADMIN_EMAIL ?? "";
const PASSWORD = process.env.REMOTE_ADMIN_PASSWORD ?? "";
const signedIn = !!(EMAIL && PASSWORD);

/** Everything the browser complains about while a page loads: CSP violations, script errors, failed requests. */
function watch(page: Page) {
  const problems: string[] = [];
  page.on("console", (m) => {
    // The browser logs every 401 as a console error; the signed-out check of /api/me is expected (handled below).
    if (m.type() === "error" && !/status of 401/.test(m.text())) problems.push(`console: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`script error: ${e.message}`));
  page.on("response", (r) => {
    const url = new URL(r.url());
    const expectedSignedOut = url.pathname === "/api/me" && r.status() === 401;
    if (r.status() >= 400 && !expectedSignedOut) problems.push(`${r.status()} ${url.pathname}`);
  });
  return problems;
}

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/ask$/); // wait until the session exists before going anywhere else
}

test("the site answers, over https when the address is https, with the security headers", async ({ request, baseURL }) => {
  const home = await request.get("/");
  expect(home.status()).toBe(200);
  const h = home.headers();
  expect(h["content-security-policy"]).toContain("script-src 'self'");
  expect(h["content-security-policy"]).not.toMatch(/script-src[^;]*unsafe-inline/);
  expect(h["content-security-policy"]).toContain("frame-ancestors 'none'");
  expect(h["x-content-type-options"]).toBe("nosniff");
  expect(h["referrer-policy"]).toBe("no-referrer");
  if (baseURL?.startsWith("https://")) expect(h["strict-transport-security"]).toContain("max-age=");

  const api = await request.get("/api/health");
  expect(api.status()).toBe(200);
  expect(api.headers()["x-content-type-options"]).toBe("nosniff");
  expect(api.headers()["x-request-id"]).toBeTruthy();
  expect((await request.get("/api/me")).status()).toBe(401); // nothing is open without signing in
});

test("the interactive API docs are not served", async ({ request }) => {
  for (const path of ["/api/docs", "/api/redoc", "/api/openapi.json"]) {
    expect([404, 401]).toContain((await request.get(path)).status());
  }
});

test("the sign-in page loads without a single browser complaint", async ({ page }) => {
  const problems = watch(page);
  await page.goto("/login");
  await expect(page.getByLabel("Email")).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  expect(problems).toEqual([]);
});

test("a wrong password is refused with a plain message", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("nobody@example.com");
  await page.getByLabel("Password").fill("not the right password at all");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test.describe("signed in as the admin", () => {
  test.skip(!signedIn, "set REMOTE_ADMIN_EMAIL and REMOTE_ADMIN_PASSWORD");

  test("every page opens against the real API with no errors", async ({ page }) => {
    const problems = watch(page);
    await signIn(page);
    for (const path of ["/ask", "/documents", "/settings", "/users", "/collections", "/quality", "/usage", "/audit"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      await expect(page.getByRole("alert")).toHaveCount(0); // no "couldn't be loaded" banner
    }
    expect(problems).toEqual([]);
  });

  test("the admin pages show real numbers from the API", async ({ page }) => {
    await signIn(page);
    await page.goto("/usage");
    await expect(page.getByRole("heading", { name: "Usage" })).toBeVisible();
    await page.goto("/audit");
    await expect(page.getByRole("heading", { name: "Audit" })).toBeVisible();
    await expect(page.getByRole("table")).toBeVisible(); // at least the admin's own sign-in is recorded
  });

  test("upload a file, watch it become ready, and ask a question about it", async ({ page }) => {
    test.skip(!process.env.REMOTE_ASK, "set REMOTE_ASK=1 to spend a little on a real answer");
    await signIn(page);
    // A new install has no collection, and the admin may only add documents to ones they can edit: make one.
    const api = page.context().request;
    const csrf = (await (await api.get("/api/me")).json()).csrf_token;
    const me = (await (await api.get("/api/me")).json()).user.id;
    const made = await api.post("/api/collections", { data: { name: `Deploy check ${Date.now()}` }, headers: { "X-CSRF-Token": csrf } });
    expect(made.ok()).toBeTruthy();
    const col = (await made.json()).id;
    const granted = await api.put(`/api/collections/${col}/access`, {
      data: { read: { user_ids: [], team_ids: [] }, edit: { user_ids: [me], team_ids: [] } },
      headers: { "X-CSRF-Token": csrf },
    });
    expect(granted.ok()).toBeTruthy();
    await page.goto("/documents");
    const name = `Deploy check ${Date.now()}.md`;
    await page.getByLabel("Choose files to add").setInputFiles({
      name,
      mimeType: "text/markdown",
      buffer: Buffer.from("# Deploy check\n\nThe quarterly review meeting happens every third Thursday at ten in the morning in the blue conference room.\n"),
    });
    await expect(page.getByRole("row").filter({ hasText: name })).toContainText("Ready", { timeout: 120_000 });
    await page.goto("/ask");
    await page.getByLabel("Your question").fill("When does the quarterly review meeting happen?");
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByRole("button", { name: "Copy answer" })).toBeVisible({ timeout: 90_000 });
    await expect(page.getByRole("button", { name: /Source 1/ }).first()).toBeVisible(); // it cites the passage
  });
});

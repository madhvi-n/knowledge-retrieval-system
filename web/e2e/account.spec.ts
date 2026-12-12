import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { mockApi } from "./mock";
import { mockAccount } from "./mock-pages";

test.describe("account", () => {
  test("the sidebar name leads to the account page", async ({ page }) => {
    await mockApi(page);
    await mockAccount(page);
    await page.goto("/ask");
    if ((page.viewportSize()?.width ?? 1280) < 1024) await page.getByRole("button", { name: "Open menu" }).click();
    await page.getByRole("link", { name: /Sam Reader/ }).click();
    await expect(page).toHaveURL(/\/account$/);
    await expect(page).toHaveTitle("Account · Retriv");
    await expect(page.getByText("sam@example.com")).toBeVisible();
  });

  test("changing the password shows the rules as you type, and reports a wrong current password", async ({ page }) => {
    await mockApi(page);
    const calls = await mockAccount(page);
    await page.goto("/account");
    const next = page.getByLabel("New password");
    await expect(page.getByText("At least 12 characters")).toBeVisible();
    await next.fill("short");
    await expect(page.locator("#nw-rules li.ok")).toHaveCount(1); // only "not a common password"
    await next.fill("a long enough new password");
    await expect(page.locator("#nw-rules li.ok")).toHaveCount(2);

    await page.getByLabel("Current password").fill("wrong");
    await page.getByRole("button", { name: "Change password" }).click();
    await expect(page.getByRole("alert")).toHaveText("Your current password is incorrect.");
    await page.getByLabel("Current password").fill("correct horse battery");
    await page.getByRole("button", { name: "Change password" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Your password was changed." })).toBeVisible();
    expect(calls.password).toEqual([{ current_password: "correct horse battery", new_password: "a long enough new password" }]);
    await expect(page.getByLabel("Current password")).toHaveValue("");
  });

  test("two-step codes: scan, confirm with a wrong then a right code, then turn off with the password", async ({ page }) => {
    await mockApi(page);
    const calls = await mockAccount(page);
    await page.goto("/account");
    await page.getByRole("button", { name: "Turn on two-step codes" }).click();
    await expect(page.getByRole("img", { name: /QR code/ })).toBeVisible();
    await expect(page.getByText("JBSWY3DPEHPK3PXP")).toBeVisible();
    const qr = await page.getByRole("img", { name: /QR code/ }).getAttribute("src");
    expect(qr).toMatch(/^data:image\/png;base64,/);

    await page.getByLabel("6-digit code").fill("000000");
    await page.getByRole("button", { name: "Confirm and turn on" }).click();
    await expect(page.getByRole("alert")).toContainText("That code didn't match");
    await page.getByLabel("6-digit code").fill("123456");
    await page.getByRole("button", { name: "Confirm and turn on" }).click();
    await expect(page.getByText("Two-step codes are on.")).toBeVisible();
    expect(calls.totpConfirm).toEqual(["123456"]);

    await page.getByRole("button", { name: "Turn off two-step codes" }).click();
    await page.getByLabel("Your password").fill("nope");
    await page.getByRole("button", { name: "Turn off", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText("Your password is incorrect.");
    await page.getByLabel("Your password").fill("correct horse battery");
    await page.getByRole("button", { name: "Turn off", exact: true }).click();
    await expect(page.getByRole("button", { name: "Turn on two-step codes" })).toBeVisible();
    expect(calls.totpOff).toHaveLength(1);
  });

  test("active sessions can be seen and ended, except this device", async ({ page }) => {
    await mockApi(page);
    const calls = await mockAccount(page);
    await page.goto("/account");
    const items = page.getByRole("list").filter({ hasText: "Chrome on Mac" }).locator("> li");
    await expect(items).toHaveCount(2);
    await expect(items.nth(0)).toContainText("This device");
    await expect(items.nth(0).getByRole("button")).toHaveCount(0);
    await expect(items.nth(1)).toContainText("Safari on iPhone");
    await items.nth(1).getByRole("button", { name: /End the session/ }).click();
    await expect(items).toHaveCount(1);
    expect(calls.endedSessions).toEqual(["s2"]);
  });

  test("no accessibility violations", async ({ page }) => {
    await mockApi(page);
    await mockAccount(page);
    await page.goto("/account");
    await expect(page.getByRole("heading", { name: "Where you're signed in" })).toBeVisible();
    await page.getByRole("button", { name: "Turn on two-step codes" }).click();
    await expect(page.getByRole("img", { name: /QR code/ })).toBeVisible();
    const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });
});

test.describe("setup link", () => {
  test("choosing a password from a one-time link", async ({ page }) => {
    await mockApi(page, { signedIn: false });
    const calls = await mockAccount(page);
    await page.goto("/setup?token=abc123");
    await expect(page).toHaveTitle("Choose your password · Retriv");
    await page.getByLabel("New password").fill("a long enough new password");
    await page.getByRole("button", { name: "Set password" }).click();
    await expect(page.getByText("Your password is set.")).toBeVisible();
    expect(calls.setPassword).toEqual([{ token: "abc123", new_password: "a long enough new password" }]);
    await page.getByRole("link", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/login$/);
  });

  test("an expired link says so, and a link without a code is explained", async ({ page }) => {
    await mockApi(page, { signedIn: false });
    await mockAccount(page);
    await page.goto("/setup?token=expired");
    await page.getByLabel("New password").fill("a long enough new password");
    await page.getByRole("button", { name: "Set password" }).click();
    await expect(page.getByRole("alert")).toHaveText("This link is invalid or has expired. Ask an admin for a new one.");
    await page.goto("/setup");
    await expect(page.getByRole("alert")).toContainText("missing its code");
  });
});

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { mockApi } from "./mock";

/** Everything the browser sends to the pretend PostHog address. */
async function watchAnalytics(page: Page) {
  const sent: string[] = [];
  await page.route("https://posthog.test/**", (route) => {
    sent.push(new URL(route.request().url()).pathname);
    return route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
  });
  return sent;
}

const banner = (page: Page) => page.getByRole("region", { name: "Can we use analytics cookies?" });

test.describe("cookie choice", () => {
  test("nothing is sent to analytics until you accept, and then it is", async ({ page }) => {
    await mockApi(page, { analytics: true });
    const sent = await watchAnalytics(page);
    await page.goto("/ask");
    await expect(banner(page)).toBeVisible();
    await page.waitForTimeout(1500); // long enough for anything to leak if it were going to
    expect(sent).toEqual([]);
    expect(await page.evaluate(() => document.cookie)).not.toContain("ph_");

    await banner(page).getByRole("button", { name: "Accept" }).click();
    await expect(banner(page)).toBeHidden();
    await expect.poll(() => sent.length, { timeout: 15_000 }).toBeGreaterThan(0); // the session shows up
    expect(await page.evaluate(() => localStorage.getItem("retriv.cookie-choice"))).toContain("granted");
  });

  test("declining sends nothing, remembers the choice and never asks again", async ({ page }) => {
    await mockApi(page, { analytics: true });
    const sent = await watchAnalytics(page);
    await page.goto("/ask");
    await banner(page).getByRole("button", { name: "Decline" }).click();
    await expect(banner(page)).toBeHidden();
    await page.reload();
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
    await expect(banner(page)).toBeHidden();
    await page.waitForTimeout(1500);
    expect(sent).toEqual([]);
  });

  test("an accepted choice survives a reload without asking again", async ({ page }) => {
    await mockApi(page, { analytics: true });
    await watchAnalytics(page);
    await page.goto("/ask");
    await banner(page).getByRole("button", { name: "Accept" }).click();
    await page.reload();
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
    await expect(banner(page)).toBeHidden();
  });

  test("the choice can be changed later, and withdrawing removes the analytics data", async ({ page }) => {
    await mockApi(page, { analytics: true });
    const sent = await watchAnalytics(page);
    await page.goto("/ask");
    await banner(page).getByRole("button", { name: "Accept" }).click();
    await expect.poll(() => sent.length, { timeout: 15_000 }).toBeGreaterThan(0);

    await page.goto("/cookies");
    await expect(page.getByText("You have accepted analytics cookies.")).toBeVisible();
    await page.getByRole("button", { name: "Decline" }).click();
    await expect(page.getByText("You have declined analytics cookies.")).toBeVisible();
    // The library may write once more while winding down; the app cleans up again shortly after.
    await expect
      .poll(() => page.evaluate(() => ({
        cookies: document.cookie.includes("ph_"),
        stored: Object.keys(localStorage).filter((k) => k.startsWith("ph_") || k.startsWith("__ph_")).length,
      })), { timeout: 10_000 })
      .toEqual({ cookies: false, stored: 0 });
    // Anything queued before the opt-out may still flush once or twice: wait until the count stops moving,
    // then check that nothing more goes out. A real leak would keep sending and never settle.
    let before = -1;
    await expect.poll(async () => {
      const settled = sent.length === before;
      before = sent.length;
      await page.waitForTimeout(3000);
      return settled;
    }, { timeout: 30_000, intervals: [0] }).toBe(true);
    await page.waitForTimeout(3000);
    expect(sent.length).toBe(before);
  });

  test("the six events carry no text, whatever you type", async ({ page }) => {
    await mockApi(page, { analytics: true, documents: 2 });
    const bodies: string[] = [];
    await page.route("https://posthog.test/**", (route) => {
      const data = route.request().postData();
      if (data) bodies.push(data);
      return route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
    });
    await page.goto("/ask");
    await banner(page).getByRole("button", { name: "Accept" }).click();
    const secret = "my private salary question";
    await page.getByLabel("Your question").fill(secret);
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByRole("button", { name: "Copy answer" })).toBeVisible({ timeout: 15_000 });
    await expect.poll(() => bodies.length, { timeout: 15_000 }).toBeGreaterThan(0);
    await page.waitForTimeout(1500);
    const everything = decodeURIComponent(bodies.join("\n"));
    expect(everything).not.toContain(secret);
    expect(everything).not.toContain("twenty five days"); // nor the answer
  });

  test("no analytics address means no banner at all", async ({ page }) => {
    await mockApi(page, { analytics: false });
    await page.goto("/ask");
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
    await expect(banner(page)).toHaveCount(0);
  });

  test("the policy is public: it opens signed out and is reachable from the sign-in page", async ({ page }) => {
    await mockApi(page, { analytics: true, signedIn: false });
    await page.goto("/login");
    await page.getByRole("link", { name: "Cookie policy", exact: true }).click();
    await expect(page).toHaveURL(/\/cookies$/);
    await expect(page.getByRole("heading", { name: "Cookie policy" })).toBeVisible();
    await expect(page.getByText("retriv_session")).toBeVisible();
    await expect(banner(page)).toBeHidden(); // the page has the controls itself
  });

  test("no accessibility violations, and nothing overflows sideways, with the banner and on the policy", async ({ page }) => {
    await mockApi(page, { analytics: true });
    await page.goto("/ask");
    await expect(banner(page)).toBeVisible();
    const withBanner = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    expect(withBanner.violations).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    await page.goto("/cookies");
    await expect(page.getByRole("heading", { name: "Cookie policy" })).toBeVisible();
    const policy = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    expect(policy.violations).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });

  test("the banner can be used with the keyboard alone", async ({ page }) => {
    await mockApi(page, { analytics: true });
    await watchAnalytics(page);
    await page.goto("/ask");
    await expect(banner(page)).toBeVisible();
    await banner(page).getByRole("button", { name: "Decline" }).focus();
    await expect(banner(page).getByRole("button", { name: "Decline" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(banner(page)).toBeHidden();
    expect(await page.evaluate(() => localStorage.getItem("retriv.cookie-choice"))).toContain("declined");
  });
});

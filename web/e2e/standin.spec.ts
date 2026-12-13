import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { mockApi } from "./mock";

const NOTICE = "Answers come from a built-in stand-in, not a real model.";

test.describe("stand-in model notice", () => {
  test("is shown on the signed-in pages, readable, when the server reports the stand-in", async ({ page }) => {
    await mockApi(page, { standIn: true });
    await page.goto("/ask");
    await expect(page.getByRole("status").filter({ hasText: NOTICE })).toBeVisible();
    const results = await new AxeBuilder({ page }).include(".standin-notice").analyze(); // contrast, light and dark
    expect(results.violations).toEqual([]);
    await page.goto("/documents"); // still there on another page
    await expect(page.getByRole("status").filter({ hasText: NOTICE })).toBeVisible();
  });

  test("is not shown when a real model answers", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
    await expect(page.getByText(NOTICE)).toHaveCount(0);
  });
});

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { mockApi } from "./mock";
import { mockSettings } from "./mock-pages";

const admin = { role: "admin" as const };

test.describe("settings", () => {
  test("only admins can open it", async ({ page }) => {
    await mockApi(page);
    await page.goto("/settings");
    await expect(page.getByText("Only admins can change settings.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Save changes" })).toHaveCount(0);
  });

  test("every setting shows its default and allowed range, in the documented sections", async ({ page }) => {
    await mockApi(page, admin);
    await mockSettings(page);
    await page.goto("/settings");
    await expect(page).toHaveTitle("Settings · Retriv");
    for (const section of ["Answer model", "Embedding model", "Passages", "Retrieval", "Memory and cache", "Answer instructions", "Change history"]) {
      await expect(page.getByRole("heading", { name: section })).toBeVisible();
    }
    const size = page.locator(".setting", { hasText: "Passage size" });
    await expect(size.getByRole("spinbutton")).toHaveValue("512");
    await expect(size).toContainText("Default 512 · allowed 128 to 2,048");
    await expect(size).toContainText("Re-indexes");
    await expect(page.locator(".setting", { hasText: "Passages sent to the model" })).toContainText("Default 5 · allowed 1 to 20");
    await expect(page.locator(".setting", { hasText: "Relevance threshold" })).toContainText("Default 0 · allowed 0 to 1");
    await expect(page.locator(".setting", { hasText: "Reuse identical answers for" })).toContainText("Default 1 hour");
    await expect(page.locator(".setting", { hasText: "Reorder passages" })).toContainText("Default on");
    await expect(page.getByLabel("Answer model", { exact: true })).toHaveValue("gemini-3.5-flash-lite");
  });

  test("a change that needs no re-index saves straight away", async ({ page }) => {
    await mockApi(page, admin);
    const calls = await mockSettings(page);
    await page.goto("/settings");
    await expect(page.getByRole("button", { name: "Save changes" })).toBeDisabled();
    await page.getByLabel("Passages sent to the model").fill("8");
    await page.getByLabel("Reuse identical answers for").selectOption("900");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Settings saved." })).toBeVisible();
    expect(calls.puts).toEqual([{ settings: { top_k_final: 8, answer_cache_seconds: 900 } }]);
    await expect(page.getByRole("button", { name: "Save changes" })).toBeDisabled();
    await expect(page.locator(".history > li").first()).toContainText("Ada Admin");
  });

  test("a change that needs a re-index shows the estimate first and only saves after confirming", async ({ page }) => {
    await mockApi(page, admin);
    const calls = await mockSettings(page);
    await page.goto("/settings");
    await page.getByLabel("Passage size (tokens)").fill("256");
    await page.getByRole("button", { name: "Save changes" }).click();
    const dialog = page.getByRole("dialog", { name: "Process every document again?" });
    await expect(dialog).toContainText("3"); // documents
    await expect(dialog).toContainText("120 now, about 240 after");
    await expect(dialog).toContainText("about $0.02");
    await expect(dialog).toContainText("about 2 minutes");
    await expect(dialog).toContainText("$0.15 per million tokens");
    expect(calls.puts).toEqual([]);
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(calls.puts).toEqual([]);

    await page.getByRole("button", { name: "Save changes" }).click();
    await page.getByRole("button", { name: "Process every document again" }).click();
    await expect(page.getByRole("status").filter({ hasText: "3 documents are being processed again." })).toBeVisible();
    expect(calls.puts).toEqual([{ settings: { chunk_size: 256 }, confirm_reindex: true }]);
  });

  test("a value the server refuses is explained and nothing is saved", async ({ page }) => {
    await mockApi(page, admin);
    const calls = await mockSettings(page);
    await page.goto("/settings");
    await page.getByLabel("Passage size (tokens)").fill("64");
    await page.getByRole("button", { name: "Save changes" }).click();
    await page.getByRole("button", { name: "Process every document again" }).click();
    await expect(page.getByRole("alert")).toContainText("chunk size");
    expect(calls.puts).toEqual([]);
  });

  test("the answer instructions can be edited and reset to the default", async ({ page }) => {
    await mockApi(page, admin);
    const calls = await mockSettings(page);
    await page.goto("/settings");
    const box = page.getByRole("textbox", { name: "Instructions" });
    await expect(page.getByRole("button", { name: "Reset to default" })).toBeDisabled();
    await box.fill("Answer in one short sentence.");
    await expect(page.getByText("29 of 4,000 characters")).toBeVisible();
    await expect(page.getByText(/can't be removed/)).toBeVisible();
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("Settings saved.")).toBeVisible();
    expect(calls.puts[0]).toMatchObject({ system_prompt: "Answer in one short sentence." });
    await page.getByRole("button", { name: "Reset to default" }).click();
    await expect(box).toHaveValue(/knowledgeable assistant/);
  });

  test("discard puts the saved values back", async ({ page }) => {
    await mockApi(page, admin);
    await mockSettings(page);
    await page.goto("/settings");
    const field = page.getByLabel("Passages sent to the model");
    await field.fill("12");
    await page.getByRole("button", { name: "Discard changes" }).click();
    await expect(field).toHaveValue("5");
  });

  test("the history says who changed what, and reverting asks for confirmation when documents would be reprocessed", async ({ page }) => {
    await mockApi(page, admin);
    const calls = await mockSettings(page);
    await page.goto("/settings");
    const rows = page.locator(".history > li");
    await expect(rows).toHaveCount(2);
    await expect(rows.nth(0)).toContainText("Ada Admin");
    await expect(rows.nth(0)).toContainText("Passages sent to the model: 5 → 8");
    await expect(rows.nth(1)).toContainText("Reuse identical answers for: 1 hour → 15 minutes");
    await expect(rows.nth(0).getByRole("button", { name: /Put back/ })).toHaveCount(0); // the newest is what is in use

    await rows.nth(1).getByRole("button", { name: /Put back/ }).click();
    const dialog = page.getByRole("dialog", { name: "Put these settings back?" });
    await expect(dialog).toContainText("120 now, about 240 after");
    expect(calls.reverts).toEqual([{ id: "h1", confirm: false }]);
    await dialog.getByRole("button", { name: "Process every document again" }).click();
    await expect(page.getByText(/Settings put back\. 3 documents are being processed again\./)).toBeVisible();
    expect(calls.reverts[1]).toEqual({ id: "h1", confirm: true });
  });

  test("no accessibility violations, including the confirmation dialog", async ({ page }) => {
    await mockApi(page, admin);
    await mockSettings(page);
    await page.goto("/settings");
    await expect(page.getByRole("heading", { name: "Change history" })).toBeVisible();
    const check = async (label: string) => {
      const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
      expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`), label).toEqual([]);
    };
    await check("settings");
    await page.getByLabel("Passage size (tokens)").fill("256");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await check("estimate dialog");
  });

  test("the page does not overflow sideways", async ({ page }) => {
    await mockApi(page, admin);
    await mockSettings(page);
    await page.goto("/settings");
    await expect(page.getByRole("heading", { name: "Change history" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });
});

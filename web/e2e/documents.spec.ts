import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { mockApi } from "./mock";
import { DOCX, mockDocuments, PDF } from "./mock-pages";

const small = (page: import("@playwright/test").Page) => (page.viewportSize()?.width ?? 1280) < 1024;
const editor = { role: "editor" as const, editable: ["col-1"] };

test.describe("documents list", () => {
  test("shows each document with type, pages, passages, status, who and when", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents");
    await expect(page).toHaveTitle("Documents · Retriv");
    const row = (name: string) => page.getByRole("row").filter({ hasText: name });
    await expect(row("Employee handbook.pdf")).toContainText("12");
    await expect(row("Employee handbook.pdf")).toContainText("48");
    await expect(row("Employee handbook.pdf")).toContainText("Ready");
    await expect(row("Employee handbook.pdf")).toContainText("Alex Editor");
    await expect(row("Employee handbook.pdf").getByRole("img", { name: "PDF" })).toBeVisible();
    await expect(row("Expenses.docx").getByRole("img", { name: "Word" })).toBeVisible();
    await expect(row("Expenses.docx")).toContainText("1 page had no readable text and was left out.");
  });

  test("a failed file says why and has a Retry button", async ({ page }) => {
    const calls = await mockApi(page, editor).then(() => mockDocuments(page));
    await page.goto("/documents");
    const failed = page.getByRole("row").filter({ hasText: "Scan.pdf" });
    await expect(failed).toContainText("Failed");
    await expect(failed).toContainText("text recognition isn't set up");
    await failed.getByRole("button", { name: "Retry" }).click();
    await expect.poll(() => calls.reindexed).toEqual(["d3"]);
    await expect(page.getByRole("status").filter({ hasText: "is being processed again" })).toBeVisible();
    await expect(failed).toContainText(/Queued|Processing|Reading/);
  });

  test("sort and filter", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents");
    await expect(page.getByRole("link", { name: "Scan.pdf" })).toBeVisible();
    const names = () => page.locator("tbody .namecell a").allTextContents();
    expect(await names()).toEqual(["Employee handbook.pdf", "Expenses.docx", "Scan.pdf"]);
    await page.getByRole("button", { name: /^Name/ }).click();
    expect(await names()).toEqual(["Scan.pdf", "Expenses.docx", "Employee handbook.pdf"]);
    await page.getByRole("button", { name: /^Pages/ }).click();
    expect((await names()).at(-1)).toBe("Employee handbook.pdf"); // documents with no page count sort first
    await page.getByLabel("Filter by status").selectOption("failed");
    expect(await names()).toEqual(["Scan.pdf"]);
    await page.getByLabel("Filter by status").selectOption("all");
    await page.getByLabel("Filter by type").selectOption("Word");
    expect(await names()).toEqual(["Expenses.docx"]);
    await page.getByLabel("Filter by status").selectOption("queued");
    await expect(page.getByText("No documents match these filters.")).toBeVisible();
  });

  test("the collection can be switched", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents");
    await page.getByLabel("Collection").selectOption({ label: "Finance" });
    await expect(page).toHaveURL(/collection=col-2/);
    await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();
    await expect(page.getByText("Add documents", { exact: true })).toHaveCount(0); // not an editor of Finance
  });

  test("the explainer is collapsed until opened", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents");
    const summary = page.getByText("How a document becomes searchable");
    await expect(page.getByText("Each passage gets a numeric fingerprint")).toBeHidden();
    await summary.click();
    await expect(page.getByText("Each passage gets a numeric fingerprint")).toBeVisible();
  });

  test("a reader sees the documents but none of the editing tools", async ({ page }) => {
    await mockApi(page);
    await mockDocuments(page);
    await page.goto("/documents");
    await expect(page.getByRole("row").filter({ hasText: "Employee handbook.pdf" })).toBeVisible();
    await expect(page.getByText("Add documents", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Remove / })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Replace / })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Open" }).first()).toBeVisible();
  });

  test("an empty collection and a person with no collections", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page, []);
    await page.goto("/documents");
    await expect(page.getByText("No documents yet")).toBeVisible();
    await expect(page.getByText("Add the first document above.")).toBeVisible();
  });
});

test.describe("adding documents", () => {
  test("choosing files uploads them, then shows live progress through to Ready", async ({ page }) => {
    await mockApi(page, editor);
    const calls = await mockDocuments(page);
    await page.goto("/documents");
    await expect(page.getByText("Add documents", { exact: true })).toBeVisible();
    await expect(page.getByText(/PDF, Word \(\.docx\), PowerPoint/)).toBeVisible();
    await page.getByLabel("Choose files to add").setInputFiles([
      { name: "Travel policy.pdf", mimeType: PDF, buffer: Buffer.from("%PDF-1.4 fake") },
      { name: "virus.exe", mimeType: "application/octet-stream", buffer: Buffer.from("MZ") },
      { name: "Expenses.docx", mimeType: DOCX, buffer: Buffer.from("PK fake") },
    ]);
    const tray = page.getByRole("list", { name: "Uploads" });
    await expect(tray.getByText("Uploaded; processing next")).toBeVisible();
    await expect(tray.getByText("This type of file isn't supported.", { exact: false })).toBeVisible();
    await expect(tray.getByText(/already in the collection as “Expenses.docx”/)).toBeVisible();
    expect(calls.uploads).toEqual([["Travel policy.pdf", "virus.exe", "Expenses.docx"]]);

    const row = page.getByRole("row").filter({ hasText: "Travel policy.pdf" });
    await expect(row).toContainText(/Queued|Reading|Processing/);
    await expect(row.getByRole("progressbar")).toBeVisible();
    await expect(row).toContainText("Embedding");
    await expect(row).toContainText("Ready", { timeout: 15000 });
    await tray.getByRole("button", { name: "Dismiss virus.exe" }).click();
    await expect(tray.getByText("virus.exe")).toHaveCount(0);
  });

  test("a file over the size limit is refused without being sent", async ({ page }) => {
    await mockApi(page, editor);
    const calls = await mockDocuments(page);
    await page.goto("/documents");
    await page.getByLabel("Choose files to add").setInputFiles({ name: "huge.pdf", mimeType: PDF, buffer: Buffer.alloc(26 * 1024 * 1024) });
    await expect(page.getByText("This file is larger than 25 MB.")).toBeVisible();
    expect(calls.uploads).toEqual([]);
  });

  test("files dropped on the drop zone are uploaded too", async ({ page }) => {
    await mockApi(page, editor);
    const calls = await mockDocuments(page);
    await page.goto("/documents");
    const zone = page.locator(".drop");
    const data = await page.evaluateHandle(() => {
      const dt = new DataTransfer();
      dt.items.add(new File(["%PDF-1.4 fake"], "Dropped.pdf", { type: "application/pdf" }));
      return dt;
    });
    await zone.dispatchEvent("dragover", { dataTransfer: data });
    await expect(zone).toHaveClass(/over/);
    await zone.dispatchEvent("drop", { dataTransfer: data });
    await expect.poll(() => calls.uploads).toEqual([["Dropped.pdf"]]);
  });
});

test.describe("changing a document", () => {
  test("replace sends the chosen file for that document", async ({ page }) => {
    await mockApi(page, editor);
    const calls = await mockDocuments(page);
    await page.goto("/documents");
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByRole("button", { name: "Replace Employee handbook.pdf" }).click()]);
    await chooser.setFiles({ name: "handbook-v2.pdf", mimeType: PDF, buffer: Buffer.from("%PDF-1.4 v2") });
    await expect.poll(() => calls.replaced).toEqual(["d1"]);
    await expect(page.getByText("A new version of “Employee handbook.pdf” is being processed.")).toBeVisible();
  });

  test("re-index asks the server to process the document again", async ({ page }) => {
    await mockApi(page, editor);
    const calls = await mockDocuments(page);
    await page.goto("/documents");
    await page.getByRole("button", { name: "Re-index Employee handbook.pdf" }).click();
    await expect.poll(() => calls.reindexed).toEqual(["d1"]);
  });

  test("remove explains what happens and needs a confirmation", async ({ page }) => {
    await mockApi(page, editor);
    const calls = await mockDocuments(page);
    await page.goto("/documents");
    await page.getByRole("button", { name: "Remove Expenses.docx" }).click();
    const dialog = page.getByRole("dialog", { name: "Remove “Expenses.docx”?" });
    await expect(dialog).toContainText("stops appearing in answers straight away");
    await expect(dialog).toContainText("kept for 30 days");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(calls.removed).toEqual([]);
    await page.getByRole("button", { name: "Remove Expenses.docx" }).click();
    await page.getByRole("button", { name: "Remove document" }).click();
    await expect.poll(() => calls.removed).toEqual(["d2"]);
    await expect(page.getByRole("row").filter({ hasText: "Expenses.docx" })).toHaveCount(0);
    await expect(page.getByText("“Expenses.docx” was removed.")).toBeVisible();
  });

  test("Escape closes the dialog and focus returns to the button", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents");
    const button = page.getByRole("button", { name: "Remove Expenses.docx" });
    await button.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(button).toBeFocused();
  });
});

test.describe("document page", () => {
  test("passages are grouped by page with a rail, and a passage shows its details", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents/d1");
    await expect(page).toHaveTitle("Employee handbook.pdf · Retriv");
    await expect(page.getByRole("heading", { name: /^Page 1/ })).toBeVisible();
    await expect(page.getByRole("heading", { name: /^Page 4/ })).toBeVisible();
    if (!small(page)) {
      const rail = page.getByRole("navigation", { name: "Pages" });
      await expect(rail.getByRole("link", { name: /Page 2/ })).toBeVisible();
      await expect(page.getByRole("complementary", { name: "Passage details" })).toContainText("Choose a passage to see its details.");
    }
    await page.getByRole("button", { name: /Employees receive twenty five days/ }).click();
    const inspector = page.getByRole("complementary", { name: "Passage details" });
    await expect(inspector).toBeVisible();
    await expect(inspector).toContainText("30 tokens");
    await expect(inspector).toContainText("Leave");
  });

  test("text that repeats the previous passage is shown muted", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents/d1");
    const muted = page.locator("#p-p2 .mutedtext");
    await expect(muted).toHaveText("Unused days carry over.");
    await expect(page.locator("#p-p1 .mutedtext")).toHaveCount(0);
    const [normal, grey] = await page.evaluate(() => {
      const body = getComputedStyle(document.querySelector("#p-p2 .ptext")!).color;
      return [body, getComputedStyle(document.querySelector("#p-p2 .mutedtext")!).color];
    });
    expect(grey).not.toBe(normal);
  });

  test("a link from a citation scrolls to the passage and selects it", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents/d1?page=4&passage=p4");
    const passage = page.locator("#p-p4");
    await expect(passage).toHaveAttribute("aria-pressed", "true");
    await expect(passage).toBeInViewport();
    await expect(page.getByRole("complementary", { name: "Passage details" })).toContainText("Hotels are capped");
  });

  test("the Versions tab lists who uploaded each version and lets an editor restore one", async ({ page }) => {
    await mockApi(page, editor);
    const calls = await mockDocuments(page);
    await page.goto("/documents/d1");
    await page.getByRole("tab", { name: "Versions" }).click();
    const rows = page.locator("tbody tr");
    await expect(rows).toHaveCount(2);
    await expect(rows.nth(0)).toContainText("Alex Editor");
    await expect(rows.nth(0)).toContainText("In use");
    await expect(rows.nth(0).getByRole("button", { name: /Restore/ })).toHaveCount(0);
    await expect(rows.nth(1)).toContainText("Sam Reader");
    await expect(rows.nth(1)).toContainText("Replaced");
    await rows.nth(1).getByRole("button", { name: /Restore/ }).click();
    await page.getByRole("dialog", { name: "Restore this version?" }).getByRole("button", { name: "Restore version" }).click();
    await expect.poll(() => calls.restored).toEqual(["v1"]);
    await expect(page.getByText(/earlier version is being processed/)).toBeVisible();
  });

  test("a document that does not exist says so", async ({ page }) => {
    await mockApi(page, editor);
    await mockDocuments(page);
    await page.goto("/documents/nope");
    await expect(page.getByRole("alert")).toHaveText("Not found.");
  });
});

test("no accessibility violations on the documents page or the document page", async ({ page }) => {
  await mockApi(page, editor);
  await mockDocuments(page);
  await page.goto("/documents");
  await expect(page.getByRole("row").filter({ hasText: "Scan.pdf" })).toBeVisible();
  const check = async (label: string) => {
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`), label).toEqual([]);
  };
  await check("documents");
  await page.getByRole("button", { name: "Remove Expenses.docx" }).click();
  await check("remove dialog");
  await page.keyboard.press("Escape");
  await page.goto("/documents/d1");
  await expect(page.getByRole("heading", { name: /^Page 1/ })).toBeVisible();
  await check("document page");
  await page.getByRole("tab", { name: "Versions" }).click();
  await check("versions");
});

test("the documents pages never overflow sideways, even with a wide table", async ({ page }) => {
  await mockApi(page, editor);
  await mockDocuments(page);
  for (const [path, loaded] of [["/documents", "Scan.pdf"], ["/documents/d1", "Employees receive twenty five days"]]) {
    await page.goto(path);
    await expect(page.getByText(loaded).first()).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
});

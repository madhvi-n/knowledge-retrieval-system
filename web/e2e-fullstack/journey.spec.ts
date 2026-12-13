import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test, type Page } from "@playwright/test";

const PASSWORD = "e2e correct horse battery";
const PDF = resolve(import.meta.dirname, "../../tests/fixtures/AI_QnA_Guide_Extended.pdf");
const pdfFile = () => ({ name: "AI_QnA_Guide_Extended.pdf", mimeType: "application/pdf", buffer: readFileSync(PDF) });
const QUESTION = "What is robotics in the context of AI?";

async function signIn(page: Page, email: string) {
  await page.context().clearCookies();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/ask$/);
}

async function ask(page: Page, question: string) {
  await page.getByLabel("Your question").fill(question);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("button", { name: "Copy answer" }).or(page.getByText("The documents don't cover this", { exact: true }))).toBeVisible({ timeout: 30_000 });
}

// One story, in order: the same data carries from step to step.
test.describe.configure({ mode: "serial" });

test("nothing is indexed yet, so the editor is invited to add documents", async ({ page }) => {
  await signIn(page, "editor@example.com");
  await expect(page.getByRole("heading", { name: "Add a document to start" })).toBeVisible();
  await page.getByRole("link", { name: "Add documents" }).click();
  await expect(page).toHaveURL(/\/documents/);
});

test("an editor uploads a PDF and a Markdown file and watches them become ready", async ({ page }) => {
  await signIn(page, "editor@example.com");
  await page.goto("/documents");
  await page.getByLabel("Choose files to add").setInputFiles([
    pdfFile(),
    { name: "Travel policy.md", mimeType: "text/markdown", buffer: Buffer.from("# Travel policy\n\nHotels are capped at two hundred dollars a night and every receipt must be kept for audit. Flights must be booked at least fourteen days before departure through the approved travel portal.\n") },
  ]);
  const tray = page.getByRole("list", { name: "Uploads" });
  await expect(tray.getByText("Uploaded; processing next")).toHaveCount(2);
  for (const name of ["AI_QnA_Guide_Extended.pdf", "Travel policy.md"]) {
    const row = page.getByRole("row").filter({ hasText: name });
    await expect(row).toContainText("Ready", { timeout: 60_000 });
  }
  const pdfRow = page.getByRole("row").filter({ hasText: "AI_QnA_Guide_Extended.pdf" });
  await expect(pdfRow.getByRole("img", { name: "PDF" })).toBeVisible();
  await expect(pdfRow).toContainText("Eddie Editor");
  expect(Number((await pdfRow.locator("td.num").nth(0).textContent()) ?? "0")).toBeGreaterThan(1); // pages
  expect(Number((await pdfRow.locator("td.num").nth(1).textContent()) ?? "0")).toBeGreaterThan(3); // passages
});

test("uploading the same file again is skipped, and a binary file is refused with a reason", async ({ page }) => {
  await signIn(page, "editor@example.com");
  await page.goto("/documents");
  await page.getByLabel("Choose files to add").setInputFiles([
    pdfFile(),
    { name: "program.exe", mimeType: "application/octet-stream", buffer: Buffer.from([0x4d, 0x5a, 0x90, 0x00, ...Array(300).fill(1)]) },
  ]);
  const tray = page.getByRole("list", { name: "Uploads" });
  await expect(tray.getByText(/already in the collection as “AI_QnA_Guide_Extended.pdf”/)).toBeVisible();
  await expect(tray.getByText(/This type of file isn't supported/)).toBeVisible();
});

test("a reader asks a question and gets a cited answer with the passages behind it", async ({ page }) => {
  await signIn(page, "reader@example.com");
  await expect(page.getByText("Index ready")).toBeVisible();
  await ask(page, QUESTION);
  const answer = page.getByRole("region", { name: "Question and answer" });
  await expect(answer.getByText("gemini-3.5-flash-lite")).toBeVisible(); // the model name from the stored settings
  await expect(answer.getByRole("button", { name: "Source 1" })).toBeVisible();
  await expect(page).toHaveURL(/\/ask\/[0-9a-f-]{36}$/);

  await answer.getByRole("button", { name: "Source 1" }).click();
  const panel = page.getByRole("complementary", { name: "Sources" });
  await expect(panel.locator(".for")).toHaveText(QUESTION);
  const detail = panel.getByLabel("Passage 1");
  await expect(detail).toContainText("AI_QnA_Guide_Extended.pdf");
  await expect(detail.getByText(/Page \d+/).first()).toBeVisible();
  await expect(detail).toContainText("Why this passage was used");
  await expect(detail).toContainText(/cosine/);
});

test("the citation link opens the document at that passage", async ({ page }) => {
  await signIn(page, "reader@example.com");
  await page.getByRole("link", { name: QUESTION }).first().click();
  await page.getByRole("button", { name: "Source 1" }).click();
  await page.getByRole("link", { name: /Open page \d+ in the document/ }).click();
  await expect(page).toHaveURL(/\/documents\/[0-9a-f-]{36}\?page=\d+&passage=/);
  await expect(page.locator(".passage[aria-pressed='true']")).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Passage details" })).toContainText("tokens");
});

test("feedback is saved with the answer and survives opening the conversation again", async ({ page }) => {
  await signIn(page, "reader@example.com");
  await page.getByRole("link", { name: QUESTION }).first().click();
  await page.getByRole("button", { name: "Bad answer" }).click();
  await page.getByLabel("Incomplete").check();
  await page.getByLabel("Comment (optional)").fill("Missing detail on sensors.");
  await page.getByRole("button", { name: "Send feedback" }).click();
  await expect(page.getByRole("button", { name: "Bad answer" })).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(page.getByRole("button", { name: "Bad answer" })).toHaveAttribute("aria-pressed", "true");
});

test("a person with no access to the collection sees nothing from it", async ({ page }) => {
  await signIn(page, "outsider@example.com");
  await page.goto("/documents");
  await expect(page.getByText("You don't have access to any collections yet.")).toBeVisible();
  await page.goto("/ask");
  await ask(page, QUESTION);
  await expect(page.getByText("The documents don't cover this", { exact: true })).toBeVisible();
  await expect(page.getByText("Collections searched: none")).toBeVisible();
  await expect(page.getByText("AI_QnA_Guide_Extended")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Source \d/ })).toHaveCount(0);
});

test("a reader cannot reach a document they should not edit or settings they should not change", async ({ page }) => {
  await signIn(page, "reader@example.com");
  await page.goto("/documents");
  await expect(page.getByRole("row").filter({ hasText: "Travel policy.md" })).toBeVisible();
  await expect(page.getByText("Add documents", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Remove / })).toHaveCount(0);
  await page.goto("/settings");
  await expect(page.getByText("Only admins can change settings.")).toBeVisible();
});

test("an editor replaces a file and the versions tab shows both", async ({ page }) => {
  await signIn(page, "editor@example.com");
  await page.goto("/documents");
  const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByRole("button", { name: "Replace Travel policy.md" }).click()]);
  await chooser.setFiles({
    name: "Travel policy v2.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# Travel policy\n\nHotels are capped at two hundred and fifty dollars a night. Receipts must be kept for audit, and flights are booked through the approved portal at least ten days ahead.\n"),
  });
  await expect(page.getByRole("status").filter({ hasText: "A new version of “Travel policy.md” is being processed." })).toBeVisible();
  const row = page.getByRole("row").filter({ hasText: "Travel policy.md" });
  await expect(row).toContainText("Ready", { timeout: 60_000 });
  await page.getByRole("link", { name: "Travel policy.md" }).click();
  await page.getByRole("tab", { name: "Versions" }).click();
  await expect(page.locator("tbody tr")).toHaveCount(2);
  // The list says Ready from the old version until the new one is processed, so wait for the switch.
  await expect(async () => {
    await page.reload();
    await page.getByRole("tab", { name: "Versions" }).click();
    await expect(page.locator("tbody tr").first()).toContainText("In use", { timeout: 2000 });
  }).toPass({ timeout: 60_000 });
  await expect(page.locator("tbody tr").nth(1)).toContainText("Replaced");
  await page.getByRole("tab", { name: "Passages" }).click();
  await expect(page.getByText(/two hundred and fifty dollars/)).toBeVisible(); // the new text is what is searchable
});

test("an admin changes a setting without a re-index and the next answer follows it", async ({ page }) => {
  await signIn(page, "admin@example.com");
  await page.goto("/settings");
  await page.getByLabel("Passages sent to the model").fill("1");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Settings saved." })).toBeVisible();
  await expect(page.locator(".history > li").first()).toContainText("Passages sent to the model");

  await page.goto("/ask");
  await ask(page, "What is machine learning and how does it work?");
  await page.getByRole("button", { name: "Source 1" }).first().click();
  await expect(page.getByText("1 passage,")).toBeVisible();
});

test("an admin changes the passage size, confirms the estimate, and every document is processed again", async ({ page }) => {
  await signIn(page, "admin@example.com");
  await page.goto("/settings");
  await page.getByLabel("Passage size (tokens)").fill("256");
  await page.getByLabel("Overlap between passages (tokens)").fill("32");
  await page.getByRole("button", { name: "Save changes" }).click();
  const dialog = page.getByRole("dialog", { name: "Process every document again?" });
  await expect(dialog).toContainText("Documents");
  await expect(dialog).toContainText(/about \$|under \$0\.01/);
  await dialog.getByRole("button", { name: "Process every document again" }).click();
  await expect(page.getByRole("status").filter({ hasText: /documents are being processed again/ })).toBeVisible();

  await page.goto("/documents");
  for (const name of ["AI_QnA_Guide_Extended.pdf", "Travel policy.md"]) {
    await expect(page.getByRole("row").filter({ hasText: name })).toContainText("Ready", { timeout: 60_000 });
  }
  await page.getByRole("link", { name: "AI_QnA_Guide_Extended.pdf" }).click();
  await page.getByRole("tab", { name: "Versions" }).click();
  await expect(page.locator("tbody tr")).toHaveCount(2); // the original and the re-indexed one
  await expect(page.locator("tbody tr").first()).toContainText("In use");

  await page.goto("/ask");
  await ask(page, "What is robotics in the context of AI?");
  await expect(page.getByRole("button", { name: "Source 1" }).first()).toBeVisible();
});

test("the editor can restore the earlier version and the settings history shows both changes", async ({ page }) => {
  await signIn(page, "editor@example.com");
  await page.goto("/documents");
  await page.getByRole("link", { name: "Travel policy.md" }).click();
  await page.getByRole("tab", { name: "Versions" }).click();
  await page.locator("tbody tr").nth(1).getByRole("button", { name: /Restore/ }).click();
  await page.getByRole("button", { name: "Restore version" }).click();
  await expect(page.getByText(/earlier version is being processed/)).toBeVisible();

  await signIn(page, "admin@example.com");
  await page.goto("/settings");
  const rows = page.locator(".history > li");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText("Passage size");
  await expect(rows.nth(1)).toContainText("Passages sent to the model");
});

test.afterAll(() => {
  // keep the fixture referenced so a missing file fails loudly
  expect(readFileSync(PDF).length).toBeGreaterThan(1000);
});

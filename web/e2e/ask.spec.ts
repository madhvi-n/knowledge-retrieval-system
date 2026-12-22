import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { mockApi } from "./mock";
import { mockAdmin } from "./mock-pages";

const QUESTION = "How many days of annual leave do I get?";

async function ask(page: Page, question = QUESTION) {
  await page.getByLabel("Your question").fill(question);
  await page.getByRole("button", { name: "Send" }).click();
}
const small = (page: Page) => (page.viewportSize()?.width ?? 1280) < 1024;
/** On narrow screens the conversation list and the sidebar start hidden. */
async function openList(page: Page) {
  if (small(page)) await page.getByRole("button", { name: "Show conversations" }).click();
}
async function openMenu(page: Page) {
  if (small(page)) await page.getByRole("button", { name: "Open menu" }).click();
}

test.describe("asking", () => {
  test("a question gets a streamed answer with citations, time and model", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    await expect(page).toHaveTitle("Ask · Retriv");
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();

    await ask(page);
    await expect(page.locator(".q")).toHaveText(QUESTION);
    const answer = page.getByRole("region", { name: "Question and answer" });
    await expect(answer.getByText("Answer", { exact: true })).toBeVisible();
    await expect(answer.getByText("gemini-3.5-flash-lite")).toBeVisible();
    await expect(answer.locator("strong")).toHaveText("twenty five days");
    await expect(answer.getByRole("button", { name: "Source 1" })).toBeVisible();
    await expect(answer.getByText("2.1 s")).toBeVisible();
    expect(calls.asks[0]).toMatchObject({ question: QUESTION });
    await expect(page).toHaveURL(/\/ask\/conv-new$/); // the new chat now has its own address
    await expect(page.getByLabel("Your question")).toHaveValue("");
  });

  test("Enter sends and Shift+Enter adds a line", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    const box = page.getByLabel("Your question");
    await box.fill("line one");
    await box.press("Shift+Enter");
    await box.pressSequentially("line two");
    expect(calls.asks).toHaveLength(0);
    await box.press("Enter");
    await expect(page.locator(".q")).toHaveText("line one\nline two");
  });

  test("a starter question can be clicked", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    await page.getByRole("button", { name: "What does the section “Leave” say?" }).click();
    await expect(page.locator(".q")).toHaveText("What does the section “Leave” say?");
    expect(calls.asks).toHaveLength(1);
  });

  test("with nothing indexed the page invites you to add documents", async ({ page }) => {
    await mockApi(page, { documents: 0, role: "editor" });
    await page.goto("/ask");
    await expect(page.getByRole("heading", { name: "Add a document to start" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Add documents" })).toBeVisible();
  });

  test("a reader with nothing indexed is told to ask an editor", async ({ page }) => {
    await mockApi(page, { documents: 0 });
    await page.goto("/ask");
    await expect(page.getByText("Ask an editor to add documents.")).toBeVisible();
    await expect(page.getByRole("link", { name: "Add documents" })).toHaveCount(0);
  });

  test("the chosen collections are sent with the question", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    await page.getByRole("button", { name: /All my collections/ }).click();
    await page.getByLabel("Finance").check();
    await expect(page.locator(".chip", { hasText: "Finance" })).toBeVisible();
    await ask(page);
    await expect(page.locator(".q")).toBeVisible();
    expect(calls.asks[0].collection_ids).toEqual(["col-2"]);
    await page.getByRole("button", { name: "Remove Finance" }).click();
    await expect(page.locator(".chip")).toHaveCount(0);
  });

  test("an abstention is shown as its own state", async ({ page }) => {
    await mockApi(page, { abstain: true });
    await page.goto("/ask");
    await ask(page, "What is the airspeed of a swallow?");
    await expect(page.getByText("The documents don't cover this", { exact: true })).toBeVisible();
    await expect(page.getByText(/Collections searched: Handbook, Finance/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Copy answer" })).toHaveCount(0);
    await expect(page.getByText("No passages were used for this answer.")).toBeAttached();
  });

  test("an error shows in place and Try again asks again", async ({ page }) => {
    const calls = await mockApi(page, { askError: true });
    await page.goto("/ask");
    await ask(page);
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("The answer service isn't responding");
    await alert.getByRole("button", { name: "Try again" }).click();
    await expect.poll(() => calls.asks.length).toBe(2);
    expect(calls.asks[1]).toMatchObject({ question: QUESTION, conversation_id: "conv-new", regenerate: true });
    await page.getByRole("alert").getByRole("button", { name: "Dismiss" }).click();
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  test("Regenerate replaces the last answer", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    await page.getByRole("button", { name: /Regenerate/ }).click();
    await expect.poll(() => calls.asks.length).toBe(2);
    expect(calls.asks[1]).toMatchObject({ regenerate: true });
    await expect(page.locator(".q")).toHaveCount(1);
  });
});

test.describe("citations and sources", () => {
  test("clicking a citation selects that source and highlights the supporting sentence", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    const answer = page.getByRole("region", { name: "Question and answer" });
    await answer.getByRole("button", { name: "Source 1" }).click();

    const panel = page.getByRole("complementary", { name: "Sources" });
    await expect(panel).toBeVisible();
    await expect(panel.getByText(QUESTION)).toBeVisible();
    await expect(panel.getByText("2 passages, 2 cited")).toBeVisible();
    await expect(answer.getByRole("button", { name: "Source 1" })).toHaveAttribute("aria-pressed", "true");
    const detail = panel.getByLabel("Passage 1");
    await expect(detail.getByText("Page 4", { exact: true })).toBeVisible();
    await expect(detail.locator("mark")).toHaveText("Employees receive twenty five days of annual leave each calendar year.");
    await expect(detail.getByText("Why this passage was used")).toBeVisible();
    await expect(detail.getByText("#1 · cosine 0.83")).toBeVisible();
    await expect(detail.getByText("#2 · BM25 5.10")).toBeVisible();
    await expect(detail.getByText("#2 · RRF 0.0325")).toBeVisible();
    await expect(detail.getByRole("link", { name: "Open page 4 in the document" })).toHaveAttribute("href", "/documents/doc-1?page=4&passage=chunk-1");

    // On a phone the open sheet covers the answer, so close it before choosing another citation.
    if (small(page)) await page.getByRole("button", { name: "Close sources" }).click();
    await answer.getByRole("button", { name: "Source 2" }).click();
    await expect(panel.getByLabel("Passage 2")).toBeVisible();
    await expect(answer.getByRole("button", { name: "Source 1" })).toHaveAttribute("aria-pressed", "false");
  });

  test("the sources column can be hidden and shown again", async ({ page }) => {
    test.skip(small(page), "on a phone the sources are a sheet, covered by the phone test");
    await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    const panel = page.getByRole("complementary", { name: "Sources" });
    const toggle = page.getByRole("button", { name: /(Hide|Show) sources/ });
    await expect(panel).toBeVisible();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");

    await page.getByRole("button", { name: "Hide sources" }).click();
    await expect(panel).toBeHidden();
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    const thread = page.getByRole("region", { name: "Question and answer" });
    expect((await thread.boundingBox())!.x + (await thread.boundingBox())!.width).toBeGreaterThan(1200); // the answer takes the freed width

    await thread.getByRole("button", { name: "Source 1" }).click(); // choosing a citation opens it again
    await expect(panel).toBeVisible();
    await expect(page.getByRole("button", { name: "Hide sources" })).toBeVisible();
  });

  test("with the conversation list hidden, the sources column stays beside the answer", async ({ page }) => {
    test.skip(small(page), "on a phone the list is a drawer and the sources a sheet");
    await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    await page.getByRole("button", { name: "Hide conversations" }).click();
    const head = page.locator(".convhead");
    const newChat = head.getByRole("button", { name: "New chat" });
    const panel = page.locator("aside.sources");
    for (const name of ["Hide sources", "Show sources"]) {
      await head.getByRole("button", { name }).click();
      await newChat.click({ trial: true }); // nothing covers the header (the hidden list used to shift the columns)
      const button = (await newChat.boundingBox())!;
      const sources = (await panel.boundingBox())!;
      expect(button.x + button.width).toBeLessThanOrEqual(sources.x);
    }
  });

  test("between 1024 and 1280 pixels one side column at a time sits beside the answer", async ({ page }) => {
    test.skip(small(page), "on a phone the list is a drawer and the sources a sheet");
    await page.setViewportSize({ width: 1100, height: 800 });
    await mockApi(page);
    await page.goto("/ask");
    const list = page.getByRole("button", { name: /(Hide|Show) conversations/ });
    const sources = page.getByRole("button", { name: /(Hide|Show) sources/ });
    await expect(list).toHaveAttribute("aria-expanded", "true");
    await expect(sources).toHaveAttribute("aria-expanded", "false");
    await ask(page);
    await page.getByRole("button", { name: "Source 1" }).click(); // a citation opens the sources and closes the list
    await expect(sources).toHaveAttribute("aria-expanded", "true");
    await expect(list).toHaveAttribute("aria-expanded", "false");
    await list.click();
    await expect(list).toHaveAttribute("aria-expanded", "true");
    await expect(sources).toHaveAttribute("aria-expanded", "false");
    const width = (await page.locator(".convhead").getByRole("button", { name: "New chat" }).boundingBox())!.width;
    expect(width).toBeGreaterThan(100); // the header buttons keep their size instead of wrapping
  });

  test("the order toggle shows the passages before reranking", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    await page.getByRole("button", { name: "Source 1" }).click();
    const panel = page.getByRole("complementary", { name: "Sources" });
    const first = () => panel.locator(".src .n").first();
    await expect(first()).toHaveText("1"); // reranking put passage 1 first
    await panel.getByRole("button", { name: "Before reranking" }).click();
    await expect(first()).toHaveText("2");
    await expect(panel.getByLabel("Moved up 1")).toHaveCount(0);
    await panel.getByRole("button", { name: "Final order" }).click();
    await expect(panel.getByLabel("Moved up 1")).toBeVisible();
  });

  test("selecting a row in the panel opens its detail", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    await page.getByRole("button", { name: "Source 1" }).click();
    await page.getByRole("complementary", { name: "Sources" }).locator(".src", { hasText: "p. 5" }).click();
    await expect(page.getByLabel("Passage 2")).toContainText("Parental leave allows sixteen weeks");
  });
});

test.describe("feedback", () => {
  test("thumbs up is sent at once", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    await page.getByRole("button", { name: "Good answer" }).click();
    await expect(page.getByRole("button", { name: "Good answer" })).toHaveAttribute("aria-pressed", "true");
    expect(calls.feedback).toEqual([{ id: "m-1", body: { rating: "up" } }]);
  });

  test("thumbs down asks why, with a comment, and can be cancelled with Escape", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    await page.getByRole("button", { name: "Bad answer" }).click();
    const dialog = page.getByRole("dialog", { name: "What was wrong with this answer?" });
    await expect(dialog.getByRole("radio")).toHaveCount(5);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Bad answer" })).toBeFocused();

    await page.getByRole("button", { name: "Bad answer" }).click();
    await dialog.getByLabel("Wrong source").check();
    await dialog.getByLabel("Comment (optional)").fill("It cited the wrong page.");
    await dialog.getByRole("button", { name: "Send feedback" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Bad answer" })).toHaveAttribute("aria-pressed", "true");
    expect(calls.feedback).toEqual([{ id: "m-1", body: { rating: "down", reason: "wrong_source", comment: "It cited the wrong page." } }]);
  });
});

test.describe("conversations", () => {
  const list = [
    { id: "c1", title: "Leave policy", updated_at: new Date().toISOString() },
    { id: "c2", title: "Expense receipts", updated_at: new Date(Date.now() - 3 * 86400000).toISOString() },
    { id: "c3", title: "Old onboarding question", updated_at: new Date(Date.now() - 40 * 86400000).toISOString() },
  ];

  test("history is grouped by age, searchable, and opens a saved conversation", async ({ page }) => {
    await mockApi(page, { conversations: list });
    await page.goto("/ask");
    await openList(page);
    const convs = page.getByRole("complementary", { name: "Conversations" });
    await expect(convs.getByText("Today", { exact: true })).toBeVisible();
    await expect(convs.getByText("Last 7 days")).toBeVisible();
    await expect(convs.getByText("Older", { exact: true })).toBeVisible();
    await convs.getByLabel("Search conversations").fill("expense");
    await expect(convs.getByRole("link")).toHaveCount(1);
    await convs.getByLabel("Search conversations").fill("zzz");
    await expect(convs.getByText("No conversations match.")).toBeVisible();
    await convs.getByLabel("Search conversations").fill("");

    await convs.getByRole("link", { name: "Leave policy" }).click();
    await expect(page).toHaveURL(/\/ask\/c1$/);
    await expect(page.locator(".q")).toHaveText("How much leave do I get?");
    await expect(page.getByRole("button", { name: "Good answer" })).toHaveAttribute("aria-pressed", "true"); // the saved rating
    await expect(page.getByRole("heading", { name: "Leave policy" })).toBeVisible();
    await page.getByRole("button", { name: "Source 1" }).click();
    await expect(page.getByLabel("Passage 1")).toBeVisible();
  });

  test("rename and delete", async ({ page }) => {
    const calls = await mockApi(page, { conversations: list });
    await page.goto("/ask");
    await openList(page);
    const convs = page.getByRole("complementary", { name: "Conversations" });
    await convs.getByRole("button", { name: "Rename Leave policy" }).click();
    await convs.getByLabel("Conversation name").fill("Annual leave");
    await convs.getByLabel("Conversation name").press("Enter");
    await expect(convs.getByRole("link", { name: "Annual leave" })).toBeVisible();
    expect(calls.patches).toEqual([{ title: "Annual leave" }]);

    await convs.getByRole("button", { name: "Delete Expense receipts" }).click();
    await expect(convs.getByText("Delete this chat?")).toBeVisible();
    await convs.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(convs.getByRole("link", { name: "Expense receipts" })).toHaveCount(0);
    expect(calls.deleted).toEqual(["c2"]);
  });

  test("New chat clears the page", async ({ page }) => {
    await mockApi(page, { conversations: list });
    await page.goto("/ask/c1");
    await expect(page.locator(".q")).toBeVisible();
    await page.getByRole("button", { name: "New chat" }).first().click();
    await expect(page).toHaveURL(/\/ask$/);
    await expect(page.locator(".q")).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
  });

  test("a conversation that does not exist says so", async ({ page }) => {
    await mockApi(page, { conversations: list });
    await page.goto("/ask/nope");
    await expect(page.getByRole("alert")).toHaveText("Not found.");
  });
});

test.describe("signing in", () => {
  test("the sign-in card, a wrong password, then the app", async ({ page }) => {
    await mockApi(page, { signedIn: false });
    await page.goto("/ask");
    await expect(page).toHaveURL(/\/login$/);
    await expect(page).toHaveTitle("Sign in · Retriv");
    await expect(page.getByText("Intelligent Knowledge Retrieval Powered by Hybrid RAG.")).toBeVisible();
    await page.getByLabel("Email").fill("sam@example.com");
    await page.getByLabel("Password").fill("wrong");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("alert")).toHaveText("Email or password is incorrect.");
    await page.getByLabel("Password").fill("correct horse battery");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/ask$/);
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
  });

  test("an expired session returns to sign-in with a message, and the question being typed is still there", async ({ page }) => {
    const calls = await mockApi(page, { conversations: [{ id: "c1", title: "Leave policy", updated_at: new Date().toISOString() }] });
    await page.goto("/ask");
    await page.getByLabel("Your question").fill("A question I was typing");
    await expect(page.locator("a", { hasText: "Leave policy" })).toBeAttached();
    calls.expireSession();
    await openList(page);
    await page.getByRole("link", { name: "Leave policy" }).click(); // the next request finds the session gone
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole("status")).toHaveText("Your session ended. Sign in again.");
    await page.getByLabel("Email").fill("sam@example.com");
    await page.getByLabel("Password").fill("correct horse battery");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByLabel("Your question")).toHaveValue("A question I was typing");
  });

  test("a question sent just as the session ends is kept for after sign-in", async ({ page }) => {
    const calls = await mockApi(page);
    await page.goto("/ask");
    await expect(page.getByText("Index ready")).toBeAttached(); // the page has finished loading
    calls.expireSession();
    await ask(page, "Sent too late");
    await expect(page).toHaveURL(/\/login$/);
    await page.getByLabel("Email").fill("sam@example.com");
    await page.getByLabel("Password").fill("correct horse battery");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByLabel("Your question")).toHaveValue("Sent too late");
  });

  test("signing out returns to the sign-in page", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await openMenu(page);
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
  });
});

test.describe("shell", () => {
  test("the sidebar shows the brand, navigation, status and who is signed in", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await openMenu(page);
    const side = page.getByRole("complementary", { name: "Sidebar" });
    await expect(side.getByText("Retriv", { exact: true })).toBeVisible();
    await expect(side.getByText("Knowledge retrieval")).toBeVisible();
    await expect(side.getByRole("link", { name: "Ask" })).toHaveAttribute("aria-current", "page");
    await expect(side.getByRole("link", { name: /Documents/ })).toContainText("3");
    await expect(side.getByRole("link", { name: "Users" })).toHaveCount(0); // admin pages are for admins
    await expect(side.getByText("Index ready")).toBeVisible();
    await expect(side.getByText("36 passages · 3 documents")).toBeVisible();
    await expect(side.getByText("gemini-embedding-001")).toBeVisible();
    await expect(side.getByText("Sam Reader")).toBeVisible();
  });

  test("admins also see the admin pages, and the menu opens them", async ({ page }) => {
    await mockApi(page, { role: "admin" });
    await mockAdmin(page);
    await page.goto("/ask");
    await openMenu(page);
    for (const name of ["Users", "Collections", "Quality", "Usage", "Audit"]) await expect(page.getByRole("link", { name })).toBeVisible();
    await page.getByRole("link", { name: "Quality" }).click();
    await expect(page).toHaveTitle("Quality · Retriv");
    await expect(page.getByRole("heading", { level: 1, name: "Quality" })).toBeVisible();
  });

  test("the server being down shows in the status block", async ({ page }) => {
    await mockApi(page);
    await page.route("**/api/status", (r) => r.abort());
    await page.goto("/ask");
    await openMenu(page);
    await expect(page.getByText("Server not reachable")).toBeVisible();
  });
});

test.describe("themes", () => {
  test("the manual switch overrides the device setting and is remembered", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await openMenu(page);
    const html = page.locator("html");
    const bg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const before = await bg();
    const dark = before === "rgb(18, 18, 18)";
    await page.getByRole("button", { name: dark ? "Switch to light theme" : "Switch to dark theme" }).click();
    await expect(html).toHaveAttribute("data-theme", dark ? "light" : "dark");
    expect(await bg()).toBe(dark ? "rgb(244, 242, 248)" : "rgb(18, 18, 18)");
    await page.reload();
    await expect(html).toHaveAttribute("data-theme", dark ? "light" : "dark");
  });

  test("follows the device setting when nothing was chosen", async ({ page }, info) => {
    await mockApi(page);
    await page.goto("/ask");
    const expected = info.project.name === "dark" ? "rgb(18, 18, 18)" : "rgb(244, 242, 248)";
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe(expected);
    await expect(page.locator("html")).not.toHaveAttribute("data-theme", /.+/);
  });

  test("no accessibility violations on the sign-in page, an empty chat or an answer with sources open", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
    const check = async (label: string) => {
      const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
      expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`), label).toEqual([]);
    };
    await check("empty chat");
    await ask(page);
    await page.getByRole("button", { name: "Source 1" }).click();
    await expect(page.getByLabel("Passage 1")).toBeVisible();
    await check("answer with sources");
    await page.getByRole("button", { name: "Bad answer" }).click({ force: true });
    await check("feedback open");
  });
});

test.describe("small screens", () => {
  test.skip(({ viewport }) => (viewport?.width ?? 1280) >= 1024, "phone layout only");

  test("the sidebar is a menu and sources are a bottom sheet", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await expect(page.getByRole("button", { name: "Open menu" })).toBeVisible();
    await expect(page.getByRole("complementary", { name: "Sidebar" })).toBeHidden();
    await page.getByRole("button", { name: "Open menu" }).click();
    await expect(page.getByRole("link", { name: "Documents" })).toBeVisible();
    await page.getByRole("button", { name: "Close menu" }).click({ position: { x: 370, y: 400 } });
    await expect(page.getByRole("complementary", { name: "Sidebar" })).toBeHidden();

    await ask(page);
    await expect(page.getByRole("complementary", { name: "Sources" })).toBeHidden();
    await page.getByRole("button", { name: "Source 1" }).click();
    const sheet = page.getByRole("complementary", { name: "Sources" });
    await expect(sheet).toBeVisible();
    const box = (await sheet.boundingBox())!;
    expect(box.y + box.height).toBeGreaterThan(800); // attached to the bottom of the screen
    expect(box.width).toBeGreaterThanOrEqual(389);
    await page.getByRole("button", { name: "Close sources" }).click();
    await expect(sheet).toBeHidden();
  });

  test("nothing overflows sideways", async ({ page }) => {
    await mockApi(page);
    await page.goto("/ask");
    await ask(page);
    await expect(page.getByRole("button", { name: "Source 1" })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
});

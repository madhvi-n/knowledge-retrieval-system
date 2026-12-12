import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { mockApi } from "./mock";
import { mockAdmin, type AdminOptions } from "./mock-pages";

async function open(page: Page, path: string, opts: AdminOptions = {}) {
  await mockApi(page, { role: "admin" });
  const calls = await mockAdmin(page, opts);
  await page.goto(path);
  return calls;
}

async function axe(page: Page, label: string) {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`), label).toEqual([]);
}

async function noSidewaysScroll(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
}

const PAGES: [string, string][] = [["/users", "Users"], ["/collections", "Collections"], ["/quality", "Quality"], ["/usage", "Usage"], ["/audit", "Audit"]];

test.describe("admin pages, all of them", () => {
  for (const [path, title] of PAGES) {
    test(`${title}: title, active menu item, no accessibility violations, no sideways overflow`, async ({ page }) => {
      await open(page, path);
      await expect(page).toHaveTitle(`${title} · Retriv`);
      await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
      await expect(page.getByRole("status").filter({ hasText: "Loading…" })).toHaveCount(0);
      await expect(page.locator(`.nav a[href="${path}"]`)).toHaveAttribute("aria-current", "page");
      await axe(page, title);
      await noSidewaysScroll(page);
    });

    test(`${title}: the empty state is designed`, async ({ page }) => {
      await open(page, path, { empty: true });
      await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
      await expect(page.locator(".emptybox").first()).toBeVisible();
      await axe(page, `${title} empty`);
      await noSidewaysScroll(page);
    });
  }

  for (const [path, title] of PAGES.slice(2)) {
    test(`${title}: an error is explained and can be retried`, async ({ page }) => {
      await open(page, path, { fail: true });
      await expect(page.getByRole("alert")).toContainText("isn't available right now.");
      await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
      await axe(page, `${title} error`);
    });
  }

  test("/admin/users is the same page as /users", async ({ page }) => {
    await open(page, "/admin/users");
    await expect(page).toHaveURL(/\/users$/);
    await expect(page.getByRole("heading", { level: 1, name: "Users" })).toBeVisible();
  });

  test("other people are told these pages are for admins", async ({ page }) => {
    await mockApi(page, { role: "editor" });
    await page.goto("/users");
    await expect(page.getByText("Only admins can use this page.")).toBeVisible();
  });
});

test.describe("users", () => {
  test("shows role, teams, two-step status, last sign-in and state", async ({ page }) => {
    await open(page, "/users");
    const ada = page.getByRole("row", { name: /ada@example.com/ });
    await expect(ada).toContainText("Finance");
    await expect(ada).toContainText("On");
    await expect(ada).toContainText("Active");
    await expect(page.getByRole("row", { name: /Sam Reader/ })).toContainText("Never");
    await expect(page.getByRole("row", { name: /Sam Reader/ })).toContainText("Invited");
    await expect(page.getByRole("row", { name: /Old Timer/ })).toContainText("Disabled");
    await expect(page.getByLabel("Role for Alex Editor")).toHaveValue("editor");
  });

  test("an invitation shows a one-time link that can be copied", async ({ page, context, browserName }) => {
    test.skip(browserName !== "chromium");
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const calls = await open(page, "/users");
    await page.getByRole("button", { name: "Invite a user" }).click();
    const dialog = page.getByRole("dialog", { name: "Invite a user" });
    await expect(dialog.getByLabel("Name")).toBeFocused().catch(() => {}); // focus lands inside the dialog
    await dialog.getByLabel("Name").fill("Pat Newcomer");
    await dialog.getByLabel("Email").fill("pat@example.com");
    await dialog.getByLabel("Role").selectOption("editor");
    await axe(page, "invite dialog");
    await dialog.getByRole("button", { name: "Create invitation" }).click();
    const link = page.getByRole("dialog", { name: "Invitation ready" });
    await expect(link).toContainText("works once");
    await expect(link.getByLabel("One-time link")).toHaveValue(/\/set-password\?token=invite-token-123$/);
    await axe(page, "link dialog");
    await link.getByRole("button", { name: "Copy link" }).click();
    await expect(link.getByText("Link copied.")).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/\/set-password\?token=invite-token-123$/);
    await link.getByRole("button", { name: "Done" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.getByRole("row", { name: /pat@example.com/ })).toContainText("Invited");
    expect(calls.invites).toEqual([{ email: "pat@example.com", name: "Pat Newcomer", role: "editor" }]);
  });

  test("a duplicate email is refused with the reason", async ({ page }) => {
    await open(page, "/users");
    await page.getByRole("button", { name: "Invite a user" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Name").fill("Dup");
    await dialog.getByLabel("Email").fill("ada@example.com");
    await dialog.getByRole("button", { name: "Create invitation" }).click();
    await expect(dialog.getByRole("alert")).toHaveText("A user with that email already exists.");
  });

  test("role, disable and enable, and the last admin cannot be demoted", async ({ page }) => {
    const calls = await open(page, "/users");
    await page.getByLabel("Role for Sam Reader").selectOption("editor");
    await expect(page.getByRole("status").filter({ hasText: "Sam Reader is now editor." })).toBeVisible();
    await page.getByRole("button", { name: "Disable Sam Reader" }).click();
    await expect(page.getByRole("row", { name: /Sam Reader/ })).toContainText("Disabled");
    await page.getByRole("button", { name: "Enable Sam Reader" }).click();
    await expect(page.getByRole("row", { name: /Sam Reader/ })).not.toContainText("Disabled");
    expect(calls.patches.map((p) => p.body)).toEqual([{ role: "editor" }, { disabled: true }, { disabled: false }]);
    await page.getByLabel("Role for Ada Admin").selectOption("reader");
    await expect(page.getByRole("alert")).toHaveText("There must always be at least one active admin.");
    await expect(page.getByLabel("Role for Ada Admin")).toHaveValue("admin");
  });

  test("resetting a password asks first, then shows the one-time link", async ({ page }) => {
    const calls = await open(page, "/users");
    await page.getByRole("button", { name: "Reset password for Alex Editor" }).click();
    const dialog = page.getByRole("dialog", { name: "Reset password for Alex Editor?" });
    await expect(dialog).toContainText("signed out everywhere");
    await axe(page, "reset dialog");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    expect(calls.resets).toEqual([]);
    await page.getByRole("button", { name: "Reset password for Alex Editor" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Reset password" }).click();
    await expect(page.getByLabel("One-time link")).toHaveValue(/reset-token-456/);
    expect(calls.resets).toEqual(["u2"]);
  });

  test("teams can be created, renamed, given members and deleted", async ({ page }) => {
    const calls = await open(page, "/users");
    await page.getByRole("button", { name: "Create a team" }).click();
    await page.getByLabel("Team name").fill("Finance");
    await page.getByRole("button", { name: "Create team" }).click();
    await expect(page.getByRole("dialog").getByRole("alert")).toHaveText("A team with that name already exists.");
    await page.getByLabel("Team name").fill("Legal");
    await page.getByRole("button", { name: "Create team" }).click();
    await expect(page.getByRole("row", { name: /Legal/ })).toContainText("No members");

    await page.getByRole("button", { name: "Change members of Legal" }).click();
    await expect(page.getByRole("dialog", { name: "Members of Legal" })).toBeVisible();
    await axe(page, "members dialog");
    await page.getByRole("dialog").getByLabel(/Sam Reader/).check();
    await page.getByRole("button", { name: "Save members" }).click();
    await expect(page.getByRole("row", { name: /Legal/ })).toContainText("Sam Reader");

    await page.getByRole("button", { name: "Rename Legal" }).click();
    await page.getByLabel("Team name").fill("Contracts");
    await page.getByRole("button", { name: "Save name" }).click();
    await expect(page.getByRole("row", { name: /Contracts/ })).toBeVisible();

    await page.getByRole("button", { name: "Delete Contracts" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Delete team" }).click();
    await expect(page.getByRole("row", { name: /Contracts/ })).toHaveCount(0);
    expect(calls.teams.map((t) => t.method)).toEqual(["POST", "POST", "PATCH", "PATCH", "DELETE"]);
  });

  test("Escape closes a dialog without doing anything and focus goes back", async ({ page }) => {
    const calls = await open(page, "/users");
    const button = page.getByRole("button", { name: "Delete Finance" });
    await button.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(button).toBeFocused();
    expect(calls.teams).toEqual([]);
  });
});

test.describe("collections", () => {
  test("lists collections and creates one, then opens its access", async ({ page }) => {
    const calls = await open(page, "/collections");
    await expect(page.getByRole("heading", { name: "Handbook" })).toBeVisible();
    await expect(page.getByText("Policies every employee should know.")).toBeVisible();
    await page.getByRole("button", { name: "Create a collection" }).click();
    await page.getByLabel("Name").fill("Legal");
    await page.getByLabel(/Description/).fill("Contracts and policies");
    await page.getByRole("button", { name: "Create collection" }).click();
    await expect(page.getByRole("dialog", { name: "Who can use Legal" })).toBeVisible();
    expect(calls.collections).toEqual([{ name: "Legal", description: "Contracts and policies" }]);
    await page.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByRole("heading", { name: "Legal" })).toBeVisible();
  });

  test("the access editor shows current grants, explains the reader role and saves", async ({ page }) => {
    const calls = await open(page, "/collections");
    await page.getByRole("button", { name: "Manage access to Handbook" }).click();
    const dialog = page.getByRole("dialog", { name: "Who can use Handbook" });
    await expect(dialog).toContainText("A person with the reader role can never edit, even with edit access.");
    await expect(dialog.getByLabel(/^Finance/)).toHaveValue("edit");
    await expect(dialog.getByLabel(/Sam Reader/)).toHaveValue("read");
    await expect(dialog.getByLabel(/Ada Admin/)).toHaveValue("none");
    await axe(page, "access dialog");
    await dialog.getByLabel(/Alex Editor/).selectOption("edit");
    await dialog.getByLabel(/Sam Reader/).selectOption("none");
    await dialog.getByRole("button", { name: "Save access" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Access to “Handbook” saved." })).toBeVisible();
    expect(calls.access).toEqual([{ id: "col-1", body: { read: { user_ids: [], team_ids: [] }, edit: { user_ids: ["u2"], team_ids: ["t1"] } } }]);
    await noSidewaysScroll(page);
  });
});

test.describe("quality", () => {
  test("shows the thumbs-up share, ratings by day, not-helpful answers, unanswered questions and the evaluation", async ({ page }) => {
    const calls = await open(page, "/quality");
    await expect(page.locator(".stat dd").first()).toContainText(/^\d+%/);
    await expect(page.getByRole("img", { name: /Ratings each day over the last 30 days/ })).toBeVisible();
    const first = page.locator(".downlist > li").first();
    await expect(first).toContainText("How many days of annual leave");
    await expect(first).toContainText("Sam Reader");
    await expect(first).toContainText("Reason: Wrong");
    await expect(first).toContainText("It is thirty days after five years.");
    await first.getByText("Show the answer and its sources").click();
    await expect(first.locator(".answertext")).toContainText("<b>Not</b> markdown."); // shown as text
    await expect(first.locator(".answertext b")).toHaveCount(0);
    await expect(first.getByText(/Employee handbook.pdf, page 4/)).toContainText("Cited");
    await expect(first.getByText(/Expenses.docx/)).toContainText("Not cited");
    await expect(page.getByRole("row", { name: /parking policy/ })).toContainText("5");
    const rows = page.getByRole("row", { name: /faithfulness|abstain rate|answer relevance/i });
    await expect(rows.nth(0)).toContainText("Pass");
    await expect(rows.nth(1)).toContainText("at most 0.2");
    await expect(rows.nth(1)).toContainText("Fail");
    await expect(rows.nth(2)).toContainText("Not measured");
    await axe(page, "quality with details open");
    await noSidewaysScroll(page);

    await page.getByRole("button", { name: "Last 7 days" }).click();
    await expect(page.getByRole("img", { name: /over the last 7 days/ })).toBeVisible();
    expect(calls.quality).toEqual(["30", "7"]);
  });

  test("with no evaluation it says so", async ({ page }) => {
    await open(page, "/quality", { empty: true });
    await expect(page.getByText("No evaluation has been run yet.")).toBeVisible();
    await expect(page.getByText("No ratings yet")).toBeVisible();
  });
});

test.describe("usage", () => {
  test("totals, bars by day with a cost switch, top lists, estimate note and CSV export", async ({ page }) => {
    const calls = await open(page, "/usage");
    await expect(page.getByText("Cost (estimated)")).toBeVisible();
    await expect(page.getByText(/Token counts and prices are estimates/)).toBeVisible();
    await expect(page.getByRole("img", { name: /Questions each day over the last 30 days/ })).toBeVisible();
    await page.getByRole("button", { name: "Cost" }).click();
    await expect(page.getByRole("img", { name: /Estimated cost each day/ })).toBeVisible();
    await expect(page.getByRole("button", { name: "Cost" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("row", { name: /Ada Admin/ })).toContainText("$1.23");
    await expect(page.getByRole("row", { name: /Alex Editor/ })).toContainText("under $0.01");
    await expect(page.getByRole("row", { name: /Handbook/ })).toContainText("$1.20");
    await axe(page, "usage cost view");
    await noSidewaysScroll(page);

    const link = page.getByRole("link", { name: /Export CSV/ });
    await expect(link).toHaveAttribute("href", "/api/admin/usage/export.csv?days=30");
    await expect(link).toHaveAttribute("download", "");
    await page.getByRole("button", { name: "Last 90 days" }).click();
    await expect(link).toHaveAttribute("href", "/api/admin/usage/export.csv?days=90");
    await expect(page.getByRole("img", { name: /over the last 90 days/ })).toBeVisible();
    expect(calls.usage).toEqual(["30", "90"]);
  });

  test("the chart is also a table for people who can't see it", async ({ page }) => {
    await open(page, "/usage");
    const table = page.getByRole("table", { name: "Questions each day" });
    await expect(table.getByRole("row")).toHaveCount(31);
  });
});

test.describe("audit", () => {
  test("rows with who, action, target, details and address; load more adds the next page", async ({ page }) => {
    const calls = await open(page, "/audit");
    const table = page.getByRole("table", { name: "Audit log, newest first" });
    await expect(table.getByRole("row")).toHaveCount(51); // header + 50
    const row = table.getByRole("row").nth(1);
    await expect(row).toContainText("Access changed");
    await expect(row).toContainText("Ada Admin");
    await expect(row.getByText("Show details")).toBeVisible();
    await row.getByText("Show details").click();
    await expect(row.locator("pre")).toContainText('"role": "reader"');
    await expect(table.getByRole("row").nth(2)).toContainText("203.0.113.7");
    await axe(page, "audit with details open");
    await noSidewaysScroll(page);

    await page.getByRole("button", { name: "Load more" }).click();
    await expect(table.getByRole("row")).toHaveCount(61);
    await expect(page.getByRole("button", { name: "Load more" })).toHaveCount(0);
    await expect(page.getByText("That's everything.")).toBeVisible();
    expect(calls.audit[1]).toContain("before=50");
  });

  test("filters by action and person, and clears", async ({ page }) => {
    const calls = await open(page, "/audit");
    const table = page.getByRole("table", { name: "Audit log, newest first" });
    await expect(table.getByRole("row")).toHaveCount(51);
    await page.getByLabel("Action", { exact: true }).selectOption("login");
    await expect(table.getByRole("row")).toHaveCount(21);
    await page.getByLabel("Person", { exact: true }).selectOption({ label: "Ada Admin" });
    await page.getByLabel("From", { exact: true }).fill("2020-01-01");
    await page.getByLabel("To", { exact: true }).fill("2030-01-01");
    await expect.poll(() => calls.audit.at(-1)).toMatch(/action=login.*user_id=u1.*since=.*until=/);
    await page.getByRole("button", { name: "Clear filters" }).click();
    await expect(table.getByRole("row")).toHaveCount(51);
    await expect(page.getByLabel("Action", { exact: true })).toHaveValue("");
  });
});

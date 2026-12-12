import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { Audit, dayBound } from "./Audit";
import { Collections } from "./Collections";
import { Bars, fmtDay, fmtUsd, humanize } from "./common";
import { limitText, Quality } from "./Quality";
import { Usage } from "./Usage";
import { Users } from "./Users";

vi.mock("../../auth", () => ({ useAuth: () => ({ me: { user: { id: "u0", role: mockRole.value } } }) }));
const mockRole = vi.hoisted(() => ({ value: "admin" }));

type Handler = (url: URL, init: RequestInit) => unknown | Promise<unknown>;
let calls: { method: string; path: string; body?: unknown }[] = [];
let handlers: Record<string, Handler> = {};

function respond(body: unknown, status = 200) {
  return status === 204 ? new Response(null, { status }) : new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  mockRole.value = "admin";
  calls = [];
  handlers = {};
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  vi.stubGlobal("fetch", vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, "http://localhost");
    const path = url.pathname.replace(/^\/api/, "");
    const method = init.method ?? "GET";
    calls.push({ method, path: path + url.search, body: init.body ? JSON.parse(String(init.body)) : undefined });
    const h = handlers[`${method} ${path}`];
    if (!h) return respond({ detail: "Not found." }, 404);
    const r = await h(url, init);
    return r instanceof Response ? r : respond(r);
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const show = (ui: React.ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>);
const failing = () => respond({ detail: "The database is not reachable." }, 500);

const USERS = [
  { id: "u1", email: "ada@example.com", name: "Ada Admin", role: "admin", totp_enabled: true, must_change_password: false, disabled: false, last_login_at: new Date().toISOString(), team_ids: ["t1"] },
  { id: "u2", email: "sam@example.com", name: "Sam Reader", role: "reader", totp_enabled: false, must_change_password: true, disabled: false, last_login_at: null, team_ids: [] },
];
const TEAMS = [{ id: "t1", name: "Finance", member_ids: ["u1"] }];

describe("helpers", () => {
  test("plain wording", () => {
    expect(humanize("user_invited")).toBe("User invited");
    expect(fmtUsd(0)).toBe("$0.00");
    expect(fmtUsd(0.004)).toBe("under $0.01");
    expect(fmtUsd(12.345)).toBe("$12.35");
    expect(fmtDay("2026-12-01")).toMatch(/1/);
    expect(limitText({ min: 0.8 })).toBe("at least 0.8");
    expect(limitText({ max: 0.1 })).toBe("at most 0.1");
  });
  test("a chosen day becomes the start or end of that day", () => {
    const a = new Date(dayBound("2026-12-05", false));
    const b = new Date(dayBound("2026-12-05", true));
    expect([a.getDate(), a.getHours(), b.getDate(), b.getHours()]).toEqual([5, 0, 5, 23]);
  });
  test("a chart has a summary and a table with every number", () => {
    render(<Bars rows={[{ date: "2026-12-01", values: [2, 1] }, { date: "2026-12-02", values: [0, 0] }]} series={[{ label: "Up", tone: "a" }, { label: "Down", tone: "b" }]} caption="Ratings" summary="Two days of ratings." />);
    expect(screen.getByRole("img", { name: "Two days of ratings." })).toBeTruthy();
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1].textContent).toContain("2");
  });
});

describe("only admins", () => {
  test.each([[<Users key="u" />], [<Collections key="c" />], [<Quality key="q" />], [<Usage key="s" />], [<Audit key="a" />]])("%#: others are told, and nothing is fetched", (ui) => {
    mockRole.value = "reader";
    show(ui);
    expect(screen.getByText("Only admins can use this page.")).toBeTruthy();
    expect(calls).toEqual([]);
  });
});

describe("Users", () => {
  test("loading, then people and teams", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    show(<Users />);
    expect(screen.getByRole("status").textContent).toBe("Loading…");
    expect(await screen.findByText("ada@example.com")).toBeTruthy();
    const row = screen.getByText("Sam Reader").closest("tr")!;
    expect(row.textContent).toContain("Invited");
    expect(row.textContent).toContain("Never");
    expect(screen.getByText("ada@example.com").closest("tr")!.textContent).toContain("Finance");
    expect((screen.getByLabelText("Role for Sam Reader") as HTMLSelectElement).value).toBe("reader");
  });

  test("empty", async () => {
    handlers["GET /admin/users"] = () => [];
    handlers["GET /admin/teams"] = () => [];
    show(<Users />);
    expect(await screen.findByText("No users yet")).toBeTruthy();
    expect(screen.getByText("No teams yet")).toBeTruthy();
  });

  test("error with a way to try again", async () => {
    handlers["GET /admin/users"] = failing;
    handlers["GET /admin/teams"] = () => TEAMS;
    show(<Users />);
    expect((await screen.findByRole("alert")).textContent).toContain("The database is not reachable.");
    handlers["GET /admin/users"] = () => USERS;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("ada@example.com")).toBeTruthy();
  });

  test("an invitation shows its one-time link", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    handlers["POST /admin/users"] = () => respond({ user: { ...USERS[1], id: "u3", name: "New Person" }, setup_link: "/set-password?token=abc" }, 201);
    show(<Users />);
    await userEvent.click(await screen.findByRole("button", { name: "Invite a user" }));
    await userEvent.type(screen.getByLabelText("Name"), "New Person");
    await userEvent.type(screen.getByLabelText("Email"), "new@example.com");
    await userEvent.selectOptions(screen.getByLabelText("Role"), "editor");
    await userEvent.click(screen.getByRole("button", { name: "Create invitation" }));
    const link = (await screen.findByLabelText("One-time link")) as HTMLInputElement;
    expect(link.value).toBe("http://localhost:3000/set-password?token=abc");
    expect(screen.getByText(/it is not saved anywhere/)).toBeTruthy();
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ email: "new@example.com", name: "New Person", role: "editor" });
    expect(screen.getByRole("button", { name: /Copy link/ })).toBeTruthy();
  });

  test("an invitation the server refuses says why", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    handlers["POST /admin/users"] = () => respond({ detail: "A user with that email already exists." }, 409);
    show(<Users />);
    await userEvent.click(await screen.findByRole("button", { name: "Invite a user" }));
    await userEvent.type(screen.getByLabelText("Name"), "Dup");
    await userEvent.type(screen.getByLabelText("Email"), "ada@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Create invitation" }));
    expect((await screen.findByRole("alert")).textContent).toBe("A user with that email already exists.");
  });

  test("changing a role, disabling, and resetting a password", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    handlers["PATCH /admin/users/u2"] = () => USERS[1];
    handlers["POST /admin/users/u2/reset-password"] = () => ({ setup_link: "/set-password?token=zzz" });
    show(<Users />);
    await userEvent.selectOptions(await screen.findByLabelText("Role for Sam Reader"), "editor");
    await screen.findByText("Sam Reader is now editor.");
    await userEvent.click(screen.getByRole("button", { name: "Disable Sam Reader" }));
    await screen.findByText(/Sam Reader is disabled/);
    expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([{ role: "editor" }, { disabled: true }]);

    await userEvent.click(screen.getByRole("button", { name: "Reset password for Sam Reader" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("signed out everywhere");
    expect(calls.some((c) => c.path.endsWith("reset-password"))).toBe(false);
    await userEvent.click(within(dialog).getByRole("button", { name: "Reset password" }));
    expect(((await screen.findByLabelText("One-time link")) as HTMLInputElement).value).toContain("token=zzz");
  });

  test("a refused change (the last admin) is explained", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    handlers["PATCH /admin/users/u1"] = () => respond({ detail: "There must always be at least one active admin." }, 409);
    show(<Users />);
    await userEvent.selectOptions(await screen.findByLabelText("Role for Ada Admin"), "reader");
    expect((await screen.findByRole("alert")).textContent).toBe("There must always be at least one active admin.");
  });

  test("teams: create, rename, change members, delete", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    handlers["POST /admin/teams"] = () => respond({ id: "t2", name: "Legal", member_ids: [] }, 201);
    handlers["PATCH /admin/teams/t1"] = () => TEAMS[0];
    handlers["DELETE /admin/teams/t1"] = () => respond(null, 204);
    show(<Users />);
    await userEvent.click(await screen.findByRole("button", { name: "Create a team" }));
    await userEvent.type(screen.getByLabelText("Team name"), "Legal");
    await userEvent.click(screen.getByRole("button", { name: "Create team" }));
    await screen.findByText("Team “Legal” created.");

    await userEvent.click(screen.getByRole("button", { name: "Rename Finance" }));
    const name = screen.getByLabelText("Team name") as HTMLInputElement;
    expect(name.value).toBe("Finance");
    await userEvent.clear(name);
    await userEvent.type(name, "Money");
    await userEvent.click(screen.getByRole("button", { name: "Save name" }));
    await screen.findByText("Team renamed to “Money”.");

    await userEvent.click(screen.getByRole("button", { name: "Change members of Finance" }));
    const members = within(screen.getByRole("dialog"));
    expect((members.getByLabelText(/Ada Admin/) as HTMLInputElement).checked).toBe(true);
    await userEvent.click(members.getByLabelText(/Ada Admin/));
    await userEvent.click(members.getByLabelText(/Sam Reader/));
    await userEvent.click(screen.getByRole("button", { name: "Save members" }));
    await screen.findByText("Members of “Finance” saved.");

    await userEvent.click(screen.getByRole("button", { name: "Delete Finance" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Delete team" }));
    await screen.findByText("Team “Finance” deleted.");
    expect(calls.filter((c) => c.method !== "GET").map((c) => c.body)).toEqual([{ name: "Legal" }, { name: "Money" }, { member_ids: ["u2"] }, undefined]);
  });
});

describe("Collections", () => {
  const COLS = [{ id: "c1", name: "Handbook", description: "HR policies", can_edit: true }, { id: "c2", name: "Finance", description: null, can_edit: true }];

  test("loading, list, and the empty and error states", async () => {
    handlers["GET /collections"] = () => COLS;
    show(<Collections />);
    expect(screen.getByRole("status").textContent).toBe("Loading…");
    expect(await screen.findByText("HR policies")).toBeTruthy();
    expect(screen.getByText("No description.")).toBeTruthy();
    cleanup();
    handlers["GET /collections"] = () => [];
    show(<Collections />);
    expect(await screen.findByText("No collections yet")).toBeTruthy();
    cleanup();
    handlers["GET /collections"] = failing;
    show(<Collections />);
    expect((await screen.findByRole("alert")).textContent).toContain("The database is not reachable.");
  });

  test("create a collection, then choose who can use it", async () => {
    handlers["GET /collections"] = () => COLS;
    handlers["POST /collections"] = () => respond({ id: "c3", name: "Legal", description: "Contracts", can_edit: true }, 201);
    handlers["GET /collections/c3/access"] = () => ({ read: { user_ids: [], team_ids: [] }, edit: { user_ids: [], team_ids: [] } });
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    show(<Collections />);
    await userEvent.click(await screen.findByRole("button", { name: "Create a collection" }));
    await userEvent.type(screen.getByLabelText("Name"), "Legal");
    await userEvent.type(screen.getByLabelText(/Description/), "Contracts");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    expect(await screen.findByRole("dialog", { name: "Who can use Legal" })).toBeTruthy();
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ name: "Legal", description: "Contracts" });
  });

  test("the access editor reads and writes read and edit grants, and explains the reader role", async () => {
    handlers["GET /collections"] = () => COLS;
    handlers["GET /collections/c1/access"] = () => ({ read: { user_ids: ["u2"], team_ids: [] }, edit: { user_ids: [], team_ids: ["t1"] } });
    handlers["PUT /collections/c1/access"] = (_u, init) => JSON.parse(String(init.body));
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => TEAMS;
    show(<Collections />);
    await userEvent.click(await screen.findByRole("button", { name: "Manage access to Handbook" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("A person with the reader role can never edit, even with edit access.");
    expect((await within(dialog).findByLabelText(/Finance/) as HTMLSelectElement).value).toBe("edit");
    expect((within(dialog).getByLabelText(/Sam Reader/) as HTMLSelectElement).value).toBe("read");
    expect((within(dialog).getByLabelText(/Ada Admin/) as HTMLSelectElement).value).toBe("none");
    await userEvent.selectOptions(within(dialog).getByLabelText(/Ada Admin/), "edit");
    await userEvent.selectOptions(within(dialog).getByLabelText(/Finance/), "read");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save access" }));
    await screen.findByText("Access to “Handbook” saved.");
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ read: { user_ids: ["u2"], team_ids: ["t1"] }, edit: { user_ids: ["u1"], team_ids: [] } });
  });

  test("a refused save keeps the editor open with the reason", async () => {
    handlers["GET /collections"] = () => COLS;
    handlers["GET /collections/c1/access"] = () => ({ read: { user_ids: [], team_ids: [] }, edit: { user_ids: [], team_ids: [] } });
    handlers["PUT /collections/c1/access"] = () => respond({ detail: "One or more users don't exist." }, 422);
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/teams"] = () => [];
    show(<Collections />);
    await userEvent.click(await screen.findByRole("button", { name: "Manage access to Handbook" }));
    await screen.findByText("No teams yet. Create one on the Users page.");
    await userEvent.click(screen.getByRole("button", { name: "Save access" }));
    expect((await screen.findByRole("alert")).textContent).toBe("One or more users don't exist.");
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
});

const day = (i: number) => `2026-12-${String(i + 1).padStart(2, "0")}`;
const QUALITY = {
  feedback: { up: 3, down: 1, up_share: 0.75, by_day: [0, 1, 2].map((i) => ({ date: day(i), up: i, down: i === 1 ? 1 : 0 })) },
  thumbs_down: [{ message_id: "m1", when: new Date().toISOString(), question: "How much leave do I get?", answer: "<b>Twenty</b> days [1].", reason: "wrong", comment: "It is thirty.", user: "Sam Reader", sources: [{ n: 1, document: "Handbook.pdf", page: 4, cited: true }, { n: 2, document: "Old policy.pdf", page: null, cited: false }] }],
  abstained: [{ question: "What is the parking policy?", count: 4, last_asked: new Date().toISOString() }],
  eval: { run_id: "r1", created_at: new Date().toISOString(), name: "Nightly", passed: false, metrics: {}, thresholds: [
    { metric: "faithfulness", value: 0.91, limit: { min: 0.85 }, status: "pass" },
    { metric: "abstain_rate", value: 0.3, limit: { max: 0.2 }, status: "fail" },
    { metric: "answer_relevance", value: null, limit: { min: 0.8 }, status: "not measured" },
  ] },
};

describe("Quality", () => {
  test("loading, then every section", async () => {
    handlers["GET /admin/quality"] = () => QUALITY;
    show(<Quality />);
    expect(screen.getByRole("status").textContent).toBe("Loading…");
    expect(await screen.findByText("75%")).toBeTruthy();
    expect(screen.getByText("3 of 4 rated answers")).toBeTruthy();
    expect(calls[0].path).toBe("/admin/quality?days=30");
    // answer text is shown as text, never as HTML
    expect(screen.getByText("<b>Twenty</b> days [1].")).toBeTruthy();
    expect(document.querySelector(".answertext b")).toBeNull();
    expect(screen.getByText("Wrong")).toBeTruthy();
    expect(screen.getByText("“It is thirty.”")).toBeTruthy();
    expect(screen.getByText(/Handbook.pdf, page 4/).textContent).toContain("Cited");
    expect(screen.getByText(/Old policy.pdf/).textContent).toContain("Not cited");
    expect(screen.getByText("What is the parking policy?")).toBeTruthy();
    const rows = screen.getAllByRole("row").filter((r) => /faithfulness|abstain rate|answer relevance/i.test(r.textContent ?? ""));
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("Pass"),
      expect.stringContaining("Fail"),
      expect.stringContaining("Not measured"),
    ]);
    expect(rows[1].textContent).toContain("at most 0.2");
  });

  test("the range selector asks again", async () => {
    handlers["GET /admin/quality"] = () => QUALITY;
    show(<Quality />);
    await screen.findByText("75%");
    await userEvent.click(screen.getByRole("button", { name: "Last 90 days" }));
    await waitFor(() => expect(calls.at(-1)?.path).toBe("/admin/quality?days=90"));
    expect(screen.getByRole("button", { name: "Last 90 days" }).getAttribute("aria-pressed")).toBe("true");
  });

  test("empty", async () => {
    handlers["GET /admin/quality"] = () => ({ feedback: { up: 0, down: 0, up_share: null, by_day: [] }, thumbs_down: [], abstained: [], eval: null });
    show(<Quality />);
    expect(await screen.findByText("No ratings yet")).toBeTruthy();
    expect(screen.getByText("No evaluation has been run yet.")).toBeTruthy();
    expect(screen.getByText(/No answers were marked not helpful/)).toBeTruthy();
  });

  test("error", async () => {
    handlers["GET /admin/quality"] = failing;
    show(<Quality />);
    expect((await screen.findByRole("alert")).textContent).toContain("The database is not reachable.");
  });
});

const USAGE = {
  days: 30, since: "2026-11-12",
  totals: { questions: 15, input_tokens: 120000, output_tokens: 8000, cost_usd: 0.0042 },
  by_day: [0, 1, 2].map((i) => ({ date: day(i), questions: i * 5, input_tokens: 1, output_tokens: 1, cost_usd: i * 0.001 })),
  top_users: [{ user_id: "u1", name: "Ada Admin", email: "ada@example.com", questions: 10, cost_usd: 0.03 }],
  top_collections: [{ collection_id: "c1", name: "Handbook", questions: 12, cost_usd: 2.5 }],
};

describe("Usage", () => {
  test("totals, bars you can switch to cost, top lists, export and the estimate note", async () => {
    handlers["GET /admin/usage"] = () => USAGE;
    show(<Usage />);
    expect(screen.getByRole("status").textContent).toBe("Loading…");
    expect(await screen.findByText(new Intl.NumberFormat().format(120000))).toBeTruthy();
    expect(screen.getByText("under $0.01")).toBeTruthy();
    expect(screen.getByText(/Token counts and prices are estimates/)).toBeTruthy();
    expect(screen.getByRole("img", { name: /Questions each day over the last 30 days: 15 in total/ })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Cost" }));
    expect(screen.getByRole("img", { name: /Estimated cost each day/ })).toBeTruthy();
    expect(screen.getByText("$2.50")).toBeTruthy();
    expect(screen.getByText("Ada Admin")).toBeTruthy();
    const link = screen.getByRole("link", { name: /Export CSV/ });
    expect(link.getAttribute("href")).toBe("/api/admin/usage/export.csv?days=30");
    expect(link.hasAttribute("download")).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Last 7 days" }));
    await waitFor(() => expect(screen.getByRole("link", { name: /Export CSV/ }).getAttribute("href")).toBe("/api/admin/usage/export.csv?days=7"));
  });

  test("empty and error", async () => {
    handlers["GET /admin/usage"] = () => ({ ...USAGE, totals: { questions: 0, input_tokens: 0, output_tokens: 0, cost_usd: 0 }, by_day: [], top_users: [], top_collections: [] });
    show(<Usage />);
    expect(await screen.findByText("No questions yet")).toBeTruthy();
    expect(screen.getByText("No one has asked a question in this period.")).toBeTruthy();
    cleanup();
    handlers["GET /admin/usage"] = failing;
    show(<Usage />);
    expect((await screen.findByRole("alert")).textContent).toContain("The database is not reachable.");
  });
});

const ITEM = (id: string, extra = {}) => ({ id, when: new Date().toISOString(), user: { id: "u1", name: "Ada Admin", email: "ada@example.com" }, action: "user_invited", target_type: "user", target_id: "abc", details: { role: "reader" }, ip: "10.0.0.5", ...extra });

describe("Audit", () => {
  test("loading, rows, details, and load more", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/audit"] = (url) => url.searchParams.get("before")
      ? { items: [ITEM("3", { action: "login", user: null, details: null })], actions: ["login", "user_invited"], next_before: null }
      : { items: [ITEM("1"), ITEM("2")], actions: ["login", "user_invited"], next_before: "cursor-1" };
    show(<Audit />);
    expect(screen.getByRole("status").textContent).toBe("Loading…");
    await screen.findAllByText("User invited", { selector: "td" });
    expect(screen.getAllByRole("row")).toHaveLength(3);
    expect(screen.getAllByText("Show details")).toHaveLength(2);
    expect(screen.getAllByText(/"role": "reader"/)).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("System");
    expect(calls.at(-1)?.path).toContain("before=cursor-1");
    expect(screen.getAllByRole("row")).toHaveLength(4);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(screen.getByText("That's everything.")).toBeTruthy();
  });

  test("filters go to the server and can be cleared", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/audit"] = () => ({ items: [ITEM("1")], actions: ["login", "user_invited"], next_before: null });
    show(<Audit />);
    await screen.findByRole("table");
    await userEvent.selectOptions(screen.getByLabelText("Action"), "login");
    await userEvent.selectOptions(screen.getByLabelText("Person"), "u2");
    await userEvent.type(screen.getByLabelText("From"), "2026-12-01");
    await waitFor(() => {
      const p = new URL(calls.at(-1)!.path, "http://x").searchParams;
      expect([p.get("action"), p.get("user_id"), p.has("since"), p.get("limit")]).toEqual(["login", "u2", true, "50"]);
    });
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(calls.at(-1)?.path).toBe("/admin/audit?limit=50"));
  });

  test("empty with and without filters, and error", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/audit"] = () => ({ items: [], actions: ["login"], next_before: null });
    show(<Audit />);
    expect(await screen.findByText("Nothing has been recorded yet")).toBeTruthy();
    await userEvent.selectOptions(screen.getByLabelText("Action"), "login");
    expect(await screen.findByText("Nothing matches these filters")).toBeTruthy();
    cleanup();
    handlers["GET /admin/audit"] = failing;
    show(<Audit />);
    expect((await screen.findByRole("alert")).textContent).toContain("The database is not reachable.");
  });

  test("a failed Load more keeps what is already shown", async () => {
    handlers["GET /admin/users"] = () => USERS;
    handlers["GET /admin/audit"] = (url) => url.searchParams.get("before") ? failing() : { items: [ITEM("1")], actions: [], next_before: "c" };
    show(<Audit />);
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The database is not reachable.");
    expect(screen.getAllByRole("row")).toHaveLength(2);
  });
});

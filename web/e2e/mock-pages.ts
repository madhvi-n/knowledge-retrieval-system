import type { Page, Route } from "@playwright/test";

import { flags } from "./mock";

/** Pretend documents, settings and account endpoints. Register after mockApi: later routes win. */

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
const body = (route: Route) => (route.request().postData() ? JSON.parse(route.request().postData()!) : undefined);
const NOW = () => new Date().toISOString();

// ------------------------------------------------------------------ documents

export interface FakeDoc {
  id: string;
  name: string;
  status: "queued" | "processing" | "ready" | "failed";
  error: string | null;
  pages: number | null;
  chunks: number | null;
  mime_type: string;
  size_bytes: number;
  updated_by: string;
  updated_at: string;
  polls: number; // how many times the list was read since it started processing
}

export const PDF = "application/pdf";
export const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

export interface DocCalls {
  uploads: string[][];
  replaced: string[];
  reindexed: string[];
  removed: string[];
  restored: string[];
}

export function seedDocs(): FakeDoc[] {
  return [
    { id: "d1", name: "Employee handbook.pdf", status: "ready", error: null, pages: 12, chunks: 48, mime_type: PDF, size_bytes: 482000, updated_by: "Alex Editor", updated_at: NOW(), polls: 0 },
    { id: "d2", name: "Expenses.docx", status: "ready", error: "1 page had no readable text and was left out.", pages: null, chunks: 9, mime_type: DOCX, size_bytes: 52000, updated_by: "Alex Editor", updated_at: new Date(Date.now() - 3 * 86400000).toISOString(), polls: 0 },
    { id: "d3", name: "Scan.pdf", status: "failed", error: "This PDF looks like a scan, and text recognition isn't set up. Ask an admin to turn it on.", pages: null, chunks: null, mime_type: PDF, size_bytes: 9000000, updated_by: "Sam Reader", updated_at: new Date(Date.now() - 86400000).toISOString(), polls: 0 },
  ];
}

export async function mockDocuments(page: Page, docs: FakeDoc[] = seedDocs()): Promise<DocCalls & { docs: FakeDoc[] }> {
  const calls: DocCalls & { docs: FakeDoc[] } = { uploads: [], replaced: [], reindexed: [], removed: [], restored: [], docs };
  const live = () => docs.filter((d) => !calls.removed.includes(d.id));
  const advance = (d: FakeDoc) => {
    if (d.status === "queued" || d.status === "processing") {
      d.polls += 1;
      if (d.polls === 1) d.status = "processing";
      if (d.polls >= 3) Object.assign(d, { status: "ready", pages: 3, chunks: 7, error: null });
    }
  };
  const stage = (d: FakeDoc) => (d.polls <= 1 ? { stage: "reading", progress: 10 } : { stage: "embedding", progress: 60 });

  await page.route(/\/api\/collections\/[^/]+\/documents$/, async (route) => {
    const method = route.request().method();
    if (method === "GET") {
      live().forEach(advance);
      return json(route, live());
    }
    const names = [...(route.request().postDataBuffer()?.toString("latin1") ?? "").matchAll(/filename="([^"]+)"/g)].map((m) => m[1]);
    calls.uploads.push(names);
    const results = names.map((name) => {
      if (name.endsWith(".exe")) return { name, status: "rejected", document_id: null, reason: "This type of file isn't supported. Supported files: PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx), HTML, Markdown and plain text." };
      if (docs.some((d) => d.name === name)) return { name, status: "skipped", document_id: "d1", reason: `This file is already in the collection as “${name}”.` };
      docs.push({ id: `n${docs.length}`, name, status: "queued", error: null, pages: null, chunks: null, mime_type: PDF, size_bytes: 1000, updated_by: "Alex Editor", updated_at: NOW(), polls: 0 });
      return { name, status: "queued", document_id: `n${docs.length}`, reason: null };
    });
    return json(route, results);
  });
  await page.route(/\/api\/jobs\?/, (route) => json(route, live().filter((d) => d.status === "processing" || d.status === "queued").map((d) => ({ id: `j-${d.id}`, document_id: d.id, document_name: d.name, state: d.status === "queued" ? "queued" : "processing", attempts: 1, error: null, ...(d.status === "queued" ? { stage: null, progress: 0 } : stage(d)) }))));
  await page.route(/\/api\/documents\/[^/]+\/reindex$/, (route) => {
    const id = route.request().url().split("/").slice(-2)[0];
    calls.reindexed.push(id);
    const d = docs.find((x) => x.id === id);
    if (d) Object.assign(d, { status: "queued", error: null, polls: 0 });
    return json(route, { name: d?.name, status: "queued", document_id: id, reason: null });
  });
  await page.route(/\/api\/documents\/[^/]+\/versions\/[^/]+\/restore$/, (route) => {
    calls.restored.push(route.request().url().split("/").slice(-2)[0]);
    return json(route, { name: "Employee handbook.pdf", status: "queued", document_id: "d1", reason: null });
  });
  await page.route(/\/api\/documents\/[^/?]+$/, async (route) => {
    const id = route.request().url().split("/").pop()!;
    const method = route.request().method();
    if (method === "DELETE") {
      calls.removed.push(id);
      return route.fulfill({ status: 204 });
    }
    if (method === "PUT") {
      calls.replaced.push(id);
      return json(route, { name: docs.find((d) => d.id === id)?.name, status: "queued", document_id: id, reason: null });
    }
    const d = docs.find((x) => x.id === id);
    if (!d) return json(route, { detail: "Not found." }, 404);
    return json(route, detailOf(d));
  });
  return calls;
}

export function detailOf(d: FakeDoc) {
  const text = (n: number) => `Passage ${n} of the handbook explains the leave policy in plain words, and it has enough text to read.`;
  const passages = [
    { id: "p1", ordinal: 0, page: 1, heading_path: "Leave", token_count: 30, text: "Employees receive twenty five days of annual leave each calendar year. Unused days carry over.", muted: [] },
    { id: "p2", ordinal: 1, page: 1, heading_path: "Leave", token_count: 31, text: "Unused days carry over. Parental leave allows sixteen weeks of paid absence.", muted: [[0, 23]] },
    { id: "p3", ordinal: 2, page: 2, heading_path: "Expenses", token_count: 20, text: text(3), muted: [] },
    { id: "p4", ordinal: 3, page: 4, heading_path: "Expenses", token_count: 20, text: "Hotels are capped at two hundred dollars a night and receipts are required.", muted: [] },
  ];
  return {
    id: d.id, collection_id: "col-1", name: d.name, status: d.status, error: d.error, current_version_id: "v2", pages: 12, can_edit: true, passages,
    versions: [
      { id: "v2", size_bytes: 482000, mime_type: PDF, pages: 12, chunks: 48, uploaded_by_name: "Alex Editor", uploaded_at: NOW(), replaced_at: null },
      { id: "v1", size_bytes: 450000, mime_type: PDF, pages: 11, chunks: 44, uploaded_by_name: "Sam Reader", uploaded_at: new Date(Date.now() - 9 * 86400000).toISOString(), replaced_at: NOW() },
    ],
  };
}

// ------------------------------------------------------------------- settings

export interface SettingsCalls {
  puts: Record<string, unknown>[];
  reverts: { id: string; confirm: boolean }[];
  estimates: Record<string, unknown>[];
}

const FIELDS = [
  { name: "embedding_model", default: "gemini-embedding-001", needs_reindex: true },
  { name: "embedding_dim", default: 1536, min: 128, max: 3072, needs_reindex: true },
  { name: "chunk_size", default: 512, min: 128, max: 2048, needs_reindex: true },
  { name: "chunk_overlap", default: 64, min: 0, max: 256, needs_reindex: true },
  { name: "top_k_dense", default: 10, min: 1, max: 50, needs_reindex: false },
  { name: "top_k_sparse", default: 10, min: 1, max: 50, needs_reindex: false },
  { name: "top_k_fused", default: 10, min: 1, max: 100, needs_reindex: false },
  { name: "top_k_final", default: 5, min: 1, max: 20, needs_reindex: false },
  { name: "rrf_k", default: 60, min: 1, max: 200, needs_reindex: false },
  { name: "rerank", default: true, needs_reindex: false },
  { name: "relevance_threshold", default: 0, min: 0, max: 1, needs_reindex: false },
  { name: "answer_model", default: "gemini-3.5-flash-lite", needs_reindex: false },
  { name: "max_answer_tokens", default: 1024, min: 256, max: 8192, needs_reindex: false },
  { name: "memory_window", default: 6, min: 0, max: 20, needs_reindex: false },
  { name: "answer_cache_seconds", default: 3600, choices: [0, 900, 3600, 86400], needs_reindex: false },
];
const DEFAULT_PROMPT = "You are a knowledgeable assistant. Answer questions based strictly on the provided passages.";

export async function mockSettings(page: Page): Promise<SettingsCalls> {
  const calls: SettingsCalls = { puts: [], reverts: [], estimates: [] };
  let values: Record<string, unknown> = Object.fromEntries(FIELDS.map((f) => [f.name, f.default]));
  let prompt = DEFAULT_PROMPT;
  const history: { id: string; changed_at: string; changed_by: string; changes: unknown[] }[] = [
    { id: "h2", changed_at: NOW(), changed_by: "Ada Admin", changes: [{ field: "top_k_final", from: 5, to: 8 }] },
    { id: "h1", changed_at: new Date(Date.now() - 86400000).toISOString(), changed_by: "Ada Admin", changes: [{ field: "answer_cache_seconds", from: 3600, to: 900 }] },
  ];
  const estimateFor = (patch: Record<string, unknown>) => {
    const changed = Object.keys(patch).filter((k) => patch[k] !== values[k]);
    const needs = changed.some((k) => FIELDS.find((f) => f.name === k)?.needs_reindex);
    return { changed, needs_reindex: needs, documents: 3, passages_now: 120, passages_after: needs ? 240 : 120, tokens_to_embed: needs ? 120000 : 0, cost_usd: needs ? 0.018 : 0, minutes: needs ? 2 : 0, assumptions: { usd_per_million_tokens: 0.15, tokens_per_minute: 100000 } };
  };

  await page.route(/\/api\/settings(\/.*)?$/, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api", "");
    const method = route.request().method();
    const b = body(route);
    if (path === "/settings" && method === "GET") return json(route, { settings: values, system_prompt: prompt, default_system_prompt: DEFAULT_PROMPT, fields: FIELDS, answer_models: ["gemini-3.5-flash-lite", "gemini-3.8-flash"], embedding_models: ["gemini-embedding-001"] });
    if (path === "/settings/history") return json(route, history);
    if (path === "/settings/estimate") {
      calls.estimates.push(b);
      return json(route, estimateFor(b.settings));
    }
    if (path === "/settings" && method === "PUT") {
      const est = estimateFor(b.settings);
      if (b.settings.chunk_size === 64) return json(route, { detail: "chunk size: Input should be greater than or equal to 128" }, 422);
      if (est.needs_reindex && !b.confirm_reindex) return json(route, { detail: { code: "reindex_required", message: "This change means every document is processed again. Confirm to continue.", estimate: est } }, 409);
      calls.puts.push(b);
      values = { ...values, ...b.settings };
      if (b.system_prompt !== undefined && b.system_prompt !== null) prompt = b.system_prompt;
      history.unshift({ id: `h${history.length + 1}`, changed_at: NOW(), changed_by: "Ada Admin", changes: est.changed.map((c) => ({ field: c, from: null, to: b.settings[c] })) });
      return json(route, { saved: true, estimate: est, reindexed: est.needs_reindex ? 3 : 0 });
    }
    if (path.endsWith("/revert")) {
      const id = path.split("/")[3];
      calls.reverts.push({ id, confirm: !!b.confirm_reindex });
      if (id === "h1" && !b.confirm_reindex) return json(route, { detail: { code: "reindex_required", message: "This change means every document is processed again. Confirm to continue.", estimate: estimateFor({ chunk_size: 256 }) } }, 409);
      return json(route, { saved: true, estimate: estimateFor({}), reindexed: id === "h1" ? 3 : 0 });
    }
    return json(route, { detail: "Not found." }, 404);
  });
  return calls;
}

// -------------------------------------------------------------------- account

export interface AccountCalls {
  password: Record<string, unknown>[];
  totpConfirm: string[];
  totpOff: string[];
  endedSessions: string[];
  setPassword: Record<string, unknown>[];
}

export async function mockAccount(page: Page, opts: { totpEnabled?: boolean } = {}): Promise<AccountCalls> {
  const calls: AccountCalls = { password: [], totpConfirm: [], totpOff: [], endedSessions: [], setPassword: [] };
  const flag = flags.get(page)!;
  flag.totp = opts.totpEnabled ?? false;
  const sessions = [
    { id: "s1", created_at: NOW(), last_seen_at: NOW(), ip: "10.0.0.5", user_agent: "Chrome on Mac", current: true },
    { id: "s2", created_at: new Date(Date.now() - 2 * 86400000).toISOString(), last_seen_at: new Date(Date.now() - 3600000).toISOString(), ip: "10.0.0.9", user_agent: "Safari on iPhone", current: false },
  ];
  await page.route(/\/api\/auth\/(password|totp.*|sessions.*|set-password)$/, async (route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/auth", "");
    const method = route.request().method();
    const b = body(route);
    if (path === "/password") {
      if (b.current_password !== "correct horse battery") return json(route, { detail: "Your current password is incorrect." }, 400);
      calls.password.push(b);
      return json(route, { csrf_token: "csrf-2" });
    }
    if (path === "/totp/setup") return json(route, { secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/Retriv:sam@example.com?secret=JBSWY3DPEHPK3PXP&issuer=Retriv" });
    if (path === "/totp/confirm") {
      if (b.code !== "123456") return json(route, { detail: "That code didn't match. Check the code in your app and try again." }, 400);
      calls.totpConfirm.push(b.code);
      flag.totp = true;
      return route.fulfill({ status: 204 });
    }
    if (path === "/totp" && method === "DELETE") {
      if (b.password !== "correct horse battery") return json(route, { detail: "Your password is incorrect." }, 400);
      calls.totpOff.push("off");
      flag.totp = false;
      return route.fulfill({ status: 204 });
    }
    if (path === "/sessions" && method === "GET") return json(route, sessions);
    if (path.startsWith("/sessions/") && method === "DELETE") {
      calls.endedSessions.push(path.split("/")[2]);
      sessions.splice(1, 1);
      return route.fulfill({ status: 204 });
    }
    if (path === "/set-password") {
      if (b.token === "expired") return json(route, { detail: "This link is invalid or has expired. Ask an admin for a new one." }, 400);
      calls.setPassword.push(b);
      return route.fulfill({ status: 204 });
    }
    return json(route, { detail: "Not found." }, 404);
  });
  return calls;
}

// ---------------------------------------------------------------------- admin

export interface AdminCalls {
  patches: { id: string; body: Record<string, unknown> }[];
  invites: Record<string, unknown>[];
  resets: string[];
  teams: { method: string; id?: string; body?: Record<string, unknown> }[];
  collections: Record<string, unknown>[];
  access: { id: string; body: Record<string, unknown> }[];
  audit: string[]; // the query string of each audit request
  quality: string[];
  usage: string[];
}

export interface AdminOptions {
  empty?: boolean; // no data: empty states
  fail?: boolean; // the three report endpoints answer with an error
}

const day = (back: number) => new Date(Date.now() - back * 86400000).toISOString().slice(0, 10);
const ago = (hours: number) => new Date(Date.now() - hours * 3600000).toISOString();

/** Pretend admin endpoints: people, teams, collections and access, and the quality, usage and audit reports. */
export async function mockAdmin(page: Page, opts: AdminOptions = {}): Promise<AdminCalls> {
  const calls: AdminCalls = { patches: [], invites: [], resets: [], teams: [], collections: [], access: [], audit: [], quality: [], usage: [] };
  const users = opts.empty
    ? [{ id: "u1", email: "ada@example.com", name: "Ada Admin", role: "admin", totp_enabled: true, must_change_password: false, disabled: false, last_login_at: ago(1), team_ids: [] }]
    : [
        { id: "u1", email: "ada@example.com", name: "Ada Admin", role: "admin", totp_enabled: true, must_change_password: false, disabled: false, last_login_at: ago(1), team_ids: ["t1"] },
        { id: "u2", email: "alex.editor.with.a.rather.long.address@example.com", name: "Alex Editor", role: "editor", totp_enabled: false, must_change_password: false, disabled: false, last_login_at: ago(50), team_ids: ["t1"] },
        { id: "u3", email: "sam@example.com", name: "Sam Reader", role: "reader", totp_enabled: false, must_change_password: true, disabled: false, last_login_at: null, team_ids: [] },
        { id: "u4", email: "old@example.com", name: "Old Timer", role: "reader", totp_enabled: false, must_change_password: false, disabled: true, last_login_at: ago(900), team_ids: [] },
      ];
  let teams: { id: string; name: string; member_ids: string[] }[] = opts.empty ? [] : [{ id: "t1", name: "Finance", member_ids: ["u1", "u2"] }];
  const cols = opts.empty
    ? []
    : [{ id: "col-1", name: "Handbook", description: "Policies every employee should know.", can_edit: true }, { id: "col-2", name: "Finance", description: null, can_edit: true }];
  const access: Record<string, unknown> = { "col-1": { read: { user_ids: ["u3"], team_ids: [] }, edit: { user_ids: [], team_ids: ["t1"] } } };

  await page.route(/\/api\/admin\/users(\/.*)?$/, async (route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/admin/users", "");
    const method = route.request().method();
    const b = body(route);
    if (path === "" && method === "GET") return json(route, users);
    if (path === "" && method === "POST") {
      calls.invites.push(b);
      if (b.email === "ada@example.com") return json(route, { detail: "A user with that email already exists." }, 409);
      const user = { id: `u${users.length + 1}`, email: b.email, name: b.name, role: b.role, totp_enabled: false, must_change_password: true, disabled: false, last_login_at: null, team_ids: [] };
      users.push(user);
      return json(route, { user, setup_link: "/set-password?token=invite-token-123" }, 201);
    }
    const id = path.split("/")[1];
    if (path.endsWith("/reset-password")) {
      calls.resets.push(id);
      return json(route, { setup_link: "/set-password?token=reset-token-456" });
    }
    if (method === "PATCH") {
      calls.patches.push({ id, body: b });
      const u = users.find((x) => x.id === id)!;
      if (u.role === "admin" && b.role && b.role !== "admin") return json(route, { detail: "There must always be at least one active admin." }, 409);
      Object.assign(u, b);
      return json(route, u);
    }
    return json(route, { detail: "Not found." }, 404);
  });

  await page.route(/\/api\/admin\/teams(\/.*)?$/, async (route) => {
    const id = new URL(route.request().url()).pathname.split("/")[4];
    const method = route.request().method();
    const b = body(route);
    if (method === "GET") return json(route, teams);
    calls.teams.push({ method, id, body: b });
    if (method === "POST") {
      if (b.name === "Finance") return json(route, { detail: "A team with that name already exists." }, 409);
      const t = { id: `t${teams.length + 5}`, name: b.name, member_ids: b.member_ids ?? [] };
      teams.push(t);
      return json(route, t, 201);
    }
    if (method === "PATCH") {
      const t = teams.find((x) => x.id === id)!;
      Object.assign(t, b);
      return json(route, t);
    }
    teams = teams.filter((t) => t.id !== id);
    return route.fulfill({ status: 204 });
  });

  await page.route(/\/api\/collections(\/[^/]+\/access)?$/, async (route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/collections", "");
    const method = route.request().method();
    const b = body(route);
    if (path === "" && method === "GET") return json(route, cols);
    if (path === "" && method === "POST") {
      calls.collections.push(b);
      const c = { id: `col-${cols.length + 1}`, name: b.name, description: b.description, can_edit: true };
      cols.push(c);
      return json(route, c, 201);
    }
    const id = path.split("/")[1];
    if (method === "PUT") {
      calls.access.push({ id, body: b });
      access[id] = b;
      return json(route, b);
    }
    return json(route, access[id] ?? { read: { user_ids: [], team_ids: [] }, edit: { user_ids: [], team_ids: [] } });
  });

  await page.route(/\/api\/admin\/quality/, async (route) => {
    const days = Number(new URL(route.request().url()).searchParams.get("days"));
    calls.quality.push(String(days));
    if (opts.fail) return json(route, { detail: "The quality report isn't available right now." }, 500);
    if (opts.empty) return json(route, { feedback: { up: 0, down: 0, up_share: null, by_day: [] }, thumbs_down: [], abstained: [], eval: null });
    const by_day = Array.from({ length: Math.min(days, 14) }, (_, i) => ({ date: day(Math.min(days, 14) - 1 - i), up: (i * 3) % 5, down: i % 4 === 0 ? 1 : 0 }));
    const up = by_day.reduce((a, d) => a + d.up, 0);
    const down = by_day.reduce((a, d) => a + d.down, 0);
    return json(route, {
      feedback: { up, down, up_share: up / (up + down), by_day },
      thumbs_down: [
        { message_id: "m1", when: ago(3), question: "How many days of annual leave do I get after five years of service with the company?", answer: "Employees receive twenty five days of annual leave each calendar year [1]. <b>Not</b> markdown.", reason: "wrong", comment: "It is thirty days after five years.", user: "Sam Reader", sources: [{ n: 1, document: "Employee handbook.pdf", page: 4, cited: true }, { n: 2, document: "Expenses.docx", page: null, cited: false }] },
        { message_id: "m2", when: ago(30), question: "Can I expense a hotel?", answer: "Yes.", reason: null, comment: null, user: "Alex Editor", sources: [] },
      ],
      abstained: [{ question: "What is the parking policy?", count: 5, last_asked: ago(2) }, { question: "Who is the CEO?", count: 1, last_asked: ago(70) }],
      eval: {
        run_id: "r1", created_at: ago(20), name: "Nightly evaluation", passed: false, metrics: { faithfulness: 0.91, abstain_rate: 0.3, answer_relevance: null },
        thresholds: [
          { metric: "faithfulness", value: 0.91, limit: { min: 0.85 }, status: "pass" },
          { metric: "abstain_rate", value: 0.3, limit: { max: 0.2 }, status: "fail" },
          { metric: "answer_relevance", value: null, limit: { min: 0.8 }, status: "not measured" },
        ],
      },
    });
  });

  await page.route(/\/api\/admin\/usage\/export\.csv/, (route) => route.fulfill({ status: 200, contentType: "text/csv", body: "date,questions\n" }));
  await page.route(/\/api\/admin\/usage(\?.*)?$/, async (route) => {
    const days = Number(new URL(route.request().url()).searchParams.get("days"));
    calls.usage.push(String(days));
    if (opts.fail) return json(route, { detail: "The usage report isn't available right now." }, 500);
    if (opts.empty) return json(route, { days, since: day(days), totals: { questions: 0, input_tokens: 0, output_tokens: 0, cost_usd: 0 }, by_day: [], top_users: [], top_collections: [] });
    const by_day = Array.from({ length: days }, (_, i) => ({ date: day(days - 1 - i), questions: (i * 7) % 11, input_tokens: 1000 * ((i * 7) % 11), output_tokens: 100 * ((i * 7) % 11), cost_usd: ((i * 7) % 11) * 0.0004 }));
    const sum = (k: "questions" | "input_tokens" | "output_tokens" | "cost_usd") => by_day.reduce((a, d) => a + d[k], 0);
    return json(route, {
      days, since: day(days),
      totals: { questions: sum("questions"), input_tokens: sum("input_tokens"), output_tokens: sum("output_tokens"), cost_usd: sum("cost_usd") },
      by_day,
      top_users: [{ user_id: "u1", name: "Ada Admin", email: "ada@example.com", questions: 40, cost_usd: 1.234 }, { user_id: "u2", name: "Alex Editor", email: "alex.editor.with.a.rather.long.address@example.com", questions: 12, cost_usd: 0.004 }],
      top_collections: [{ collection_id: "col-1", name: "Handbook", questions: 44, cost_usd: 1.2 }, { collection_id: "col-2", name: "Finance", questions: 8, cost_usd: 0.038 }],
    });
  });

  const actions = ["access_changed", "login", "user_invited"];
  const entries = Array.from({ length: 60 }, (_, i) => ({
    id: `a${i}`, when: ago(i + 1), user: i % 7 === 6 ? null : { id: "u1", name: "Ada Admin", email: "ada@example.com" },
    action: actions[i % 3], target_type: i % 3 === 1 ? null : "user", target_id: i % 3 === 1 ? null : `3f2c9a10-8b7d-4c1e-9a55-00000000${String(i).padStart(4, "0")}`,
    details: i % 3 === 1 ? null : { role: "reader", note: "a rather long value that should wrap inside the details box and not widen the page", n: i }, ip: i % 3 === 1 ? "203.0.113.7" : null,
  }));
  await page.route(/\/api\/admin\/audit/, async (route) => {
    const q = new URL(route.request().url()).searchParams;
    calls.audit.push(q.toString());
    if (opts.fail) return json(route, { detail: "The audit log isn't available right now." }, 500);
    if (opts.empty) return json(route, { items: [], actions: [], next_before: null });
    let rows = entries.filter((e) => (!q.get("action") || e.action === q.get("action")) && (!q.get("user_id") || e.user?.id === q.get("user_id")));
    const start = q.get("before") ? Number(q.get("before")) : 0;
    rows = rows.slice(start);
    const items = rows.slice(0, 50);
    return json(route, { items, actions, next_before: rows.length > 50 ? String(start + 50) : null });
  });
  return calls;
}

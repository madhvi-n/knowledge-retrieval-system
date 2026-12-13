import type { Page, Route } from "@playwright/test";

/** A small pretend API, enough for the Ask page. Records what the browser sent. */
export interface Calls {
  asks: Record<string, unknown>[];
  feedback: { id: string; body: Record<string, unknown> }[];
  patches: Record<string, unknown>[];
  deleted: string[];
  expireSession: () => void;
}

export const SOURCES = [
  { n: 1, chunk_id: "chunk-1", document_id: "doc-1", version_id: "v", document: "Employee handbook.pdf", page: 4, heading_path: "Leave", text: "Employees receive twenty five days of annual leave each calendar year. Unused days carry over into the next year up to five days.", highlight: null, dense_rank: 1, dense_score: 0.83, sparse_rank: 2, sparse_score: 5.1, fused_rank: 2, rrf_score: 0.0325, relevance: 0.83, final_rank: 1 },
  { n: 2, chunk_id: "chunk-2", document_id: "doc-1", version_id: "v", document: "Employee handbook.pdf", page: 5, heading_path: "Leave", text: "Parental leave allows sixteen weeks of paid absence.", highlight: null, dense_rank: 2, dense_score: 0.6, sparse_rank: null, sparse_score: null, fused_rank: 1, rrf_score: 0.0328, relevance: 0.6, final_rank: 2 },
];
export const ANSWER = "Employees receive **twenty five days** of annual leave each year [1]. Parental leave is separate [2].";

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

/** Per-page state that other mock files change (for example the two-step setting). */
export const flags = new WeakMap<Page, { totp: boolean }>();

export interface Options {
  documents?: number;
  abstain?: boolean;
  askError?: boolean;
  signedIn?: boolean;
  role?: "reader" | "editor" | "admin";
  editable?: string[]; // collections the user can edit
  conversations?: { id: string; title: string; updated_at: string }[];
  /** Pretend the operator configured analytics (PostHog at https://posthog.test). Off by default. */
  analytics?: boolean;
  /** Pretend the server answers with the offline stand-in (a production deployment with no real model). */
  standIn?: boolean;
}

export async function mockApi(page: Page, opts: Options = {}): Promise<Calls> {
  const flag = { totp: false };
  flags.set(page, flag);
  let signedIn = opts.signedIn ?? true;
  const calls: Calls = { asks: [], feedback: [], patches: [], deleted: [], expireSession: () => (signedIn = false) };
  let conversations = opts.conversations ?? [];
  const me = () => ({
    user: { id: "u1", email: "sam@example.com", name: "Sam Reader", role: opts.role ?? "reader", totp_enabled: flag.totp, must_change_password: false },
    csrf_token: "csrf-1",
    readable_collections: [{ id: "col-1", name: "Handbook" }, { id: "col-2", name: "Finance" }],
    editable_collection_ids: opts.editable ?? [],
  });

  await page.route("**/api/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace(/^\/api/, "");
    const method = req.method();
    const body = req.postData() ? JSON.parse(req.postData()!) : undefined;

    if (path === "/public-config") {
      return json(route, {
        analytics: opts.analytics ? { key: "phc_test_key", host: "https://posthog.test" } : null,
        organisation: opts.analytics ? "Example Ltd" : null,
        contact: opts.analytics ? "privacy@example.com" : null,
        policy: { version: 1, updated: "12 December 2026" },
        stand_in_model: opts.standIn ?? false,
        uploads: { max_files: 20, max_mb: 25, supported: "PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx), HTML, Markdown and plain text" },
      });
    }
    if (path === "/me") return signedIn ? json(route, me()) : json(route, { detail: "Sign in to continue." }, 401);
    if (path === "/auth/login") {
      if (body.password !== "correct horse battery") return json(route, { detail: "Email or password is incorrect." }, 401);
      signedIn = true;
      return json(route, { user: me().user, csrf_token: "csrf-1" });
    }
    if (path === "/auth/logout") {
      signedIn = false;
      return route.fulfill({ status: 204 });
    }
    if (!signedIn) return json(route, { detail: "Your session ended. Sign in again." }, 401);
    if (path === "/status") {
      const documents = opts.documents ?? 3;
      return json(route, { state: documents ? "ready" : "empty", documents, passages: documents * 12, running_jobs: 0, embedding_model: "gemini-embedding-001", answer_model: "gemini-3.5-flash-lite" });
    }
    if (path === "/suggestions") return json(route, ["What does the section “Leave” say?", "What does the section “Expenses” say?"]);
    if (path === "/conversations" && method === "GET") return json(route, conversations);
    if (path.startsWith("/conversations/") && method === "GET") {
      const id = path.split("/")[2];
      const c = conversations.find((x) => x.id === id);
      if (!c) return json(route, { detail: "Not found." }, 404);
      return json(route, {
        ...c,
        messages: [
          { id: "m-q", role: "user", text: "How much leave do I get?", model: null, provider: null, cached: false, abstained: false, latency_ms: null, ttft_ms: null, feedback: null, sources: [] },
          { id: "m-a", role: "assistant", text: ANSWER, model: "gemini-3.5-flash-lite", provider: "gemini", cached: false, abstained: false, latency_ms: 1800, ttft_ms: 400, feedback: "up",
            sources: SOURCES.map((s) => ({ n: s.n, chunk_id: s.chunk_id, cited: true, available: true, document: s.document, document_id: s.document_id, page: s.page, text: s.text, highlight: null, dense_rank: s.dense_rank, sparse_rank: s.sparse_rank, fused_rank: s.fused_rank, final_rank: s.final_rank, scores: { dense_score: s.dense_score, sparse_score: s.sparse_score, rrf_score: s.rrf_score, relevance: s.relevance } })) },
        ],
      });
    }
    if (path.startsWith("/conversations/") && method === "PATCH") {
      calls.patches.push(body);
      conversations = conversations.map((c) => (c.id === path.split("/")[2] ? { ...c, title: body.title } : c));
      return json(route, conversations[0]);
    }
    if (path.startsWith("/conversations/") && method === "DELETE") {
      const id = path.split("/")[2];
      calls.deleted.push(id);
      conversations = conversations.filter((c) => c.id !== id);
      return route.fulfill({ status: 204 });
    }
    if (path.startsWith("/messages/") && path.endsWith("/feedback")) {
      calls.feedback.push({ id: path.split("/")[2], body });
      return route.fulfill({ status: 204 });
    }
    if (path === "/ask") {
      calls.asks.push(body);
      if (opts.askError) {
        return route.fulfill({ status: 200, contentType: "application/x-ndjson", body: [{ event: "stage", stage: "searching_meaning", conversation_id: "conv-new" }, { event: "error", code: "answer_unavailable", message: "The answer service isn't responding. Try again in a moment.", conversation_id: "conv-new" }].map((e) => JSON.stringify(e)).join("\n") + "\n" });
      }
      const cid = (body.conversation_id as string | undefined) ?? "conv-new";
      const lines: unknown[] = [
        { event: "stage", stage: "searching_meaning", conversation_id: cid },
        { event: "stage", stage: "searching_keywords", conversation_id: cid },
        { event: "stage", stage: "merging", conversation_id: cid },
      ];
      if (opts.abstain) {
        const text = "The documents don't cover this question. Collections searched: Handbook, Finance. Try rephrasing it or widening the scope.";
        lines.push({ event: "sources", passages: [], conversation_id: cid }, { event: "stage", stage: "writing", conversation_id: cid }, { event: "delta", text }, { event: "done", message_id: "m-abs", conversation_id: cid, cited: [], model: "gemini-3.5-flash-lite", provider: "gemini", latency_ms: 300, ttft_ms: null, abstained: true, text, highlights: {} });
      } else {
        lines.push({ event: "sources", passages: SOURCES, conversation_id: cid }, { event: "stage", stage: "writing", conversation_id: cid }, { event: "delta", text: ANSWER.slice(0, 40) }, { event: "delta", text: ANSWER.slice(40) },
          { event: "done", message_id: "m-1", conversation_id: cid, cited: [1, 2], model: "gemini-3.5-flash-lite", provider: "gemini", latency_ms: 2140, ttft_ms: 500, abstained: false, text: ANSWER, highlights: { "1": "Employees receive twenty five days of annual leave each calendar year." } });
      }
      if (!conversations.some((c) => c.id === cid)) conversations = [{ id: cid, title: String(body.question).slice(0, 60), updated_at: new Date().toISOString() }, ...conversations];
      return route.fulfill({ status: 200, contentType: "application/x-ndjson", body: lines.map((l) => JSON.stringify(l)).join("\n") + "\n" });
    }
    return json(route, { detail: "Not found." }, 404);
  });
  return calls;
}

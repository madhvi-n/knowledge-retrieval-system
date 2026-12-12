import type { AskEvent, DoneInfo, Source, Stage, StoredConversation, StoredSource } from "../../api/types";

export const STAGES: { id: Stage; label: string }[] = [
  { id: "searching_meaning", label: "Searching by meaning" },
  { id: "searching_keywords", label: "Searching by keywords" },
  { id: "merging", label: "Merging and reranking passages" },
  { id: "writing", label: "Writing the answer" },
];

export type TurnStatus = "streaming" | "done" | "error" | "stopped";

export interface Turn {
  key: string;
  question: string;
  status: TurnStatus;
  stage: Stage | null;
  sources: Source[];
  text: string;
  notice: { kind: "cached" | "fallback_used"; message: string } | null;
  messageId: string | null;
  model: string | null;
  cached: boolean;
  abstained: boolean;
  latencyMs: number | null;
  cited: number[];
  error: string | null;
  feedback: "up" | "down" | null;
}

let counter = 0;
export function newTurn(question: string): Turn {
  counter += 1;
  return {
    key: `t${Date.now()}-${counter}`,
    question,
    status: "streaming",
    stage: null,
    sources: [],
    text: "",
    notice: null,
    messageId: null,
    model: null,
    cached: false,
    abstained: false,
    latencyMs: null,
    cited: [],
    error: null,
    feedback: null,
  };
}

/** One event in, the next state of the turn out. */
export function applyEvent(turn: Turn, e: AskEvent): Turn {
  switch (e.event) {
    case "stage":
      return { ...turn, stage: e.stage };
    case "sources":
      return { ...turn, sources: e.passages };
    case "delta":
      return { ...turn, text: turn.text + e.text };
    case "notice":
      return { ...turn, notice: { kind: e.kind, message: e.message }, cached: e.kind === "cached" || turn.cached };
    case "done": {
      const d: DoneInfo = e;
      return {
        ...turn,
        status: "done",
        text: d.text,
        messageId: d.message_id,
        model: d.model,
        abstained: d.abstained,
        latencyMs: d.latency_ms,
        cited: d.cited,
        sources: turn.sources.map((s) => ({ ...s, highlight: d.highlights[String(s.n)] ?? s.highlight, cited: d.cited.includes(s.n) })),
      };
    }
    case "error":
      return { ...turn, status: "error", error: e.message };
  }
}

function fromStored(s: StoredSource): Source {
  return {
    n: s.n,
    chunk_id: s.chunk_id,
    document_id: s.document_id,
    document: s.document,
    page: s.page,
    text: s.text,
    highlight: s.highlight,
    dense_rank: s.dense_rank,
    dense_score: s.scores?.dense_score ?? null,
    sparse_rank: s.sparse_rank,
    sparse_score: s.scores?.sparse_score ?? null,
    fused_rank: s.fused_rank,
    rrf_score: s.scores?.rrf_score ?? null,
    relevance: s.scores?.relevance ?? null,
    final_rank: s.final_rank,
    cited: s.cited,
    available: s.available,
  };
}

/** Pair each saved question with the answer that follows it. A question with no answer shows as stopped. */
export function turnsFromConversation(c: StoredConversation): Turn[] {
  const turns: Turn[] = [];
  for (let i = 0; i < c.messages.length; i++) {
    const m = c.messages[i];
    if (m.role !== "user") continue;
    const a = c.messages[i + 1]?.role === "assistant" ? c.messages[i + 1] : null;
    const t = newTurn(m.text);
    turns.push(
      a
        ? {
            ...t,
            status: "done",
            text: a.text,
            messageId: a.id,
            model: a.model,
            cached: a.cached,
            abstained: a.abstained,
            latencyMs: a.latency_ms,
            feedback: a.feedback,
            sources: a.sources.map(fromStored),
            cited: a.sources.filter((s) => s.cited).map((s) => s.n),
          }
        : { ...t, status: "stopped" },
    );
  }
  return turns;
}

/** Group conversations for the list: today, the last 7 days, older. */
export function groupByAge<T extends { updated_at: string }>(items: T[], now = new Date()): { label: string; items: T[] }[] {
  const startOfDay = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const week = startOfDay - 6 * 86400000;
  const groups = [
    { label: "Today", items: [] as T[] },
    { label: "Last 7 days", items: [] as T[] },
    { label: "Older", items: [] as T[] },
  ];
  for (const it of items) {
    const t = new Date(it.updated_at).getTime();
    groups[t >= startOfDay ? 0 : t >= week ? 1 : 2].items.push(it);
  }
  return groups.filter((g) => g.items.length);
}

/** Turn "[1]" into a link the renderer shows as a citation marker; the rest of the text is untouched. */
export function linkCitations(text: string): string {
  return text.replace(/\[(\d+)\](?!\()/g, "[$1](#cite-$1)");
}

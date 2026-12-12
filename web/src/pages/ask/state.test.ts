import { describe, expect, test } from "vitest";

import type { AskEvent, Source, StoredConversation } from "../../api/types";
import { applyEvent, groupByAge, linkCitations, newTurn, turnsFromConversation } from "./state";

const src = (n: number, extra: Partial<Source> = {}): Source => ({
  n, chunk_id: `c${n}`, document_id: "d", document: "guide.pdf", page: n, text: `Passage ${n}.`, highlight: null,
  dense_rank: n, dense_score: 0.5, sparse_rank: null, sparse_score: null, fused_rank: n, rrf_score: 0.03, relevance: 0.6,
  final_rank: n, ...extra,
});

describe("applyEvent", () => {
  test("a full answer builds up turn by turn", () => {
    const events: AskEvent[] = [
      { event: "stage", stage: "searching_meaning" },
      { event: "stage", stage: "writing" },
      { event: "sources", passages: [src(1), src(2)] },
      { event: "delta", text: "Twenty five " },
      { event: "delta", text: "days [1]." },
      { event: "done", message_id: "m1", conversation_id: "c1", cited: [1], model: "m", provider: "p", latency_ms: 2100, ttft_ms: 300, abstained: false, text: "Twenty five days [1].", highlights: { "1": "Passage 1." } },
    ];
    let t = newTurn("How many days?");
    for (const e of events) t = applyEvent(t, e);
    expect(t.status).toBe("done");
    expect(t.text).toBe("Twenty five days [1].");
    expect(t.cited).toEqual([1]);
    expect(t.sources.map((s) => [s.n, s.cited, s.highlight])).toEqual([[1, true, "Passage 1."], [2, false, null]]);
    expect(t.latencyMs).toBe(2100);
  });

  test("the final text replaces what was streamed", () => {
    let t = applyEvent(newTurn("q"), { event: "delta", text: "Yes [9]." });
    t = applyEvent(t, { event: "done", message_id: "m", conversation_id: "c", cited: [], model: "m", provider: "p", latency_ms: 1, ttft_ms: 1, abstained: false, text: "Yes.", highlights: {} });
    expect(t.text).toBe("Yes.");
  });

  test("notices and errors", () => {
    expect(applyEvent(newTurn("q"), { event: "notice", kind: "cached", message: "x" }).cached).toBe(true);
    expect(applyEvent(newTurn("q"), { event: "notice", kind: "fallback_used", message: "backup" }).notice?.kind).toBe("fallback_used");
    const failed = applyEvent(newTurn("q"), { event: "error", code: "answer_unavailable", message: "The answer service isn't responding." });
    expect([failed.status, failed.error]).toEqual(["error", "The answer service isn't responding."]);
  });
});

describe("turnsFromConversation", () => {
  const stored = (messages: StoredConversation["messages"]): StoredConversation => ({ id: "c", title: "t", updated_at: "2026-01-01T00:00:00Z", messages });
  const base = { model: null, provider: null, cached: false, abstained: false, latency_ms: null, ttft_ms: null, feedback: null, sources: [] };

  test("questions are paired with their answers", () => {
    const turns = turnsFromConversation(stored([
      { id: "1", role: "user", text: "Q1", ...base },
      { id: "2", role: "assistant", text: "A1", ...base, model: "gem", feedback: "up", cached: true },
      { id: "3", role: "user", text: "Q2", ...base },
    ]));
    expect(turns.map((t) => [t.question, t.status, t.text])).toEqual([["Q1", "done", "A1"], ["Q2", "stopped", ""]]);
    expect(turns[0]).toMatchObject({ model: "gem", feedback: "up", cached: true, messageId: "2" });
  });

  test("saved sources keep their scores and whether they can still be shown", () => {
    const [t] = turnsFromConversation(stored([
      { id: "1", role: "user", text: "Q", ...base },
      { id: "2", role: "assistant", text: "A [1]", ...base, sources: [
        { n: 1, chunk_id: "c1", cited: true, available: true, document: "a.pdf", document_id: "d", page: 2, text: "t", highlight: "t", dense_rank: 1, sparse_rank: null, fused_rank: 1, final_rank: 1, scores: { dense_score: 0.9, sparse_score: null, rrf_score: 0.03, relevance: 0.8 } },
        { n: 2, chunk_id: null, cited: false, available: false, document: null, document_id: null, page: null, text: null, highlight: null, dense_rank: 2, sparse_rank: 1, fused_rank: 2, final_rank: 2, scores: null },
      ] },
    ]));
    expect(t.cited).toEqual([1]);
    expect(t.sources[0]).toMatchObject({ dense_score: 0.9, relevance: 0.8, available: true });
    expect(t.sources[1]).toMatchObject({ available: false, text: null });
  });
});

describe("groupByAge", () => {
  const now = new Date(2026, 5, 15, 12, 0, 0);
  const at = (daysAgo: number, hour = 9) => new Date(2026, 5, 15 - daysAgo, hour).toISOString();

  test("today, last 7 days, older; empty groups are left out", () => {
    const g = groupByAge([{ updated_at: at(0), id: "a" }, { updated_at: at(3), id: "b" }, { updated_at: at(6), id: "c" }, { updated_at: at(7), id: "d" }, { updated_at: at(40), id: "e" }], now);
    expect(g.map((x) => [x.label, x.items.map((i) => i.id)])).toEqual([["Today", ["a"]], ["Last 7 days", ["b", "c"]], ["Older", ["d", "e"]]]);
    expect(groupByAge([{ updated_at: at(0) }], now).map((x) => x.label)).toEqual(["Today"]);
    expect(groupByAge([], now)).toEqual([]);
  });
});

describe("linkCitations", () => {
  test("numbers in brackets become citation links", () => {
    expect(linkCitations("Yes [1][2], and [10].")).toBe("Yes [1](#cite-1)[2](#cite-2), and [10](#cite-10).");
  });
  test("real links and plain brackets are left alone", () => {
    expect(linkCitations("[docs](http://x.test) and [note]")).toBe("[docs](http://x.test) and [note]");
    expect(linkCitations("[1](http://x.test)")).toBe("[1](http://x.test)");
  });
});

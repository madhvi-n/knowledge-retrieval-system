import { IconArrowDown, IconArrowUp, IconX } from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import type { Source } from "../../api/types";
import type { Turn } from "./state";

interface Props {
  turn: Turn | null;
  selected: number | null;
  onSelect: (n: number) => void;
  open: boolean; // wide screens: a collapsible side column; small screens: a bottom sheet
  onClose: () => void;
}

const num = (v: number | null, digits = 2) => (v === null ? "–" : v.toFixed(digits));

/** The passage split around its highlighted sentence, shortened unless `full`. */
export function excerpt(text: string, highlight: string | null, full: boolean): { before: string; mark: string; after: string } {
  const at = highlight ? text.indexOf(highlight) : -1;
  if (full || text.length <= 420) return at < 0 ? { before: text, mark: "", after: "" } : { before: text.slice(0, at), mark: highlight!, after: text.slice(at + highlight!.length) };
  if (at < 0) return { before: text.slice(0, 400) + "…", mark: "", after: "" };
  const from = Math.max(0, at - 120);
  const to = Math.min(text.length, at + highlight!.length + 120);
  return { before: (from > 0 ? "…" : "") + text.slice(from, at), mark: highlight!, after: text.slice(at + highlight!.length, to) + (to < text.length ? "…" : "") };
}

function Detail({ s }: { s: Source }) {
  const [full, setFull] = useState(false);
  const parts = excerpt(s.text ?? "", s.highlight, full);
  const long = (s.text ?? "").length > 420;
  const link = s.document_id ? `/documents/${s.document_id}?page=${s.page ?? 1}${s.chunk_id ? `&passage=${s.chunk_id}` : ""}` : null;
  return (
    <div className="detail" aria-label={`Passage ${s.n}`}>
      <div>
        <b>{s.document}</b>
        {s.page !== null && <div className="muted">Page {s.page}</div>}
      </div>
      <blockquote>
        {parts.before}
        {parts.mark && <mark>{parts.mark}</mark>}
        {parts.after}
      </blockquote>
      {long && <button className="btn sm" style={{ justifySelf: "start" }} onClick={() => setFull((f) => !f)}>{full ? "Show less" : "Show full passage"}</button>}
      <h2>Why this passage was used</h2>
      <ul className="why">
        <li><span>Meaning match</span><span>{s.dense_rank ? `#${s.dense_rank} · cosine ${num(s.dense_score)}` : "not in the top matches"}</span></li>
        <li><span>Keyword match</span><span>{s.sparse_rank ? `#${s.sparse_rank} · BM25 ${num(s.sparse_score)}` : "no shared words"}</span></li>
        <li><span>Merged</span><span>{s.fused_rank ? `#${s.fused_rank} · RRF ${num(s.rrf_score, 4)}` : "–"}</span></li>
        <li><span>After reranking</span><span>{s.final_rank ? `#${s.final_rank}` : "–"}</span></li>
      </ul>
      {link && s.page !== null && <Link to={link}>Open page {s.page} in the document</Link>}
    </div>
  );
}

export function SourcesPanel({ turn, selected, onSelect, open, onClose }: Props) {
  const [mode, setMode] = useState<"final" | "before">("final");
  const sources = turn?.sources ?? [];
  const rows = useMemo(() => [...sources].sort((a, b) => (mode === "final" ? (a.final_rank ?? a.n) - (b.final_rank ?? b.n) : (a.fused_rank ?? a.n) - (b.fused_rank ?? b.n))), [sources, mode]);
  const cited = sources.filter((s) => s.cited ?? turn?.cited.includes(s.n)).length;
  const current = sources.find((s) => s.n === selected && s.available !== false) ?? null;

  return (
    <aside className={`sources${open ? " open" : " closed"}`} aria-label="Sources">
      <header>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <h2 style={{ flex: 1 }}>Sources</h2>
          <button className="btn ghost icon sm" aria-label="Close sources" onClick={onClose}><IconX size={16} stroke={1.5} /></button>
        </div>
        {turn && <div className="for">{turn.question}</div>}
        {turn && sources.length > 0 && <div className="muted">{sources.length} {sources.length === 1 ? "passage" : "passages"}, {cited} cited</div>}
        {sources.length > 0 && (
          <div className="seg" role="group" aria-label="Order" style={{ justifySelf: "start" }}>
            <button aria-pressed={mode === "final"} onClick={() => setMode("final")}>Final order</button>
            <button aria-pressed={mode === "before"} onClick={() => setMode("before")}>Before reranking</button>
          </div>
        )}
      </header>
      {sources.length === 0 ? (
        <p className="sourcesempty">
          {!turn ? "Passages used for an answer appear here." : turn.abstained ? "No passages were used for this answer." : turn.status === "streaming" ? "Looking for passages…" : "No passages were used for this answer."}
        </p>
      ) : (
        <div className="srcbody">
          {rows.map((s) => {
            const move = (s.fused_rank ?? 0) - (s.final_rank ?? 0);
            const gone = s.available === false;
            return (
              <button key={s.n} className="src" aria-pressed={selected === s.n} onClick={() => onSelect(s.n)} disabled={gone}>
                <span className="n">{s.n}</span>
                <span className="meta">
                  <span className="name">{gone ? "No longer available" : s.document}</span>
                  {!gone && s.page !== null && <span className="muted">p. {s.page}</span>}
                  <span className={`tag${s.cited ?? turn?.cited.includes(s.n) ? " cited" : ""}`}>{s.cited ?? turn?.cited.includes(s.n) ? "Cited" : "Not cited"}</span>
                  {mode === "final" && move !== 0 && (
                    <span className="move" aria-label={move > 0 ? `Moved up ${move}` : `Moved down ${-move}`}>
                      {move > 0 ? <IconArrowUp size={12} stroke={1.5} /> : <IconArrowDown size={12} stroke={1.5} />}
                      {Math.abs(move)}
                    </span>
                  )}
                </span>
                {!gone && <span className="snip">{s.text}</span>}
                {!gone && <span className="score">Score {num(s.relevance)}</span>}
              </button>
            );
          })}
        </div>
      )}
      {current && <Detail key={`${turn?.key}-${current.n}`} s={current} />}
    </aside>
  );
}

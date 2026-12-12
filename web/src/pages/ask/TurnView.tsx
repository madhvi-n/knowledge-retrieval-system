import { IconCheck, IconCopy, IconLayoutSidebarRight, IconRefresh } from "@tabler/icons-react";
import { useState } from "react";

import { Answer } from "./Answer";
import { Feedback } from "./Feedback";
import { STAGES, type Turn } from "./state";

interface Props {
  turn: Turn;
  isLast: boolean;
  selected: number | null;
  onCite: (n: number) => void;
  onRated: (rating: "up" | "down") => void;
  onRetry: () => void;
  onDismiss: () => void;
  onRegenerate: () => void;
  onShowSources: () => void;
}

function Stages({ stage }: { stage: Turn["stage"] }) {
  const at = STAGES.findIndex((s) => s.id === stage);
  return (
    <>
      <ol className="stages" aria-label="Progress">
        {STAGES.map((s, i) => (
          <li key={s.id} className={i < at ? "done" : i === at ? "now" : ""} aria-current={i === at ? "step" : undefined}>
            {i < at ? <IconCheck size={14} stroke={1.5} aria-hidden="true" /> : <span style={{ width: 14 }} />}
            {s.label}
          </li>
        ))}
      </ol>
      <div className="skeleton" aria-hidden="true"><i /><i /><i /></div>
    </>
  );
}

export function TurnView({ turn, isLast, selected, onCite, onRated, onRetry, onDismiss, onRegenerate, onShowSources }: Props) {
  const [copied, setCopied] = useState(false);
  const waiting = turn.status === "streaming" && !turn.text;
  const finished = turn.status === "done" || turn.status === "stopped";

  async function copy() {
    try {
      await navigator.clipboard.writeText(turn.text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked: nothing to do */
    }
  }

  return (
    <section aria-label="Question and answer" className="a" style={{ gap: 14 }}>
      <div className="q">{turn.question}</div>
      <div className="a" aria-busy={turn.status === "streaming"}>
        <div className="ahead">
          <span>Answer</span> {turn.model && <span className="mono">{turn.model}</span>}
        </div>

        {waiting && <Stages stage={turn.stage} />}

        {turn.status === "error" && (
          <div className="alert" role="alert">
            <p>{turn.error}</p>
            <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
              <button className="btn sm" onClick={onRetry}>Try again</button>
              <button className="btn ghost sm" onClick={onDismiss}>Dismiss</button>
            </div>
          </div>
        )}

        {turn.notice?.kind === "fallback_used" && <p className="notice">{turn.notice.message}</p>}

        {turn.abstained && finished ? (
          <div className="abstain">
            <b>The documents don't cover this</b>
            <p>{turn.text.replace(/^The documents don't cover this question\.\s*/, "")}</p>
          </div>
        ) : (
          turn.text && <Answer text={turn.text} selected={selected} onCite={onCite} />
        )}

        {turn.status === "stopped" && <p className="muted">Stopped.</p>}

        {finished && (
          <div className="afoot">
            {turn.latencyMs !== null && <span>{(turn.latencyMs / 1000).toFixed(1)} s</span>}
            {turn.cached && <span>· from cache</span>}
            <span className="sep" />
            {turn.text && !turn.abstained && (
              <button className="btn ghost sm" onClick={() => void copy()} aria-label={copied ? "Copied" : "Copy answer"}>
                {copied ? <IconCheck size={14} stroke={1.5} /> : <IconCopy size={14} stroke={1.5} />} {copied ? "Copied" : "Copy"}
              </button>
            )}
            {turn.sources.length > 0 && (
              <button className="btn ghost sm only-small" onClick={onShowSources}>
                <IconLayoutSidebarRight size={14} stroke={1.5} /> Sources
              </button>
            )}
            {isLast && turn.status === "done" && (
              <button className="btn ghost sm" onClick={onRegenerate}>
                <IconRefresh size={14} stroke={1.5} /> Regenerate
              </button>
            )}
            {turn.messageId && turn.status === "done" && <Feedback messageId={turn.messageId} value={turn.feedback} onRated={onRated} />}
          </div>
        )}
      </div>
    </section>
  );
}

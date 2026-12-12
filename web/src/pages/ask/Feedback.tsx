import { IconThumbDown, IconThumbUp } from "@tabler/icons-react";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { api, ApiError } from "../../api/client";

const REASONS: { id: string; label: string }[] = [
  { id: "wrong", label: "Wrong" },
  { id: "incomplete", label: "Incomplete" },
  { id: "wrong_source", label: "Wrong source" },
  { id: "outdated", label: "Outdated" },
  { id: "other", label: "Other" },
];

interface Props {
  messageId: string;
  value: "up" | "down" | null;
  onRated: (rating: "up" | "down") => void;
}

export function Feedback({ messageId, value, onRated }: Props) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [error, setError] = useState<string | null>(null);
  const downBtn = useRef<HTMLButtonElement>(null);
  const first = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) first.current?.focus();
  }, [open]);

  async function send(rating: "up" | "down") {
    setError(null);
    try {
      await api(`/messages/${messageId}/feedback`, {
        method: "POST",
        body: { rating, reason: rating === "down" ? reason ?? undefined : undefined, comment: comment.trim() || undefined },
      });
      onRated(rating);
      setOpen(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Your feedback wasn't saved. Try again.");
    }
  }

  function close() {
    setOpen(false);
    downBtn.current?.focus();
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void send("down");
  }

  return (
    <span className="pop">
      <button className="btn ghost icon sm" aria-label="Good answer" aria-pressed={value === "up"} onClick={() => void send("up")}>
        <IconThumbUp size={16} stroke={1.5} fill={value === "up" ? "currentColor" : "none"} />
      </button>
      <button ref={downBtn} className="btn ghost icon sm" aria-label="Bad answer" aria-pressed={value === "down"} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <IconThumbDown size={16} stroke={1.5} fill={value === "down" ? "currentColor" : "none"} />
      </button>
      {open && (
        <form className="popover" role="dialog" aria-label="What was wrong with this answer?" onSubmit={submit} onKeyDown={(e) => e.key === "Escape" && close()}>
          <b>What was wrong?</b>
          {REASONS.map((r, i) => (
            <label key={r.id} className="opt">
              <input ref={i === 0 ? first : undefined} type="radio" name="reason" checked={reason === r.id} onChange={() => setReason(r.id)} /> {r.label}
            </label>
          ))}
          <div>
            <label className="lbl" htmlFor={`c-${messageId}`}>Comment (optional)</label>
            <textarea id={`c-${messageId}`} className="field" rows={2} maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)} />
          </div>
          {error && <p className="alert" role="alert">{error}</p>}
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <button type="button" className="btn sm" onClick={close}>Cancel</button>
            <button type="submit" className="btn primary sm">Send feedback</button>
          </div>
        </form>
      )}
    </span>
  );
}

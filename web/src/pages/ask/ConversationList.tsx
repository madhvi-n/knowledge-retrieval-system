import { IconCheck, IconPencil, IconPlus, IconTrash, IconX } from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../../api/client";
import type { ConversationSummary } from "../../api/types";
import { groupByAge } from "./state";

interface Props {
  items: ConversationSummary[];
  activeId: string | undefined;
  onNew: () => void;
  onChanged: () => void;
  onDeleted: (id: string) => void;
  hidden: boolean;
  onClose: () => void; // narrow screens: the list is a drawer
}

export function ConversationList({ items, activeId, onNew, onChanged, onDeleted, hidden, onClose }: Props) {
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [confirming, setConfirming] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const shown = useMemo(() => items.filter((c) => c.title.toLowerCase().includes(q.trim().toLowerCase())), [items, q]);
  const groups = useMemo(() => groupByAge(shown), [shown]);

  async function rename(id: string) {
    const next = title.trim();
    setEditing(null);
    if (!next) return;
    try {
      await api(`/conversations/${id}`, { method: "PATCH", body: { title: next } });
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The conversation wasn't renamed.");
    }
  }

  async function remove(id: string) {
    setConfirming(null);
    try {
      await api(`/conversations/${id}`, { method: "DELETE" });
      onDeleted(id);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The conversation wasn't deleted.");
    }
  }

  return (
    <aside className="convs" hidden={hidden} aria-label="Conversations">
      <header>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn" style={{ flex: 1 }} onClick={onNew}><IconPlus size={16} stroke={1.5} /> New chat</button>
          <button className="btn ghost icon only-small" aria-label="Close conversations" onClick={onClose}><IconX size={16} stroke={1.5} /></button>
        </div>
        <label className="sr-only" htmlFor="conv-search">Search conversations</label>
        <input id="conv-search" className="field" type="search" placeholder="Search conversations" value={q} onChange={(e) => setQ(e.target.value)} />
        {error && <p className="alert" role="alert">{error}</p>}
      </header>
      <ul>
        {groups.length === 0 && <li className="muted" style={{ padding: 8 }}>{q ? "No conversations match." : "No conversations yet."}</li>}
        {groups.map((g) => (
          <li key={g.label}>
            <div className="when">{g.label}</div>
            <ul style={{ padding: 0 }}>
              {g.items.map((c) => (
                <li key={c.id} className={`conv${c.id === activeId ? " active" : ""}`}>
                  {editing === c.id ? (
                    <>
                      <input className="field" aria-label="Conversation name" autoFocus value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void rename(c.id); if (e.key === "Escape") setEditing(null); }} />
                      <button className="btn ghost icon sm" aria-label="Save name" onClick={() => void rename(c.id)}><IconCheck size={14} stroke={1.5} /></button>
                    </>
                  ) : confirming === c.id ? (
                    <>
                      <span style={{ flex: 1, padding: "6px 8px" }}>Delete this chat?</span>
                      <button className="btn sm" onClick={() => void remove(c.id)}>Delete</button>
                      <button className="btn ghost icon sm" aria-label="Keep conversation" onClick={() => setConfirming(null)}><IconX size={14} stroke={1.5} /></button>
                    </>
                  ) : (
                    <>
                      <Link to={`/ask/${c.id}`} aria-current={c.id === activeId ? "page" : undefined}>{c.title}</Link>
                      <button className="btn ghost icon sm" aria-label={`Rename ${c.title}`} onClick={() => { setEditing(c.id); setTitle(c.title); }}><IconPencil size={14} stroke={1.5} /></button>
                      <button className="btn ghost icon sm" aria-label={`Delete ${c.title}`} onClick={() => setConfirming(c.id)}><IconTrash size={14} stroke={1.5} /></button>
                    </>
                  )}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </aside>
  );
}

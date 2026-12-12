import { IconChevronDown, IconPlayerStopFilled, IconSend, IconX } from "@tabler/icons-react";
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";

import type { CollectionRef } from "../../api/types";

const DRAFT = "retriv.draft";

function loadDraft(): string {
  try {
    return sessionStorage.getItem(DRAFT) ?? "";
  } catch {
    return "";
  }
}
export function saveDraft(v: string): void {
  try {
    if (v) sessionStorage.setItem(DRAFT, v);
    else sessionStorage.removeItem(DRAFT);
  } catch {
    /* storage blocked */
  }
}

interface Props {
  collections: CollectionRef[];
  scope: string[]; // chosen collection ids; empty means all
  onScope: (ids: string[]) => void;
  busy: boolean;
  onSend: (question: string) => void;
  onStop: () => void;
}

export function Composer({ collections, scope, onScope, busy, onSend, onStop }: Props) {
  const [text, setText] = useState(loadDraft);
  const [menu, setMenu] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [text]);

  useEffect(() => {
    if (!menu) return;
    const close = (e: MouseEvent) => !menuRef.current?.contains(e.target as Node) && setMenu(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [menu]);

  function change(v: string) {
    setText(v);
    saveDraft(v);
  }

  function submit() {
    const q = text.trim();
    if (!q || busy) return;
    onSend(q);
    change("");
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  const toggle = (id: string) => onScope(scope.includes(id) ? scope.filter((s) => s !== id) : [...scope, id]);
  const chosen = collections.filter((c) => scope.includes(c.id));

  return (
    <div className="composer">
      <div className="box">
        <label className="sr-only" htmlFor="question">Your question</label>
        <textarea id="question" ref={area} rows={1} placeholder="Ask a question" value={text} onChange={(e) => change(e.target.value)} onKeyDown={onKey} />
        <div className="bar">
          <div className="scope" ref={menuRef}>
            <button type="button" className="btn sm" aria-expanded={menu} aria-haspopup="true" onClick={() => setMenu((m) => !m)}>
              {chosen.length === 0 ? "All my collections" : "Collections"} <IconChevronDown size={14} stroke={1.5} />
            </button>
            {menu && (
              <div className="scopemenu" role="group" aria-label="Collections to search" onKeyDown={(e) => e.key === "Escape" && setMenu(false)}>
                <label><input type="radio" name="scope" checked={scope.length === 0} onChange={() => onScope([])} /> All my collections</label>
                {collections.map((c) => (
                  <label key={c.id}><input type="checkbox" checked={scope.includes(c.id)} onChange={() => toggle(c.id)} /> {c.name}</label>
                ))}
              </div>
            )}
          </div>
          {chosen.map((c) => (
            <span key={c.id} className="chip">
              {c.name}
              <button type="button" aria-label={`Remove ${c.name}`} onClick={() => toggle(c.id)}><IconX size={12} stroke={1.5} /></button>
            </span>
          ))}
          <span style={{ flex: 1 }} />
          {busy ? (
            <button type="button" className="btn icon" aria-label="Stop" onClick={onStop}><IconPlayerStopFilled size={16} /></button>
          ) : (
            <button type="button" className="btn primary icon" aria-label="Send" disabled={!text.trim()} onClick={submit}><IconSend size={16} stroke={1.5} /></button>
          )}
        </div>
      </div>
    </div>
  );
}

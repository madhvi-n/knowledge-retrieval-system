import { IconLayoutSidebar, IconLayoutSidebarRight, IconPlus } from "@tabler/icons-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../../api/client";
import type { ConversationSummary, Status } from "../../api/types";
import { useAuth } from "../../auth";
import { useTitle } from "../../title";
import { Composer } from "./Composer";
import { ConversationList } from "./ConversationList";
import { SourcesPanel } from "./SourcesPanel";
import { TurnView } from "./TurnView";
import { useAsk } from "./useAsk";
import { track } from "../../analytics";

const wide = () => typeof matchMedia === "function" && matchMedia("(min-width: 1024px)").matches;
// Wide enough for the conversation list, the answer and the sources side by side (menu 240 + list 260 + sources 380
// leaves the answer 400 pixels at 1280). Narrower, but still wide, opening one side column closes the other.
const roomy = () => typeof matchMedia === "function" && matchMedia("(min-width: 1280px)").matches;

export function Ask() {
  useTitle("Ask");
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const { me } = useAuth();
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [status, setStatus] = useState<Status | null>(null);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [scope, setScope] = useState<string[]>([]);
  const [listOpen, setListOpen] = useState(wide);
  const [panelOpen, setPanelOpen] = useState(roomy); // a side column on wide screens, a bottom sheet on small ones
  const [selected, setSelected] = useState<{ key: string; n: number } | null>(null);
  const [announcement, setAnnouncement] = useState("");

  const reload = useCallback(() => {
    api<ConversationSummary[]>("/conversations").then(setConversations).catch(() => {});
  }, []);
  useEffect(reload, [reload]);
  useEffect(() => {
    api<Status>("/status").then(setStatus).catch(() => {});
    api<string[]>("/suggestions").then(setSuggestions).catch(() => {});
  }, []);

  // On narrow screens the list is a drawer: it closes once you have picked something.
  useEffect(() => {
    if (!wide()) setListOpen(false);
  }, [conversationId]);

  const ask = useAsk(conversationId, reload);
  const { turns } = ask;
  const last = turns[turns.length - 1] ?? null;
  const active = turns.find((t) => t.key === selected?.key) ?? [...turns].reverse().find((t) => t.sources.length > 0) ?? last;
  const title = conversations.find((c) => c.id === conversationId)?.title ?? "New chat";
  const canAdd = me?.user.role === "admin" || me?.user.role === "editor";

  // Stay pinned to the bottom while an answer streams, unless the reader scrolled up.
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const onScroll = () => {
    const el = scroller.current;
    if (el) pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [turns]);

  // Announce an answer once, when it is complete, not on every word.
  const doneKey = last?.status === "done" ? last.key : null;
  useEffect(() => {
    if (doneKey && last) setAnnouncement(last.abstained ? "The documents don't cover this." : `Answer ready. ${last.text}`);
    else setAnnouncement("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doneKey]);

  const send = (question: string) => {
    track("question_asked", { collections: scope.length, follow_up: turns.length > 0 });
    pinned.current = true;
    void ask.send(question, { collectionIds: scope });
  };
  const showSources = () => {
    if (wide() && !roomy()) setListOpen(false);
    setPanelOpen(true);
  };
  const toggleSources = () => (panelOpen ? setPanelOpen(false) : showSources());
  const toggleList = () => {
    if (!listOpen && wide() && !roomy()) setPanelOpen(false);
    setListOpen(!listOpen);
  };
  const select = (key: string, n: number) => {
    setSelected({ key, n });
    showSources();
  };
  const newChat = () => {
    setSelected(null);
    if (!wide()) setListOpen(false);
    navigate("/ask");
  };
  const empty = useMemo(() => turns.length === 0 && !ask.loading, [turns.length, ask.loading]);

  return (
    <div className={`ask${listOpen ? "" : " list-closed"}${panelOpen ? "" : " sources-closed"}`}>
      <ConversationList
        hidden={!listOpen}
        onClose={() => setListOpen(false)}
        items={conversations}
        activeId={conversationId}
        onNew={newChat}
        onChanged={reload}
        onDeleted={(id) => {
          reload();
          if (id === conversationId) newChat();
        }}
      />
      <div className="convcol">
        <div className="convhead">
          <button className="btn ghost icon" aria-label={listOpen ? "Hide conversations" : "Show conversations"} aria-expanded={listOpen} onClick={toggleList}>
            <IconLayoutSidebar size={18} stroke={1.5} />
          </button>
          <h1>{title}</h1>
          <button className="btn" aria-label={panelOpen ? "Hide sources" : "Show sources"} aria-expanded={panelOpen} onClick={toggleSources}>
            <IconLayoutSidebarRight size={16} stroke={1.5} /> Sources
          </button>
          <button className="btn" onClick={newChat}><IconPlus size={16} stroke={1.5} /> New chat</button>
        </div>

        <div className="scroller" ref={scroller} onScroll={onScroll}>
          {ask.loadError && <p className="alert" role="alert">{ask.loadError}</p>}
          {ask.loading && <p className="muted" role="status">Loading…</p>}
          {empty && !ask.loadError && (
            <div className="empty">
              {status && status.documents === 0 ? (
                <>
                  <h1>Add a document to start</h1>
                  <p className="muted">There's nothing to search yet.</p>
                  {canAdd ? <Link className="btn primary" to="/documents">Add documents</Link> : <p className="muted">Ask an editor to add documents.</p>}
                </>
              ) : (
                <>
                  <h1>Ask the knowledge base</h1>
                  <p className="muted">Answers cite the passages they come from.</p>
                  {suggestions.length > 0 && (
                    <div className="suggestions">
                      {suggestions.slice(0, 3).map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}
                    </div>
                  )}
                </>
              )}
            </div>
          )}
          <div className="thread">
            {turns.map((t, i) => (
              <TurnView
                key={t.key}
                turn={t}
                isLast={i === turns.length - 1}
                selected={selected?.key === t.key ? selected.n : null}
                onCite={(n) => { track("citation_opened", { n }); select(t.key, n); }}
                onRated={(r) => { track("feedback_given", { rating: r === "up" ? "up" : "down" }); ask.setFeedback(t.key, r); }}
                onRetry={() => void ask.regenerate({ collectionIds: scope })}
                onDismiss={ask.dismissError}
                onRegenerate={() => void ask.regenerate({ collectionIds: scope })}
                onShowSources={() => { setSelected(null); showSources(); }}
              />
            ))}
          </div>
        </div>
        <div className="sr-only" aria-live="polite" role="status">{announcement}</div>

        <Composer collections={me?.readable_collections ?? []} scope={scope} onScope={(ids) => { track("scope_changed", { collections: ids.length }); setScope(ids); }} busy={ask.busy} onSend={send} onStop={ask.stop} />
      </div>
      <SourcesPanel turn={active} selected={selected && active?.key === selected.key ? selected.n : null} onSelect={(n) => { track("source_selected", { n }); if (active) select(active.key, n); }} open={panelOpen} onClose={() => setPanelOpen(false)} />
    </div>
  );
}

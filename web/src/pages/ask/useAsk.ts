import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, ApiError } from "../../api/client";
import { streamAsk } from "../../api/stream";
import type { AskEvent, StoredConversation } from "../../api/types";
import { saveDraft } from "./Composer";
import { applyEvent, newTurn, turnsFromConversation, type Turn } from "./state";

export interface Scope {
  collectionIds: string[]; // empty means all the collections the user can read
}

export function useAsk(routeId: string | undefined, onSaved: () => void) {
  const navigate = useNavigate();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const convId = useRef<string | null>(null);
  const abort = useRef<AbortController | null>(null);

  // Opening a conversation from the list loads it. A route change we caused ourselves does not.
  useEffect(() => {
    if (routeId === convId.current) return;
    abort.current?.abort();
    convId.current = routeId ?? null;
    setLoadError(null);
    if (!routeId) {
      setTurns([]);
      return;
    }
    let alive = true;
    setLoading(true);
    api<StoredConversation>(`/conversations/${routeId}`)
      .then((c) => alive && setTurns(turnsFromConversation(c)))
      .catch((e) => alive && setLoadError(e instanceof ApiError ? e.message : "This conversation couldn't be opened."))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [routeId]);



  const run = useCallback(
    async (question: string, scope: Scope, replaceLast: boolean) => {
      const turn = newTurn(question);
      setTurns((all) => (replaceLast ? [...all.slice(0, -1), turn] : [...all, turn]));
      const controller = new AbortController();
      abort.current = controller;
      const key = turn.key;
      const patch = (fn: (t: Turn) => Turn) => setTurns((all) => all.map((t) => (t.key === key ? fn(t) : t)));
      let finished = false;
      try {
        await streamAsk(
          {
            question,
            conversation_id: convId.current ?? undefined,
            collection_ids: scope.collectionIds.length ? scope.collectionIds : undefined,
            regenerate: replaceLast && convId.current !== null ? true : undefined,
          },
          controller.signal,
          (e: AskEvent) => {
            const id = (e as { conversation_id?: string }).conversation_id;
            if (id) convId.current = id;
            if (e.event === "done" || e.event === "error") finished = true;
            patch((t) => applyEvent(t, e));
          },
        );
      } catch (e) {
        if (e instanceof DOMException && e.name === "AbortError") patch((t) => ({ ...t, status: "stopped" }));
        else {
          if (e instanceof ApiError && e.status === 401) saveDraft(question); // signed out: the question is waiting after sign-in
          patch((t) => ({ ...t, status: "error", error: e instanceof ApiError ? e.message : "Something went wrong. Try again." }));
        }
      } finally {
        if (abort.current === controller) abort.current = null;
      }
      if (finished || controller.signal.aborted) {
        if (convId.current && convId.current !== routeId) navigate(`/ask/${convId.current}`, { replace: true });
        onSaved();
      }
    },
    [navigate, onSaved, routeId],
  );

  const send = useCallback((question: string, scope: Scope) => run(question, scope, false), [run]);
  const regenerate = useCallback((scope: Scope) => {
    const last = turns[turns.length - 1];
    if (last) void run(last.question, scope, true);
  }, [run, turns]);
  const stop = useCallback(() => abort.current?.abort(), []);
  const dismissError = useCallback(() => setTurns((all) => all.slice(0, -1)), []);
  const setFeedback = useCallback((key: string, rating: "up" | "down") => setTurns((all) => all.map((t) => (t.key === key ? { ...t, feedback: rating } : t))), []);

  const busy = turns.some((t) => t.status === "streaming");
  return { turns, loading, loadError, busy, send, regenerate, stop, dismissError, setFeedback };
}

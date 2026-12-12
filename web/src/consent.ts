import { useSyncExternalStore } from "react";

/** The person's cookie choice, kept in this browser. Nothing about it is sent to the server. */
export type Choice = "granted" | "declined";

/** Bump when the policy changes in a way people should be asked about again. */
export const POLICY_VERSION = 1;
export const POLICY_UPDATED = "12 December 2026";

const KEY = "retriv.cookie-choice";
const listeners = new Set<() => void>();
let remembered: Choice | null = null; // only used when the browser will not let us store anything
let storageBlocked = false;

function read(): Choice | null {
  if (storageBlocked) return remembered;
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const stored = JSON.parse(raw) as { choice?: string; version?: number };
    if (stored.version !== POLICY_VERSION) return null; // an older policy: ask again
    return stored.choice === "granted" || stored.choice === "declined" ? stored.choice : null;
  } catch {
    return null; // unreadable: treat as no choice
  }
}

export function getChoice(): Choice | null {
  return read();
}

export function setChoice(choice: Choice | null): void {
  try {
    if (choice === null) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, JSON.stringify({ choice, version: POLICY_VERSION, at: new Date().toISOString() }));
    storageBlocked = false;
  } catch {
    // Private window or blocked storage: the choice lasts until the page closes.
    storageBlocked = true;
    remembered = choice;
  }
  listeners.forEach((l) => l());
}

export function onChoiceChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useChoice(): Choice | null {
  return useSyncExternalStore(onChoiceChange, getChoice, () => null);
}

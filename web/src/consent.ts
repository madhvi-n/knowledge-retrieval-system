import { useSyncExternalStore } from "react";

/** The person's cookie choice, kept in this browser. Nothing about it is sent to the server. */
export type Choice = "granted" | "declined";

/** The policy version comes from the server (it is raised there when people should be asked again). */
let policyVersion: number | null = null;
export function setPolicyVersion(version: number): void {
  if (policyVersion === version) return;
  policyVersion = version;
  listeners.forEach((l) => l());
}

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
    if (policyVersion === null || stored.version !== policyVersion) return null; // none until the server says which version is current; // an older policy: ask again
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
    else localStorage.setItem(KEY, JSON.stringify({ choice, version: policyVersion, at: new Date().toISOString() }));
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

import { getChoice, onChoiceChange } from "./consent";

/**
 * Product analytics (PostHog), strictly opt-in.
 *
 * - Nothing is loaded or sent until the person accepts: the library is fetched with a dynamic import only then.
 * - Declining, or withdrawing later, stops it and deletes its cookies and stored data from this browser.
 * - Events carry numbers, booleans and a rating, never text. Anything else is dropped before it leaves the page.
 * - Session replay masks every input and the text of questions and answers.
 */
export interface AnalyticsConfig {
  key: string;
  host: string;
}

/** The six events, and the only properties each may carry. */
export interface EventProps {
  question_asked: { collections: number; follow_up: boolean };
  citation_opened: { n: number };
  source_selected: { n: number };
  feedback_given: { rating: "up" | "down" };
  document_uploaded: { files: number };
  scope_changed: { collections: number };
}

const ALLOWED: { [E in keyof EventProps]: readonly string[] } = {
  question_asked: ["collections", "follow_up"],
  citation_opened: ["n"],
  source_selected: ["n"],
  feedback_given: ["rating"],
  document_uploaded: ["files"],
  scope_changed: ["collections"],
};

interface Client {
  init(key: string, options: Record<string, unknown>): void;
  capture(event: string, props?: Record<string, unknown>): void;
  opt_out_capturing(): void;
  reset(resetDeviceId?: boolean): void;
}

let config: AnalyticsConfig | null = null;
let client: Client | null = null;
let starting: Promise<void> | null = null;
let listening = false;

export function configure(next: AnalyticsConfig | null): void {
  config = next;
  if (!listening) {
    listening = true;
    onChoiceChange(sync);
  }
  sync();
}

export function enabled(): boolean {
  return config !== null;
}

export function running(): boolean {
  return client !== null;
}

/** Start or stop to match the configuration and the person's choice. Safe to call any time. */
export function sync(): void {
  if (config && getChoice() === "granted") void start();
  else stop();
}

async function start(): Promise<void> {
  if (client || starting || !config) return;
  const { key, host } = config;
  starting = import("posthog-js")
    .then(({ default: posthog }) => {
      if (getChoice() !== "granted" || !config) return; // changed their mind while it loaded
      posthog.init(key, {
        api_host: host,
        autocapture: false, // would record what people click and type
        capture_pageview: "history_change",
        capture_pageleave: true,
        respect_dnt: true,
        persistence: "localStorage+cookie",
        cross_subdomain_cookie: false,
        secure_cookie: location.protocol === "https:",
        person_profiles: "identified_only", // no profile is built for anonymous visitors
        disable_surveys: true,
        // Session replay stays off whatever the PostHog project says: it would record emails, file and collection
        // names and admin pages. If it is ever wanted, all text is masked rather than a list of classes.
        disable_session_recording: true,
        session_recording: {
          maskAllInputs: true,
          maskTextSelector: "*",
        },
      });
      client = posthog as unknown as Client;
    })
    .catch(() => {
      client = null; // blocked by an extension or offline: the app works the same without it
    })
    .finally(() => {
      starting = null;
    });
  await starting;
}

function stop(): void {
  if (client) {
    try {
      client.opt_out_capturing();
      client.reset(true);
    } catch {
      /* already gone */
    }
    client = null;
  }
  forget();
  // The library can write its cookie once more while it winds down (a flush or a session timer), so clean up again.
  for (const delay of [300, 1500, 5000]) setTimeout(() => (client === null ? forget() : undefined), delay);
}

/** Remove everything the library stored: cookies and local storage entries that start with ph_. */
export function forget(): void {
  try {
    for (const part of document.cookie.split(";")) {
      const name = part.split("=")[0].trim();
      if (!name.startsWith("ph_")) continue;
      for (const domain of [location.hostname, `.${location.hostname}`, ""]) {
        document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/${domain ? `; domain=${domain}` : ""}`;
      }
    }
    for (const k of Object.keys(localStorage)) if (k.startsWith("ph_") || k.startsWith("__ph_")) localStorage.removeItem(k);
  } catch {
    /* storage unavailable */
  }
}

/** Record an event. Does nothing unless analytics is running, and drops any property that is not allowed. */
export function track<E extends keyof EventProps>(event: E, props: EventProps[E]): void {
  if (!client) return;
  const safe: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(props)) {
    const plain = typeof v === "number" || typeof v === "boolean" || (typeof v === "string" && v.length <= 8);
    if (ALLOWED[event].includes(k) && plain) safe[k] = v;
  }
  try {
    client.capture(event, safe);
  } catch {
    /* analytics must never break the page */
  }
}

/** For tests: forget the configuration and the running client. */
export function resetForTests(): void {
  config = null;
  client = null;
  starting = null;
}

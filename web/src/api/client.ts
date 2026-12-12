/** Fetch helpers: JSON, the CSRF header, and one place that hears "your session ended". */

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public code?: string,
    public detail?: Record<string, unknown>, // the server's structured detail, when it sent one
  ) {
    super(message);
  }
}

export const SESSION_ENDED = "Your session ended. Sign in again.";
const GENERIC = "Something went wrong. Try again.";

let csrf = "";
let onUnauthorized: (message: string) => void = () => {};

export function setCsrf(token: string): void {
  csrf = token;
}
export function csrfToken(): string {
  return csrf;
}
export function setUnauthorizedHandler(fn: (message: string) => void): void {
  onUnauthorized = fn;
}

/** The server's plain-English reason, whatever shape the error body has. */
export async function errorFrom(res: Response): Promise<ApiError> {
  let message = GENERIC;
  let code: string | undefined;
  let detail: Record<string, unknown> | undefined;
  try {
    const body = await res.json();
    const d = body?.detail;
    if (typeof d === "string") message = d;
    else if (d && typeof d.message === "string") {
      message = d.message;
      code = d.code;
      detail = d;
    } else if (Array.isArray(d) && d.length) message = "Check what you entered and try again.";
  } catch {
    /* not JSON */
  }
  if (res.status === 401) onUnauthorized(message);
  return new ApiError(res.status, message, code, detail);
}

export function jsonHeaders(): Record<string, string> {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  if (csrf) h["X-CSRF-Token"] = csrf;
  return h;
}

export async function api<T>(path: string, init: { method?: string; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method: init.method ?? "GET",
      headers: jsonHeaders(),
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal: init.signal,
      credentials: "same-origin",
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (!res.ok) throw await errorFrom(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

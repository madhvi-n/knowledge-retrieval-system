import { ApiError, errorFrom, jsonHeaders } from "./client";
import type { AskEvent } from "./types";

/** Turns arbitrary chunks of text into complete JSON lines. */
export class NdjsonParser {
  private buffer = "";

  push(chunk: string): AskEvent[] {
    this.buffer += chunk;
    const lines = this.buffer.split("\n");
    this.buffer = lines.pop() ?? "";
    return lines.filter((l) => l.trim()).map((l) => JSON.parse(l) as AskEvent);
  }

  finish(): AskEvent[] {
    const rest = this.buffer.trim();
    this.buffer = "";
    return rest ? [JSON.parse(rest) as AskEvent] : [];
  }
}

export interface AskBody {
  question: string;
  conversation_id?: string;
  collection_ids?: string[];
  regenerate?: boolean;
}

/** Sends a question and calls `onEvent` for each event as it arrives. Rejects with ApiError before the stream starts. */
export async function streamAsk(body: AskBody, signal: AbortSignal, onEvent: (e: AskEvent) => void): Promise<void> {
  let res: Response;
  try {
    res = await fetch("/api/ask", {
      method: "POST",
      headers: jsonHeaders(),
      body: JSON.stringify(body),
      signal,
      credentials: "same-origin",
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (!res.ok) throw await errorFrom(res);
  if (!res.body) throw new ApiError(0, "The answer could not be shown. Try again.");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new NdjsonParser();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const e of parser.push(decoder.decode(value, { stream: true }))) onEvent(e);
  }
  for (const e of parser.finish()) onEvent(e);
}

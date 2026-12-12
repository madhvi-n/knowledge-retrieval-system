import { afterEach, describe, expect, test, vi } from "vitest";

import { ApiError, setCsrf } from "./client";
import { NdjsonParser, streamAsk } from "./stream";
import type { AskEvent } from "./types";

describe("NdjsonParser", () => {
  test("lines split across chunks are put back together", () => {
    const p = new NdjsonParser();
    expect(p.push('{"event":"stage","stage":"merg')).toEqual([]);
    expect(p.push('ing"}\n{"event":"delta","text":"Hi"}\n{"ev')).toEqual([
      { event: "stage", stage: "merging" },
      { event: "delta", text: "Hi" },
    ]);
    expect(p.push('ent":"delta","text":"!"}\n')).toEqual([{ event: "delta", text: "!" }]);
    expect(p.finish()).toEqual([]);
  });

  test("a last line without a newline is kept, blank lines are ignored", () => {
    const p = new NdjsonParser();
    expect(p.push('\n\n{"event":"delta","text":"a"}')).toEqual([]);
    expect(p.finish()).toEqual([{ event: "delta", text: "a" }]);
  });

  test("text with a newline inside a JSON string survives", () => {
    const p = new NdjsonParser();
    expect(p.push('{"event":"delta","text":"one\\ntwo"}\n')).toEqual([{ event: "delta", text: "one\ntwo" }]);
  });
});

describe("streamAsk", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(chunks: string[], status = 200) {
    const enc = new TextEncoder();
    const body = new ReadableStream({ start(c) { chunks.forEach((x) => c.enqueue(enc.encode(x))); c.close(); } });
    const fn = vi.fn().mockResolvedValue(status === 200 ? new Response(body, { status }) : new Response(JSON.stringify({ detail: "Not found." }), { status }));
    vi.stubGlobal("fetch", fn);
    return fn;
  }

  test("events arrive in order and the CSRF token is sent", async () => {
    setCsrf("tok");
    const fn = stubFetch(['{"event":"stage","stage":"writing"}\n{"event":"delta"', ',"text":"Hi"}\n']);
    const seen: AskEvent[] = [];
    await streamAsk({ question: "q" }, new AbortController().signal, (e) => seen.push(e));
    expect(seen).toEqual([{ event: "stage", stage: "writing" }, { event: "delta", text: "Hi" }]);
    expect(fn.mock.calls[0][1].headers["X-CSRF-Token"]).toBe("tok");
    expect(JSON.parse(fn.mock.calls[0][1].body)).toEqual({ question: "q" });
  });

  test("a refused request is an ApiError with the server's words", async () => {
    stubFetch([], 404);
    await expect(streamAsk({ question: "q" }, new AbortController().signal, () => {})).rejects.toMatchObject({ status: 404, message: "Not found." });
  });

  test("no connection gives a plain message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = await streamAsk({ question: "q" }, new AbortController().signal, () => {}).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe("Can't reach the server. Check your connection and try again.");
  });
});

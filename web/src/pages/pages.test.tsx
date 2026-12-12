import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import { formatSize, formatWhen, typeLabel } from "../format";
import { mutedParts, PassageText } from "./documents/DocumentDetail";
import { passwordChecks } from "./SetPassword";
import { hint } from "./settings/Settings";

describe("mutedParts", () => {
  test("splits a passage around the text that repeats the previous one", () => {
    expect(mutedParts("Repeated bit. New text here.", [[0, 13]])).toEqual([
      { text: "Repeated bit.", muted: true },
      { text: " New text here.", muted: false },
    ]);
  });
  test("no ranges means one normal piece; empty text means none", () => {
    expect(mutedParts("Plain text.", [])).toEqual([{ text: "Plain text.", muted: false }]);
    expect(mutedParts("", [])).toEqual([]);
  });
  test("several ranges, in any order", () => {
    expect(mutedParts("aaa bbb ccc", [[8, 11], [0, 3]]).map((p) => [p.text, p.muted])).toEqual([["aaa", true], [" bbb ", false], ["ccc", true]]);
  });
  test("a passage that is not available says so", () => {
    render(<PassageText p={{ id: "p", ordinal: 0, page: 1, heading_path: null, token_count: 1, text: null, muted: [] }} />);
    expect(screen.getByText("This passage isn't available.")).toBeTruthy();
  });
});

describe("settings hints", () => {
  test("default and allowed range in plain words", () => {
    expect(hint({ name: "chunk_size", default: 512, min: 128, max: 2048, needs_reindex: true })).toBe("Default 512 · allowed 128 to 2,048");
    expect(hint({ name: "rerank", default: true, needs_reindex: false })).toBe("Default on");
    expect(hint({ name: "answer_cache_seconds", default: 3600, choices: [0, 900, 3600, 86400], needs_reindex: false })).toBe("Default 1 hour");
    expect(hint({ name: "answer_model", default: "gemini-3.5-flash-lite", needs_reindex: false })).toBe("Default gemini-3.5-flash-lite");
  });
});

describe("formatting", () => {
  const now = new Date(2026, 5, 15, 15, 0);
  test("sizes", () => {
    expect([formatSize(null), formatSize(900), formatSize(2048), formatSize(5 * 1024 * 1024)]).toEqual(["–", "900 B", "2 KB", "5.0 MB"]);
  });
  test("file types", () => {
    expect(typeLabel("application/pdf")).toBe("PDF");
    expect(typeLabel("text/markdown")).toBe("Markdown");
    expect(typeLabel(null)).toBe("File");
    expect(typeLabel("application/x-unknown")).toBe("File");
  });
  test("when", () => {
    expect(formatWhen(new Date(2026, 5, 15, 9, 30).toISOString(), now)).toMatch(/^Today, /);
    expect(formatWhen(new Date(2026, 5, 14, 9, 30).toISOString(), now)).toMatch(/^Yesterday, /);
    expect(formatWhen(new Date(2026, 4, 1).toISOString(), now)).toMatch(/1/);
  });
});

describe("password rules shown while typing", () => {
  test("length and common passwords", () => {
    expect(passwordChecks("").map((c) => c.ok)).toEqual([false, false]);
    expect(passwordChecks("short").map((c) => c.ok)).toEqual([false, true]);
    expect(passwordChecks("password12345").map((c) => c.ok)).toEqual([true, false]);
    expect(passwordChecks("a long enough new password").map((c) => c.ok)).toEqual([true, true]);
  });
});

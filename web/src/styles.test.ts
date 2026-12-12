import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";

const css = readFileSync("src/styles.css", "utf8");

function tokens(block: string): Record<string, string> {
  return Object.fromEntries([...block.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
}
const light = tokens(/:root \{([^}]*)\}/.exec(css)![1]);
const dark = tokens(/:root\[data-theme="dark"\] \{([^}]*)\}/.exec(css)![1]);
const systemDark = tokens(/:root:not\(\[data-theme="light"\]\) \{([^}]*)\}/.exec(css)![1]);

function luminance(hex: string): number {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// Every text colour on every surface it can sit on.
const TEXT_ON: [string, string[]][] = [
  ["ink", ["bg", "sheet", "panel", "field", "bubble", "acc-tint", "acc-hl"]],
  ["ink-body", ["bg", "sheet", "panel", "field", "bubble"]],
  ["ink-2", ["bg", "sheet", "panel", "field", "bubble", "acc-tint"]],
  ["ink-3", ["bg", "sheet", "panel", "field", "bubble"]],
  ["acc", ["bg", "sheet", "panel", "field", "acc-tint"]],
  ["on-acc", ["acc", "acc-hover"]],
  ["err", ["sheet", "panel", "err-bg"]],
  ["warn-ink", ["warn-bg"]],
];

describe.each([["light", light], ["dark", dark], ["dark (system)", systemDark]])("%s theme", (_name, t) => {
  test("defines every token the light theme does", () => {
    expect(Object.keys(t).sort()).toEqual(Object.keys(light).sort());
  });
  test.each(TEXT_ON.flatMap(([fg, bgs]) => bgs.map((bg) => [fg, bg])))("%s on %s reaches 4.5:1", (fg, bg) => {
    expect(contrast(t[fg], t[bg])).toBeGreaterThanOrEqual(4.5);
  });
});

test("the manual dark theme and the system dark theme use the same colours", () => {
  expect(systemDark).toEqual(dark);
});

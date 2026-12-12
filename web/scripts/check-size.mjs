// The first load (the entry script, not the routes loaded later) must stay under 250 KB gzipped.
import { readdirSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

const LIMIT = 250 * 1024;
const html = readFileSync("dist/index.html", "utf8");
const entries = [...html.matchAll(/<script[^>]+src="\/(assets\/[^"]+\.js)"/g)].map((m) => m[1]);
const preloads = [...html.matchAll(/<link[^>]+rel="modulepreload"[^>]+href="\/(assets\/[^"]+\.js)"/g)].map((m) => m[1]);
const files = [...new Set([...entries, ...preloads])];
if (files.length === 0) throw new Error("no entry script found in dist/index.html");
const total = files.reduce((sum, f) => sum + gzipSync(readFileSync(`dist/${f}`)).length, 0);
const lazy = readdirSync("dist/assets").filter((f) => f.endsWith(".js")).length - files.length;
console.log(`First load: ${(total / 1024).toFixed(1)} KB gzipped across ${files.length} file(s); ${lazy} more load on demand.`);
if (total > LIMIT) {
  console.error(`Over the ${LIMIT / 1024} KB budget.`);
  process.exit(1);
}

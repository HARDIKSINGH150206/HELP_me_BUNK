// Bundle budget (SRS PERF-05): the JS a first visit loads, gzipped, must stay
// under 200 KB. First-load JS is what dist/index.html references: module
// scripts and modulepreload links. Lazy-loaded chunks don't count.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

export const BUDGET_BYTES = 200 * 1024;

/**
 * Paths of the JS files index.html loads up front, relative to dist/.
 * @param {string} html
 * @returns {string[]}
 */
export function firstLoadScripts(html) {
  /** @type {Set<string>} */
  const paths = new Set();
  const patterns = [
    /<script\b[^>]*\bsrc="([^"]+\.js)"/g,
    /<link\b[^>]*\brel="modulepreload"[^>]*\bhref="([^"]+\.js)"/g,
  ];
  for (const pattern of patterns) {
    for (const [, path] of html.matchAll(pattern)) paths.add(path);
  }
  return [...paths].map((p) => p.replace(/^\//, ""));
}

/**
 * Gzipped size of each first-load script and the total.
 * @param {string} distDir
 * @returns {{ files: { path: string, gzipBytes: number }[], totalBytes: number }}
 */
export function measure(distDir) {
  const html = readFileSync(join(distDir, "index.html"), "utf8");
  const files = firstLoadScripts(html).map((path) => ({
    path,
    gzipBytes: gzipSync(readFileSync(join(distDir, path)), { level: 9 }).length,
  }));
  return { files, totalBytes: files.reduce((sum, f) => sum + f.gzipBytes, 0) };
}

function main() {
  const distDir = fileURLToPath(new URL("../dist", import.meta.url));
  const { files, totalBytes } = measure(distDir);
  if (files.length === 0) {
    console.error("bundle budget: no scripts found in dist/index.html; run `pnpm build` first");
    process.exit(1);
  }
  const kb = (/** @type {number} */ bytes) => `${(bytes / 1024).toFixed(1)} KB`;
  for (const f of files) console.log(`  ${f.path}  ${kb(f.gzipBytes)} gzip`);
  console.log(`bundle budget: ${kb(totalBytes)} of ${kb(BUDGET_BYTES)} first-load JS (gzip)`);
  if (totalBytes > BUDGET_BYTES) {
    console.error("bundle budget exceeded (SRS PERF-05)");
    process.exit(1);
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) main();

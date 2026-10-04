// @vitest-environment node
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { BUDGET_BYTES, firstLoadScripts, measure } from "../scripts/check-bundle-size.mjs";

// SRS PERF-05: first-load JS under 200 KB gzipped.
describe("bundle budget", () => {
  it("counts module scripts and modulepreload links, not stylesheets", () => {
    const html = `
      <script type="module" crossorigin src="/assets/index-a.js"></script>
      <link rel="modulepreload" crossorigin href="/assets/vendor-b.js">
      <link rel="stylesheet" href="/assets/index-c.css">`;
    expect(firstLoadScripts(html)).toEqual(["assets/index-a.js", "assets/vendor-b.js"]);
  });

  it("sums the gzipped size of every first-load script", () => {
    const dist = mkdtempSync(join(tmpdir(), "dist-"));
    mkdirSync(join(dist, "assets"));
    writeFileSync(join(dist, "index.html"), '<script type="module" src="/assets/a.js"></script>');
    writeFileSync(join(dist, "assets", "a.js"), "x".repeat(10_000));
    const { files, totalBytes } = measure(dist);
    expect(files).toHaveLength(1);
    expect(totalBytes).toBeGreaterThan(0);
    expect(totalBytes).toBeLessThan(10_000); // gzipped, not raw
  });

  it("uses the 200 KB budget", () => {
    expect(BUDGET_BYTES).toBe(200 * 1024);
  });
});

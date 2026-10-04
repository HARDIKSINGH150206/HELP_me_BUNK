// @vitest-environment node
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

// UI-UX §11.2: every colour token, with its light and dark value.
const TOKENS: Record<string, [string, string]> = {
  "--color-bg": ["#f8fafc", "#0b1220"],
  "--color-surface": ["#ffffff", "#111a2e"],
  "--color-border": ["#e2e8f0", "#1f2a44"],
  "--color-text": ["#0f172a", "#e2e8f0"],
  "--color-text-muted": ["#475569", "#94a3b8"],
  "--color-primary": ["#4f46e5", "#818cf8"],
  "--color-on-primary": ["#ffffff", "#0b1220"],
  "--color-ok": ["#15803d", "#4ade80"],
  "--color-ok-bg": ["#dcfce7", "#0f2e1c"],
  "--color-edge": ["#b45309", "#fbbf24"],
  "--color-edge-bg": ["#fef3c7", "#33260a"],
  "--color-below": ["#b91c1c", "#f87171"],
  "--color-below-bg": ["#fee2e2", "#3a1414"],
  "--color-focus": ["#4f46e5", "#a5b4fc"],
};

const css = readFileSync(new URL("../src/styles.css", import.meta.url), "utf8").toLowerCase();

function block(startMarker: string): string {
  const start = css.indexOf(startMarker);
  expect(start, `${startMarker} block`).toBeGreaterThanOrEqual(0);
  return css.slice(start, css.indexOf("}", start));
}

describe("design tokens (UI-UX §11.2)", () => {
  const light = block("@theme static");
  const systemDark = block(':root:not([data-theme="light"])');
  const forcedDark = block(':root[data-theme="dark"]');

  it.each(Object.entries(TOKENS))("%s has its light and dark values", (name, [l, d]) => {
    expect(light).toContain(`${name}: ${l};`);
    expect(systemDark).toContain(`${name}: ${d};`);
    expect(forcedDark).toContain(`${name}: ${d};`);
  });
});

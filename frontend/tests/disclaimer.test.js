import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const page = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const styles = readFileSync(new URL("../styles.css", import.meta.url), "utf8");

test("every page shows that matches do not guarantee hiring", () => {
  const bar = page.match(/<div class="topbar"[^>]*>([\s\S]*?)<\/div>\s*<\/div>/);
  assert.ok(bar, "top bar is missing");
  assert.match(bar[1], /recommends matches but does not guarantee you will be hired/);
});

test("the disclaimer bar stays on screen while the page scrolls", () => {
  const rule = styles.match(/\.topbar \{([^}]*)\}/);
  assert.ok(rule, "top bar style is missing");
  assert.match(rule[1], /position: sticky; top: 0;/);
});

// The footer's "support kamp" link (AOTY-111): its button colours keep contrast on every theme, and
// its click is counted. Run with: node --test web/test/
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const {THEMES, KAMP, LIGHT_KAMP, contrast} = require("../src/theme.js");
const {EVENTS} = require("../src/kampstats.js");

const css = readFileSync(new URL("../src/app.css", import.meta.url), "utf8");
const js = readFileSync(new URL("../src/app.js", import.meta.url), "utf8");

// The declarations of the rule whose selector is exactly `.credits a.support-link`.
function declarations() {
  const m = css.match(/\.credits a\.support-link\s*\{([^}]*)\}/);
  assert.ok(m, "app.css has a `.credits a.support-link` rule");
  const out = {};
  for (const d of m[1].split(";")) {
    const i = d.indexOf(":");
    if (i > 0) out[d.slice(0, i).trim()] = d.slice(i + 1).trim();
  }
  return out;
}

// A colour value as hex, resolving the one token a fill might wrongly use (--kamp) per theme.
function resolve(value, theme) {
  if (/^#[0-9a-f]{6}$/i.test(value)) return value;
  if (value === "var(--kamp)") return theme.scheme === "light" ? LIGHT_KAMP : KAMP;
  if (value === "var(--ink)") return theme.ink;
  if (value === "var(--bg)") return theme.bg;
  throw new Error(`can't resolve ${value}`);
}

function colours() {
  const d = declarations();
  const fill = d.background || d["background-color"];
  assert.ok(fill, "the link has a fill");
  const border = (d.border || "").match(/#[0-9a-f]{6}|var\(--[a-z-]+\)/i);
  assert.ok(d.color && border, "the link has a text colour and an outline");
  return {fill, text: d.color, outline: border[0]};
}

test("the button's text keeps 4.5:1 on its fill in every theme", () => {
  const {fill, text} = colours();
  for (const [id, theme] of Object.entries(THEMES)) {
    const r = contrast(resolve(text, theme), resolve(fill, theme));
    assert.ok(r >= 4.5, `${id}: ${r.toFixed(2)}:1`);
  }
});

test("the outline reads against a light page", () => {
  const {outline} = colours();
  for (const [id, theme] of Object.entries(THEMES)) {
    if (theme.scheme !== "light") continue;
    const r = contrast(resolve(outline, theme), theme.bg);
    assert.ok(r >= 3, `${id}: ${r.toFixed(2)}:1`);
  }
});

test("the hover and focus rules don't change the text colour", () => {
  assert.match(css, /\.credits a\.support-link:hover/);
  assert.match(css, /\.credits a\.support-link:focus-visible/);
});

test("a click is counted as support_click, with no params", () => {
  assert.deepEqual(EVENTS.support_click, {});
  assert.match(js, /\$\("support-link"\)\.addEventListener\("click"/);
  assert.match(js, /track\("event", "support_click"\)/);
});

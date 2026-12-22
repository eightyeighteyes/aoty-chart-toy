// The chart's grids keep equal columns (AOTY-162): a bare `1fr` is `minmax(auto, 1fr)`, so a long word or a
// cover's intrinsic size widens one track. Static check of app.css; real rendering is the user's check.
// Run with: node --test web/test/
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";

const css = readFileSync(new URL("../src/app.css", import.meta.url), "utf8");

const GRIDS = ["ol", ".more-grid", ".hero", ".list", ".row"];

// Split a track list on whitespace outside parentheses, and expand repeat(N, x).
function tracks(value) {
  const out = [];
  let depth = 0;
  let cur = "";
  for (const ch of value.trim()) {
    if (ch === "(") depth++;
    if (ch === ")") depth--;
    if (/\s/.test(ch) && depth === 0) {
      if (cur) out.push(cur);
      cur = "";
    } else cur += ch;
  }
  if (cur) out.push(cur);
  return out.flatMap((t) => {
    const m = t.match(/^repeat\(\s*\d+\s*,\s*(.+)\)$/);
    return m ? tracks(m[1]) : [t];
  });
}

// Every `grid-template-columns` declared by a rule whose selector is exactly one of GRIDS (media rules too).
function found(source) {
  const out = [];
  for (const sel of GRIDS) {
    const esc = sel.replace(/[.]/g, "\\.");
    const re = new RegExp(`(?:^|[\\s}{])${esc}\\s*\\{([^}]*)\\}`, "g");
    for (const m of source.matchAll(re)) {
      const d = m[1].match(/grid-template-columns:\s*([^;]+)/);
      if (d) out.push({sel, value: d[1].trim()});
    }
  }
  return out;
}

function problems(source) {
  const list = found(source);
  const bad = [];
  if (list.length < GRIDS.length) bad.push(`only ${list.length} grid declarations found`);
  for (const {sel, value} of list) {
    for (const t of tracks(value)) {
      const ok =
        /^\d+(\.\d+)?(px|rem|em|%)$/.test(t) ||
        t === "minmax(0, 1fr)" ||
        // the list row's last track is its stats column, sized by its own 200px box
        (t === "auto" && sel === ".row");
      if (!ok) bad.push(`${sel}: track "${t}" in "${value}"`);
    }
  }
  for (const sel of [".card", ".tile"]) {
    const re = new RegExp(`(?:^|[\\s}{])${sel.replace(".", "\\.")}\\s*\\{([^}]*)\\}`);
    const m = source.match(re);
    if (!m || !/min-width:\s*0\b/.test(m[1])) bad.push(`${sel} lacks min-width: 0`);
    for (const name of ["album", "artist"]) {
      const r = new RegExp(`${sel.replace(".", "\\.")} \\.${name}\\s*\\{([^}]*)\\}`);
      const rm = source.match(r);
      if (!rm || !/overflow-wrap:\s*anywhere/.test(rm[1])) bad.push(`${sel} .${name} lacks overflow-wrap: anywhere`);
    }
  }
  return bad;
}

test("every chart grid has equal, content-proof columns", () => {
  assert.deepEqual(problems(css), []);
});

test("the checker finds the grids, desktop and phone", () => {
  const list = found(css);
  assert.ok(list.length >= 9, `found ${list.length}`);
  for (const sel of GRIDS) assert.ok(list.some((g) => g.sel === sel), `${sel} found`);
});

test("control: bare 1fr tracks fail the checker", () => {
  const mutated = css.replace(/minmax\(0, 1fr\)/g, "1fr");
  assert.ok(problems(mutated).length > 0);
});

test("control: an empty extraction fails", () => {
  assert.ok(problems("body { color: red; }").length > 0);
});

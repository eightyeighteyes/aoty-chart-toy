// The year rules (web/src/year.js, AOTY-116). Run with: node --test web/test/
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const year = require("../src/year.js");

const at = (y, mo = 1, d = 1, h = 0, mi = 0) => Date.UTC(y, mo - 1, d, h, mi);

test("current and default years on both sides of Jan 1 and of the Feb 1 cutoff, in UTC", () => {
  const cases = [
    [at(2026, 12, 31, 23, 59), 2026, 2026],
    [at(2027, 1, 1), 2027, 2026],
    [at(2027, 1, 15), 2027, 2026],
    [at(2027, 1, 31, 23, 59), 2027, 2026],
    [at(2027, 2, 1), 2027, 2027],
    [at(2027, 2, 2), 2027, 2027],
  ];
  for (const [now, current, def] of cases) {
    assert.equal(year.currentYear(now), current, new Date(now).toISOString());
    assert.equal(year.defaultYear(now), def, new Date(now).toISOString());
  }
});

test("the intro names the default year: 2026 on 2027-01-15, 2027 on 2027-02-02", () => {
  assert.equal(year.introYear(at(2027, 1, 15)), 2026);
  assert.equal(year.introYear(at(2027, 2, 2)), 2027);
  assert.equal(year.introYear(at(2026, 12, 31, 23, 59)), 2026);  // the control: 2027 isn't here yet
});

test("the picker runs from the page's earliest year, else 1877, to the current UTC year", () => {
  assert.deepEqual(year.pickerRange(at(2027, 1, 15), 1967), [1967, 2027]);
  assert.deepEqual(year.pickerRange(at(2027, 2, 2), undefined), [1877, 2027]);
  assert.deepEqual(year.pickerRange(at(2026, 12, 31, 23, 59), null), [1877, 2026]);
  for (const bad of [1066, 3000, "1967", 1967.5, NaN]) {
    assert.deepEqual(year.pickerRange(at(2027, 1, 15), bad), [1877, 2027], String(bad));
  }
});

test("valid years: integers from 1877 to now", () => {
  const now = at(2027, 1, 15);
  assert.ok(year.validYear(1877, now) && year.validYear(2027, now));
  for (const bad of [1876, 2028, "2020", 2020.5, null]) assert.equal(year.validYear(bad, now), false, String(bad));
});

test("the page's clock is Date.now() unless serve_shell's aoty-now meta names a day", () => {
  const doc = (content) => ({querySelector: (sel) => sel === 'meta[name="aoty-now"]' && content !== null
    ? {content} : null});
  assert.equal(year.now(doc("2027-02-02T12:00:00Z")), at(2027, 2, 2, 12));
  const before = Date.now();
  const got = year.now(doc(null));
  assert.ok(got >= before && got <= Date.now());
  const junk = year.now(doc("not a date"));
  assert.ok(Math.abs(junk - Date.now()) < 1000);
});

// ---- routes (AOTY-118) ----

test("user routes: a year and a window, or a rewrite to the default year", () => {
  const jan = at(2027, 1, 15), feb = at(2027, 2, 2);
  const r = (rest, now = jan) => year.parseRoute(rest, now);
  assert.deepEqual(r("user/alice"), {kind: "user", name: "alice", year: 2026, all: false, rewrite: true});
  assert.deepEqual(r("user/alice", feb), {kind: "user", name: "alice", year: 2027, all: false, rewrite: true});
  assert.deepEqual(r("user/alice/2020"), {kind: "user", name: "alice", year: 2020, all: false, rewrite: false});
  assert.deepEqual(r("user/alice/2020/all"), {kind: "user", name: "alice", year: 2020, all: true, rewrite: false});
  assert.deepEqual(r("user/alice/2027/all"), {kind: "user", name: "alice", year: 2027, all: false, rewrite: true});
  assert.deepEqual(r("user/alice/2002"), {kind: "user", name: "alice", year: 2002, all: false, rewrite: false});
  for (const junk of ["user/alice/abc", "user/alice/1876", "user/alice/2028", "user/alice/20200",
                      "user/alice/2020/some"]) {
    const got = r(junk);
    assert.equal(got.rewrite, true, junk);
    if (!junk.endsWith("some")) assert.equal(got.year, 2026, junk);
  }
  assert.equal(r("user/AliCe/2020/").name, "AliCe");
  assert.deepEqual(r("intro"), {kind: "other"});
  assert.deepEqual(r(""), {kind: "other"});
});

test("group routes keep their year and window (AOTY-122)", () => {
  const jan = at(2027, 1, 15);
  assert.deepEqual(year.parseRoute("group/full-house", jan),
                   {kind: "group", slug: "full-house", year: 2026, all: false, rewrite: true});
  assert.deepEqual(year.parseRoute("group/full-house/2026", jan),
                   {kind: "group", slug: "full-house", year: 2026, all: false, rewrite: false});
  assert.deepEqual(year.parseRoute("group/full-house/2020/all", jan),
                   {kind: "group", slug: "full-house", year: 2020, all: true, rewrite: false});
  assert.equal(year.parseRoute("group/full-house/1700", jan).rewrite, true);
});

test("a year before anyone scrobbled has only its since-release window (AOTY-159)", () => {
  const dec = at(2026, 12, 18);
  assert.equal(year.FIRST_SCROBBLE_YEAR, 2002);
  for (const [kind, id] of [["user", "alice"], ["group", "full-house"]]) {
    const key = kind === "user" ? "name" : "slug";
    // listened, before 2002: rewritten to since release, for both kinds, whatever the year
    for (const y of [1877, 1950, 1985, 2001]) {
      assert.deepEqual(year.parseRoute(`${kind}/${id}/${y}`, dec), {kind, [key]: id, year: y, all: true, rewrite: true}, `${kind} ${y}`);
      // the rewritten address is a fixed point: it never rewrites again
      assert.deepEqual(year.parseRoute(`${kind}/${id}/${y}/all`, dec), {kind, [key]: id, year: y, all: true, rewrite: false}, `${kind} ${y}/all`);
    }
    // 2002 itself is as it was
    assert.deepEqual(year.parseRoute(`${kind}/${id}/2002`, dec), {kind, [key]: id, year: 2002, all: false, rewrite: false});
    // the rewrite round-trips through routePath
    const got = year.parseRoute(`${kind}/${id}/1985`, dec);
    assert.equal(year.parseRoute(year.routePath(got), dec).rewrite, false);
  }
  // a year before FIRST_YEAR is junk, not early: it still means the default year
  assert.equal(year.parseRoute("user/alice/1876", dec).year, 2026);
  // the query that rides a group's path isn't part of the route, so ?user= survives (app.js appends it)
});

test("routePath builds the canonical path", () => {
  assert.equal(year.routePath({kind: "user", name: "AliCe", year: 2020, all: true}), "user/AliCe/2020/all");
  assert.equal(year.routePath({kind: "group", slug: "full-house", year: 2026, all: false}), "group/full-house/2026");
});

// ---- the year picker (AOTY-120) ----

test("the picker lists decades newest first, and opens on the current pick's", () => {
  const p = year.pickerYears([1967, 2026], 2020);
  assert.deepEqual(p.decades, [2020, 2010, 2000, 1990, 1980, 1970, 1960]);
  assert.deepEqual(p.years[2020], [2026, 2025, 2024, 2023, 2022, 2021, 2020]);
  assert.deepEqual(p.years[1960], [1969, 1968, 1967]);
  assert.equal(p.open, 2020);
  assert.equal(year.pickerYears([1877, 2026], 2026).decades.length, 16);  // 1870s..2020s, ~150 years
  assert.deepEqual(year.pickerYears([2023, 2026], 2026).decades, [2020]);  // one decade: no decade row needed
});

test("a shared link older than the floor still shows its year", () => {
  const p = year.pickerYears([1990, 2026], 1975);
  assert.ok(p.years[1970].includes(1975) && p.open === 1970);
});

test("the window switch shows for past years only (the positive control: the current year hides it)", () => {
  const dec = at(2026, 12, 18), jan = at(2027, 1, 15);
  assert.equal(year.showsWindow(2026, dec), false);
  assert.equal(year.showsWindow(2020, dec), true);
  assert.equal(year.showsWindow(2026, jan), true);  // January: last year is past, so the default page shows it
});

test("a pick keeps a past window, drops the current year's, and opens before signup on since release", () => {
  const dec = at(2026, 12, 18);
  assert.equal(year.pickPath("AliCe", 2020, true, dec), "user/AliCe/2020/all");
  assert.equal(year.pickPath("AliCe", 2020, false, dec), "user/AliCe/2020");
  assert.equal(year.pickPath("AliCe", 2026, true, dec), "user/AliCe/2026");
  // a group's (AOTY-122): no registration to force since release
  assert.equal(year.pickPath("full-house", 2020, true, dec, undefined, "group"), "group/full-house/2020/all");
  assert.equal(year.pickPath("full-house", 2012, false, dec, 2015, "group"), "group/full-house/2012");
  assert.equal(year.pickPath("AliCe", 2008, false, dec, 2011), "user/AliCe/2008/all");
  // before anyone scrobbled (AOTY-159): since release only, whatever the page's window, users and groups
  assert.equal(year.pickPath("AliCe", 1985, false, dec), "user/AliCe/1985/all");
  assert.equal(year.pickPath("full-house", 1999, false, dec, undefined, "group"), "group/full-house/1999/all");
  assert.equal(year.pickPath("full-house", 2001, true, dec, undefined, "group"), "group/full-house/2001/all");
  assert.equal(year.pickPath("full-house", 2002, false, dec, undefined, "group"), "group/full-house/2002");
});

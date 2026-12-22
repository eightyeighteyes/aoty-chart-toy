// The year rules (AOTY-116): a copy of lambdas/common/config.py's, in UTC like Last.fm's chart weeks,
// so the page and the api always agree (a viewer in UTC+10 on their local Jan 1 is never offered a
// year the api would refuse). tests/test_year.py keeps the constants equal; web/test/year.test.mjs
// checks the rules at the edges. No DOM here. A classic script: it sets globalThis.aotyYear before
// app.js runs.
(function (root) {
  "use strict";

  const FIRST_YEAR = 1877;  // the phonograph: the floor when a page's earliest year isn't known
  // Last.fm began scrobbling in 2002 (AOTY-159): a year before it, listened (plays in that year) can only be
  // empty for anyone, so those years open on since release. Page-only: nothing in the api reads it.
  const FIRST_SCROBBLE_YEAR = 2002;
  const DEFAULT_YEAR_GRACE = [2, 1];  // [month, day] the default year turns over, 00:00 UTC

  function currentYear(nowMs) {
    return new Date(nowMs).getUTCFullYear();
  }

  // The year a page opens on: last year until Feb 1 00:00 UTC, then this year. In January people
  // share their year-end chart, and the new year has almost no plays.
  function defaultYear(nowMs) {
    const y = currentYear(nowMs);
    const [month, day] = DEFAULT_YEAR_GRACE;
    return nowMs < Date.UTC(y, month - 1, day) ? y - 1 : y;
  }

  function validYear(year, nowMs) {
    return Number.isInteger(year) && year >= FIRST_YEAR && year <= currentYear(nowMs);
  }

  // The year picker's range (AOTY-120 draws it): [floor, latest]. The floor is the page's
  // earliest_year (the earliest release year among its dated albums) when it's a sane year, else
  // FIRST_YEAR; the latest is the current UTC year.
  function pickerRange(nowMs, earliest) {
    const floor = validYear(earliest, nowMs) ? earliest : FIRST_YEAR;
    return [floor, currentYear(nowMs)];
  }

  // The intro headline's year: "your <year> in records" names the year a page opens on.
  function introYear(nowMs) {
    return defaultYear(nowMs);
  }

  // The page's clock: Date.now(), unless tools/serve_shell.py --now set <meta name="aoty-now">
  // (an ISO date) to preview another day. build_shell never writes that meta.
  function now(doc) {
    const meta = doc && doc.querySelector ? doc.querySelector('meta[name="aoty-now"]') : null;
    const fake = meta ? Date.parse(meta.content) : NaN;
    return Number.isFinite(fake) ? fake : Date.now();
  }

  // ---- routes (AOTY-118) ----
  //
  // A page's path after the base: user/<name>/<year> (listened that year) or user/<name>/<year>/all
  // (since release); group/<slug>/<year>[/all] likewise (AOTY-122). parseRoute gives {kind: "user" | "group" | "other", name | slug, year, all, rewrite}:
  // rewrite is true when the address isn't the canonical one, which routePath builds. A bare page, a
  // year that isn't a year from FIRST_YEAR to now, or extra segments all mean the default year; the
  // current year has one window, so its /all is the listened chart, and a year before
  // FIRST_SCROBBLE_YEAR has only the since-release one (its listened path rewrites to /all, which is a
  // fixed point, so a rewritten address never rewrites again).
  const ROUTE_RE = /^(user|group)\/([^/]+)(?:\/([^/]*))?(?:\/([^/]*))?\/?$/;

  function parseRoute(rest, nowMs) {
    const m = String(rest || "").match(ROUTE_RE);
    if (!m) return {kind: "other"};
    const [, kind, raw, yearSeg, allSeg] = m;
    let name;
    try { name = decodeURIComponent(raw); } catch (_) { name = ""; }
    const def = defaultYear(nowMs);
    let year = /^\d{4}$/.test(yearSeg || "") ? Number(yearSeg) : NaN;
    let rewrite = false;
    if (!validYear(year, nowMs)) { year = def; rewrite = true; }
    let all = allSeg === "all";
    if (allSeg !== undefined && allSeg !== "all" && allSeg !== "") rewrite = true;
    if (all && year >= currentYear(nowMs)) { all = false; rewrite = true; }
    if (!all && year < FIRST_SCROBBLE_YEAR) { all = true; rewrite = true; }
    const key = kind === "user" ? "name" : "slug";
    return {kind, [key]: name, year, all, rewrite};
  }

  function routePath(route) {
    const id = route.kind === "user" ? route.name : route.slug;
    return `${route.kind}/${encodeURIComponent(id)}/${route.year}${route.all ? "/all" : ""}`;
  }

  // ---- the year picker (AOTY-120) ----

  // The picker's decades and years: {decades: [newest first], years: {decade: [newest first]}, open: the
  // decade the current pick is in}. The range is pickerRange's, extended down to the current pick when
  // a shared link opened an older year than the floor.
  function pickerYears(range, current) {
    const [floor, latest] = range;
    const low = Math.min(floor, current);
    const decades = [], years = {};
    for (let y = latest; y >= low; y--) {
      const d = y - (y % 10);
      if (!years[d]) { years[d] = []; decades.push(d); }
      years[d].push(y);
    }
    return {decades, years, open: current - (current % 10)};
  }

  // The window switch shows only for a past year: the current year's two windows are the same chart.
  function showsWindow(year, nowMs) {
    return year < currentYear(nowMs);
  }

  // The path a pick goes to: a past year keeps the page's window; the current year has none; a year
  // before the account's first scrobble, or before anyone's (FIRST_SCROBBLE_YEAR), opens on since release
  // (listened that year can only be empty). kind (AOTY-122): "group" builds a group's path (name = the
  // slug); a group has no registration.
  function pickPath(name, year, all, nowMs, registered, kind = "user") {
    const before = year < FIRST_SCROBBLE_YEAR || (kind === "user" && typeof registered === "number" && year < registered);
    const window = showsWindow(year, nowMs) && (all || before);
    return routePath(kind === "group" ? {kind, slug: name, year, all: window} : {kind: "user", name, year, all: window});
  }

  const api = {FIRST_YEAR, FIRST_SCROBBLE_YEAR, DEFAULT_YEAR_GRACE, currentYear, defaultYear, validYear, pickerRange, introYear, now,
               parseRoute, routePath, pickerYears, showsWindow, pickPath};
  root.aotyYear = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

// Changing a page's year or window in place (AOTY-130): the rules app.js's switchWindow follows. A year
// pick, the window switch and Back/Forward between them keep the visitor on the same page: pushState,
// then only the chart changes. Anything else (another user or group, a slug a rename moved, the intro)
// is a full load, as every link is.
// No DOM here. A classic script: it sets globalThis.aotyYearSwitch before app.js runs.
(function (root) {
  "use strict";

  // The page a route belongs to: {kind, id} with a user's name lowercased (names match in any casing;
  // slugs are lowercase already), or null for anything that isn't a user or group page.
  function pageOf(route) {
    if (!route || (route.kind !== "user" && route.kind !== "group")) return null;
    const id = route.kind === "user" ? route.name : route.slug;
    if (typeof id !== "string" || !id) return null;
    return {kind: route.kind, id: id.toLowerCase()};
  }

  // Both routes are the same user's (or group's) page, whatever their windows.
  function samePage(from, to) {
    const a = pageOf(from), b = pageOf(to);
    return !!a && !!b && a.kind === b.kind && a.id === b.id;
  }

  // True when going from one route to the other is a change of window on the same page: the same user
  // (or group), another year or window. The same window is nothing to do (false); another page is a
  // full load (false). Routes are year.parseRoute's.
  function inPlace(from, to) {
    if (!samePage(from, to)) return false;
    return from.year !== to.year || !!from.all !== !!to.all;
  }

  // While a new window's chart loads: "default" when the page's colours come from the old window's #1
  // ("album of the year", theme id `match`), which no longer applies, so they fade to the default until
  // the new #1's cover is read; null (keep what's shown) for every other theme.
  function themeWhileLoading(shownTheme, match = "match1") {
    return shownTheme === match ? "default" : null;
  }

  const api = {pageOf, samePage, inPlace, themeWhileLoading};
  root.aotyYearSwitch = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

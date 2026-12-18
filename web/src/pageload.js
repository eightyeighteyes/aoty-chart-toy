// The page's chart loads, one generation at a time (AOTY-118). A load starts a new generation; when
// its fetch answers, it's painted only if no later load has started meanwhile, so a slow answer for
// an old year (or a page the visitor has moved on from) can never paint over the current one: the
// lesson of AOTY-52's group poller, which painted "there's no group here" for a renamed group.
// No DOM here. A classic script: it sets globalThis.aotyPageLoad before app.js runs.
(function (root) {
  "use strict";

  // fetchChart(route) -> a promise of the chart (or null). onChart(chart, route) paints it.
  // guard: false only in the race test's positive control, to show what the check prevents.
  function createLoader({fetchChart, onChart, guard = true}) {
    let generation = 0;
    return {
      // {chart} when it was painted, {stale: true} when a later load won.
      async load(route) {
        const mine = ++generation;
        const chart = await fetchChart(route);
        if (guard && mine !== generation) return {stale: true};
        onChart(chart, route);
        return {chart};
      },
      // Anything else a page does after an await (a poll's answer, a status) checks it's still current.
      isCurrent(gen) { return gen === generation; },
      get generation() { return generation; },
    };
  }

  const api = {createLoader};
  root.aotyPageLoad = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

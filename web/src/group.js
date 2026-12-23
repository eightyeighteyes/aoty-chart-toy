// The group page's pure rules (AOTY-51), ported from M0's build_page.py PAGE_SCRIPT. No DOM.
//
// A group chart.json (lambdas/chart/group_core.py) has everyone's three rankings: By Listener
// ("listener", the default), By Play ("album") and Weighted (AOTY-63: By Track is gone). Picking
// a member re-ranks here by their plays / tracks, singles out, whatever the mode: with one
// listener all three are the same. Ties go to the group's listeners, then the chart's own order
// (listeners, then plays).
(root => {
  "use strict";

  const MODES = ["listener", "album", "weighted"];
  const GROUP_VERSION = 1;
  const ID_RE = /^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$/;  // the group's slug, as the chart builder's

  // The members, sorted as the chart lists them, and the index of `name` among them (any
  // casing), or -1 for Everyone / an unknown name.
  function memberIndex(chart, name) {
    if (!name) return -1;
    const lower = String(name).toLowerCase();
    return chart.members.findIndex(m => m.toLowerCase() === lower);
  }

  // [{...album, score, rank}] for one mode, for everyone (who < 0) or one member.
  function rows(chart, mode, who = -1) {
    if (!MODES.includes(mode)) mode = "listener";
    let pairs;
    if (who < 0) {
      // A chart built before AOTY-63 has no "listener" ranking until it's rebuilt: show By Play.
      pairs = chart.rankings[mode] || (mode === "listener" && chart.rankings.album) || [];
    } else {
      const key = String(who);
      const pool = [];
      chart.albums.forEach((a, i) => {
        const plays = (a.by || {})[key];
        if (plays && !a.single && a.tracks) pool.push([i, plays / a.tracks]);
      });
      pool.sort((x, y) => y[1] - x[1] || chart.albums[y[0]].listeners - chart.albums[x[0]].listeners || x[0] - y[0]);
      pairs = pool.slice(0, chart.top || 100);
    }
    return pairs.map(([i, s], k) => ({...chart.albums[i], score: s, rank: k + 1}));
  }

  // The #1 on screen for one mode and member (the share image's album, AOTY-71), or null when that
  // ranking is empty: Weighted's listener floor, a member with no plays from the year.
  function top(chart, mode, who = -1) {
    return tops(chart, mode, who, 1)[0] || null;
  }
  // The first n on screen, in order (AOTY-73's top 3): fewer when the ranking has fewer.
  function tops(chart, mode, who = -1, n = 1) {
    return rows(chart, mode, who).slice(0, n);
  }

  // How many members are still loading, {waiting, of} (AOTY-160): the one count the banner and the sub line
  // both show on a refresh. info is GET api/groups/<id>'s answer when this refresh fetched it (fresher than
  // the chart, and the same rule the builder ranks by), else null: then the chart's own count. of is ready +
  // waiting either way; unavailable members (gone or hidden) are in neither. An api answer from before
  // AOTY-160 (no waiting) counts as none.
  function loadingCount(chart, info = null) {
    if (info && Number.isFinite(info.waiting) && Number.isFinite(info.ready)) {
      return {waiting: info.waiting, of: info.ready + info.waiting};
    }
    const waiting = (chart && chart.waiting) || 0;
    return {waiting, of: (chart ? chart.members.length : 0) + waiting};
  }

  // "3 of 8 still loading" while members' first syncs run; "" once everyone is in. wait (AOTY-158): what
  // waitLine says while a refused visit is waiting its turn, appended. count: loadingCount's (default: the
  // chart's own).
  function loadingLine(chart, wait = "", count = loadingCount(chart)) {
    if (!count.waiting) return "";
    return `${count.waiting} of ${count.of} still loading${wait ? ` · ${wait}` : ""}`;
  }

  // A refused visit (AOTY-158): POST groups/<id>/sync answers {queued: 0, reason: "cooldown", why, retry_after}
  // when the group's claim rules say not yet. The members' syncs for a window nobody has started would
  // otherwise sit "still loading" with nothing coming, so the page says when the next one can start and
  // asks again once then. retry_after is a lower bound (a visit in between can take the slot), so the
  // page asks at most VISIT_RETRIES times and never in a loop.
  const RETRY_MIN_S = 5, RETRY_MAX_S = 3600, RETRY_JITTER = 0.1, RETRY_SLACK_MS = 1000, VISIT_RETRIES = 2;

  // When to ask again, in ms from now: retry_after clamped to 5 s..1 h, a tenth of it more at random (a
  // shared link's visitors shouldn't all knock at once), and a second of slack past the rule's edge.
  // null for an answer that isn't a refusal with a wait.
  function retryAfterMs(body, rand = Math.random) {
    if (!body || body.queued !== 0 || !Number.isFinite(body.retry_after)) return null;
    const s = Math.min(Math.max(body.retry_after, RETRY_MIN_S), RETRY_MAX_S);
    return Math.round(s * 1000 * (1 + RETRY_JITTER * rand())) + RETRY_SLACK_MS;
  }

  // A visit refused because older years are paused (AOTY-163): POST groups/<id>/sync answers {queued: 0,
  // reason: "history_paused"} for a past window, with no wait, so it's never retried. The sub line (or the
  // panel, with no chart yet) says so; "" for any other answer.
  const HISTORY_PAUSED = "older years are taking a break right now. this year's chart still works.";
  function visitNote(body) {
    return body && body.queued === 0 && body.reason === "history_paused" ? HISTORY_PAUSED : "";
  }

  // "the next sync starts in about 12 min", "" once the time has passed. at: epoch ms.
  function waitLine(at, now) {
    const left = at - now;
    if (!(left > 0)) return "";
    const min = Math.ceil(left / 60000);
    if (min <= 1) return "the next sync starts in about a minute";
    if (min >= 60) return "the next sync starts in about an hour";
    return `the next sync starts in about ${min} min`;
  }

  // What the subtitle says about albums still being dated, for user and group charts alike (no
  // big numbers, user decision 2026-11-23). pending_top counts undated albums in the top 150 by
  // plays (a group: any member's), which can move the chart; the cold tail behind them only
  // fills the shared cache, except that on a group a lightly played album many members share
  // can still surface, hence the deep cuts.
  function checkingLine(chart) {
    if (chart.pending_top > 0) return chart.kind === "group" ? "still checking…" : "still checking your top albums…";
    if (chart.kind === "group" && chart.pending > 0) return "still counting deep cuts…";
    return "";
  }

  // After a visit queued its members' syncs (AOTY-55), the page keeps re-reading quietly: while
  // GET api/groups/<id> says members are syncing, plus SYNC_GRACE_MS after the last of them, for
  // the chart build that follows a finished sync; never past SYNC_WATCH_MAX_MS (a row stuck as
  // queued would otherwise keep it going). w: {since, lastBusy} (ms), null to start one at now.
  // Returns the next w, or null to stop.
  const SYNC_GRACE_MS = 90000;
  const SYNC_WATCH_MAX_MS = 15 * 60000;
  function syncWatch(w, info, now) {
    const cur = w || {since: now, lastBusy: now};
    if (now - cur.since >= SYNC_WATCH_MAX_MS) return null;
    const lastBusy = info && info.syncing > 0 ? now : cur.lastBusy;
    return now - lastBusy < SYNC_GRACE_MS ? {since: cur.since, lastBusy} : null;
  }

  // After a visit asked the chart builder to create this window's chart (AOTY-136: the api answered
  // creating), the page keeps re-reading quietly while there's still no chart: CREATE_FIRST_MS, backing
  // off to CREATE_MAX_MS, for at most CREATE_WATCH_MAX_MS (the builder runs one build at a time, so a
  // create can wait behind others). w: {since, ms}, null to start one at now. Returns the next w, or
  // null to stop (a chart arrived, or the time is up).
  const CREATE_FIRST_MS = 5000, CREATE_MAX_MS = 60000, CREATE_WATCH_MAX_MS = 15 * 60000;
  function createWatch(w, hasChart, now) {
    if (hasChart) return null;
    if (!w) return {since: now, ms: CREATE_FIRST_MS};
    if (now - w.since >= CREATE_WATCH_MAX_MS) return null;
    return {since: w.since, ms: Math.min(Math.round(w.ms * 1.5), CREATE_MAX_MS)};
  }

  // A chart.json this page can show.
  function valid(chart, id) {
    return !!chart && chart.version === GROUP_VERSION && chart.kind === "group" && chart.id === id
        && Array.isArray(chart.members) && Array.isArray(chart.albums) && !!chart.rankings;
  }

  const api = {MODES, ID_RE, memberIndex, rows, top, tops, loadingCount, loadingLine, checkingLine, valid, syncWatch,
               retryAfterMs, waitLine, visitNote, VISIT_RETRIES, SYNC_GRACE_MS, SYNC_WATCH_MAX_MS, createWatch, CREATE_FIRST_MS, CREATE_MAX_MS, CREATE_WATCH_MAX_MS};
  root.aotyGroup = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

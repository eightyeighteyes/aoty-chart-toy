// The sync banner's and the first visit's pure rules (AOTY-22, AOTY-24): what to say for a
// status, when to announce it, and when a first visit has run out of things to wait for. No DOM
// here, so node --test runs it (web/test/firstvisit.test.mjs). A classic script: it sets
// globalThis.aotyFirstVisit before app.js runs.
//
// A first visit is a chart page with nothing ranked yet: no chart.json, or one whose By Play
// ranking ("album", its only one since AOTY-63) is empty. The first build runs before any album is dated, so that chart is the usual
// case, not an edge.
(function (root) {
  "use strict";

  const STAGES = ["queued", "reading", "building", "dating"];
  const QUARTERS = ["", "a quarter of the way", "halfway", "three quarters of the way"];
  const num = x => Number(x || 0).toLocaleString("en-US");
  const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : many}`;

  function isFirstVisit(chart) {
    const ranked = chart && chart.rankings && chart.rankings.album;  // By Play, the one ranking (AOTY-63)
    return !Array.isArray(ranked) || ranked.length === 0;
  }

  // The returning-user banner: [message, detail] for a status ("" when there's nothing to say).
  function describe(s) {
    if (s.stage === "queued" || s.stage === "reading") {
      const w = s.weeks || {};
      return ["Checking for new scrobbles…", w.total ? `${num(w.done)} of ${num(w.total)} weeks` : ""];
    }
    if (s.stage === "building") {
      return [s.new_plays ? `+${num(s.new_plays)} new plays · updating chart` : "Updating chart…", ""];
    }
    if (s.stage === "dating") {
      const a = s.albums || {};
      return ["Checking release years…", a.total ? `${num(a.checked)} of ${num(a.total)} albums` : ""];
    }
    return ["", ""];
  }

  // The first visit's progress, as {live, detail}: live is the polite live region's text and
  // changes only on a new stage or a new quarter; detail has the exact numbers (not announced).
  //
  // Everything only moves forward. A retried or resumed sync recounts weeks_total as the weeks
  // still to read and restarts weeks_done at 0; a stage can read as an earlier one for a poll.
  // Neither may make the page look like it's going backwards.
  function makeProgress() {
    let stage = -1, best = null, quarter = 0, plays = 0;

    function fraction(s, name) {
      if (name === "reading") {
        const w = s.weeks || {};
        return w.total ? {done: w.done || 0, total: w.total} : null;
      }
      if (name === "dating") {
        const a = s.albums || {};
        return a.total ? {done: a.checked || 0, total: a.total} : null;
      }
      return null;
    }

    return function update(s) {
      const i = STAGES.indexOf(s.stage);
      if (i > stage) {
        stage = i;
        best = null;
        quarter = 0;
      }
      const name = STAGES[stage];
      if (name === undefined) return {live: "", detail: ""};
      const f = fraction(s, name);
      if (f && (!best || f.done / f.total >= best.done / best.total)) best = f;
      if (best) quarter = Math.max(quarter, Math.min(3, Math.floor((best.done / best.total) * 4)));
      plays = Math.max(plays, s.scrobbles || 0);

      const head = {
        queued: "waiting for a turn to read your scrobbles",
        reading: "reading your scrobbles",
        building: "sorting your albums",
        dating: "checking release years",
      }[name];
      const live = quarter ? `${head} · ${QUARTERS[quarter]}` : head;
      let detail = "";
      if (name === "reading") {
        const parts = best ? [`${num(best.done)} of ${num(best.total)} weeks`] : [];
        if (plays) parts.push(plural(plays, "play", "plays"));
        parts.push("about a minute in all");
        detail = parts.join(" · ");
      } else if (name === "dating" && best) {
        detail = `${num(best.done)} of ${num(best.total)} albums`;
      }
      // Weeks read, as a whole percent, for the tab title (forward-only, like the rest).
      const percent = name === "reading" && best ? Math.floor((best.done / best.total) * 100) : null;
      return {live, detail, percent};
    };
  }

  // ---- the queue (AOTY-26) ------------------------------------------------------------------
  //
  // A new user who arrives while syncs are backed up waits in line: the status carries
  // queue.position (and queue.wait_s once there's a measured average) while the stage is queued.

  const ANNOUNCE_EVERY_MS = 60 * 1000;

  // The place in line as the page shows it: only ever going down (positions are approximate,
  // since the queue doesn't strictly keep order between users), and announced to screen readers
  // at most once a minute. update(s, nowMs) returns {position, live}: position is the number to
  // show (null when the status has none); live is the polite live region's text, which changes
  // at most once a minute.
  function makeQueue() {
    let best = null, live = "", announcedAt = -Infinity, announced = null;
    return function update(s, nowMs) {
      const p = s && s.stage === "queued" && s.queue && Number(s.queue.position);
      if (p > 0) best = best === null ? p : Math.min(best, p);
      if (best !== null && best !== announced && nowMs - announcedAt >= ANNOUNCE_EVERY_MS) {
        announced = best;
        announcedAt = nowMs;
        live = `you're caller #${num(best)} in line`;
      }
      return {position: best, live};
    };
  }

  // How long to wait before the next status poll while queued (AOTY-26), by place in line; null
  // means the page's normal 2-5 s back-off. The slow, jittered pace is for a real crowd, which is
  // when polls pile up. Near the front, or with no place at all (counters unreadable), the sync is
  // seconds away, and a 20-25 s poll left a lone user staring at "caller #1" (user, 2026-11-25).
  // rand: Math.random, for the jitter.
  const NEAR_FRONT = 2, SHORT_LINE = 10;
  function queuedPollMs(s, rand = Math.random) {
    const p = s && s.stage === "queued" && s.queue ? Number(s.queue.position) : 0;
    if (!(p > NEAR_FRONT)) return null;
    return p <= SHORT_LINE ? 8000 + Math.round(rand() * 2000) : 20000 + Math.round(rand() * 5000);
  }

  // "about 12 minutes" for a wait in seconds, or "" when there's no estimate.
  function waitText(seconds) {
    if (!(seconds > 0)) return "";
    const m = Math.ceil(seconds / 60);
    return m <= 1 ? "about a minute" : `about ${num(m)} minutes`;
  }

  // The request line's words for a place in line. url is the page's own address, shown without
  // its scheme (kamp.fm/toys/aoty/user/alice), exactly once: app.js splits the line on it. Never
  // invite people to leave (user, 2026-11-25: "they'll never come back"; AOTY-79).
  function queueLines(position, url, waitSeconds) {
    return {
      caller: `you're caller #${num(position)}. the dj is spinning other people's years first.`,
      link: `this page is yours: ${String(url).replace(/^https?:\/\//, "")}. `
          + "stay put: it starts the moment you're up.",
      wait: waitText(waitSeconds),
    };
  }

  // The banner's visible words for a place in line (AOTY-160): the same number the request line and the tab
  // title show on this poll. The live region keeps makeQueue's live text (at most once a minute) for screen
  // readers; this is shown beside it, hidden from them.
  function callerBanner(position) {
    return `you're caller #${num(position)} in line`;
  }

  // The tab's title: "(#1,234) …" while in line, "(64%) …" while the year is read, else plain.
  function tabTitle(base, position, percent) {
    if (position) return `(#${num(position)}) ${base}`;
    if (percent !== null && percent !== undefined) return `(${percent}%) ${base}`;
    return base;
  }

  // A history_limit's wait in whole minutes, rounded up (AOTY-163): the api's retry_after (the seconds left
  // in its hour), at least 1; 60 when it's missing, the most it can be.
  function historyMinutes(body) {
    const s = body && Number(body.retry_after);
    return s > 0 ? Math.max(1, Math.ceil(s / 60)) : 60;
  }

  // [title, text] for a sync request the API turned away for capacity or a Last.fm failure, or null. status is the
  // HTTP status; body its JSON (null if none).
  function refusal(status, body) {
    const error = body && body.error;
    if (status === 503 && error === "paused") {
      return ["we're at capacity right now", "come back soon. charts already made still work."];
    }
    if (status === 503 && error === "busy") {
      return ["lots of charts are being made right now", "try again in a few minutes."];
    }
    // A new user is checked with Last.fm first (AOTY-81): it timed out or failed.
    if (status === 503 && error === "lastfm_unavailable") {
      return ["last.fm isn't answering right now", "try again in a minute."];
    }
    if (status === 429 && error === "too_many_new") {
      return ["that's a lot of new names from here", "try again in an hour."];
    }
    // History guardrails (AOTY-163): older years paused, or this user's years for the hour used up.
    if (status === 503 && error === "history_paused") {
      return ["older years are taking a break right now", "this year's chart still works."];
    }
    if (status === 429 && error === "history_limit") {
      return ["that's a lot of years for one hour", `try again in about ${historyMinutes(body)} min.`];
    }
    if (status === 429) {
      return ["lots of people are making charts right now", "try again in a minute."];
    }
    return null;
  }

  // "albums found so far: 1,204 · most played: LP by Band (61 plays)", or "".
  function soFar(s) {
    const f = s && s.so_far;
    if (!f || !f.top || !f.top.plays) return "";
    return `albums found so far: ${num(f.albums)} · most played: ${f.top.album} by ${f.top.artist} `
        + `(${plural(f.top.plays, "play", "plays")})`;
  }

  // Why a first visit stops waiting, or null to keep going. timedOut: the page's watch ran out.
  //   none    every album is checked and none came out this year
  //   stalled  the chart stopped rebuilding with albums still unchecked, or the watch ran out
  // "late" (AOTY-143): the sync is done but its chart hasn't been built yet. The chart builder's requests
  // can wait minutes behind others, and a chart request waits in the chart queue (AOTY-144) until it is
  // processed, fails twice into the DLQ, or expires (the chart-backlog alarm fires at 30 minutes), so a
  // finished sync with no chart within LATE_MAX_MS is a chart on its way, never "couldn't build". Past it, null: the page's
  // gaveUp is honest then. now: ms (Date.now()); s.finished_at: seconds.
  const LATE_MAX_MS = 6 * 3600 * 1000;
  function firstVisitEnd(s, timedOut, now = Date.now()) {
    const a = (s && s.albums) || {};
    if (s && s.stage === "idle" && a.total != null) {
      if ((a.checked || 0) >= a.total && !a.hits) return "none";
      if ((a.checked || 0) < a.total) return "stalled";
    }
    const fresh = !!s && Number.isFinite(s.finished_at) && now - s.finished_at * 1000 < LATE_MAX_MS;
    if (s && s.stage === "idle" && a.total == null && fresh) return "late";
    if (timedOut && s && s.stage === "building") return "late";
    return timedOut ? "stalled" : null;
  }

  // [title, text] for a firstVisitEnd kind. year is the chart's year. "stalled" keeps the page
  // watching (app.js, AOTY-79), so its text says the page catches up rather than "come back".
  // past (AOTY-118): a past year or a since-release page, where "play a few of this year's records"
  // can't apply, so it's left out.
  function endMessage(kind, year, s, past = false) {
    if (kind === "none") {
      const plays = (s && s.scrobbles) || 0;
      const read = `we read ${plural(plays, "play", "plays")} and checked every album: none came out in ${year}.`;
      return ["no " + year + " albums here yet",
              past ? read : read + " play a few of this year's records and your chart fills in on your next visit."];
    }
    if (kind === "late") {
      return ["making your chart",
              "it's taking longer than usual. it's still going, and this page will catch up on its own."];
    }
    return ["still checking release years",
            "this one's taking longer than usual. it's still going, and this page will catch up on its own."];
  }

  // The cover wall's sources (AOTY-66): for each wall entry with art, the URLs to try in order (its
  // art, then its fallbacks), each URL once across the whole wall. Entries with no art are left out:
  // the wall shows only covers that loaded, never the artist-name tile (user, 2026-11-25).
  function wallSources(wall) {
    const seen = new Set(), out = [];
    for (const entry of Array.isArray(wall) ? wall : []) {
      if (!entry || typeof entry.art !== "string" || !entry.art || seen.has(entry.art)) continue;
      const urls = [entry.art, ...(Array.isArray(entry.fallbacks) ? entry.fallbacks : [])]
          .filter(u => typeof u === "string" && u && !seen.has(u));
      const unique = [...new Set(urls)];
      unique.forEach(u => seen.add(u));
      out.push(unique);
    }
    return out;
  }

  // The wall's drift (AOTY-68, user decision 2026-11-25): a few rows of covers, each swaying slowly
  // at its own pace, neighbours opposite ways, so the rows read as depth. wallRows: how many rows a
  // wall of `count` covers gets (one for a handful, up to four, about 15 covers a row, so a full
  // wall overfills any screen's width). drift(k): row k's period and direction; the periods share
  // no small factor, so the rows never fall into step.
  const WALL_ROWS_MAX = 4, WALL_PER_ROW = 15, WALL_ONE_ROW = 8;
  const DRIFT_PERIODS_S = [46, 59, 72, 85];
  function wallRows(count) {
    const n = Math.max(0, Math.floor(Number(count) || 0));
    if (n <= WALL_ONE_ROW) return 1;
    return Math.min(WALL_ROWS_MAX, Math.ceil(n / WALL_PER_ROW));
  }
  function drift(k) {
    const i = Math.max(0, Math.floor(Number(k) || 0));
    return {seconds: DRIFT_PERIODS_S[i % DRIFT_PERIODS_S.length], reverse: i % 2 === 1};
  }

  // ---- keep checking (AOTY-133) ----
  //
  // A chart on screen that's still being filled in ("still checking…": pending_top > 0) keeps the page
  // watching quietly where the watcher used to stop: the sync went idle (a since-release window's usual
  // end), the 2-minute dating cap, or the 10-minute timeout. Every CHECKING_POLL_MS for CHECKING_FOR_MS
  // from the first time it kept going: a status poll, and the existing in-place repaint when the
  // window's chart was rebuilt (the pending pass included). No banner. Failures meanwhile (a fetch
  // throw, a bad answer, the retries used up, an error stage from another tab's sync) stay quiet too,
  // but only once checking has started: before that they still say "Couldn't update right now."
  // Past CHECKING_FOR_MS it doesn't stop (AOTY-142): it slows to CHECKING_SLOW_MS for as long as the tab
  // is open (paused while hidden), and the page offers a finished year instead of going quiet
  // (nudgeOffer). A count that keeps failing can keep pending_top up indefinitely: 12 status reads an
  // hour per visible tab, accepted.
  const CHECKING_POLL_MS = 30 * 1000, CHECKING_FOR_MS = 30 * 60 * 1000, CHECKING_SLOW_MS = 5 * 60 * 1000;
  const CHECKING_REASONS = ["idle", "dating_cap", "timeout", "failure"];

  // {ms, since, slow} to keep polling quietly, or null to stop. since: when checking started (null
  // before). slow: past CHECKING_FOR_MS, when the page offers a finished year (AOTY-142). forMs: a
  // preview's shorter wait (serve_shell's meta tag; never set in a build).
  function checkingNext({reason, chart, since = null, now, forMs = CHECKING_FOR_MS}) {
    if (!CHECKING_REASONS.includes(reason)) return null;
    if (!chart || !(chart.pending_top > 0)) return null;
    if (reason === "failure" && since === null) return null;
    const started = since === null ? now : since;
    if (now - started >= forMs) return {ms: CHECKING_SLOW_MS, since: started, slow: true};
    return {ms: CHECKING_POLL_MS, since: started, slow: false};
  }

  // What a page still being checked after CHECKING_FOR_MS offers instead (AOTY-142, copy by the Brand
  // Guardian): {kind: "year", year, all} for the finished chart nearest the page's year (same window
  // first, newer on a tie, never either window of the page's own year), else {kind: "groups"} where the
  // groups prompt is on show, else null. complete: the status's (or group's) [{year, all}].
  function nudgeOffer({complete, year, all, groupsPrompt = false}) {
    const others = (Array.isArray(complete) ? complete : [])
      .filter(w => Number.isInteger(w && w.year) && w.year !== year);
    if (others.length) {
      const rank = w => [w.all === !!all ? 0 : 1, Math.abs(w.year - year), -w.year];
      others.sort((a, b) => { const x = rank(a), y = rank(b); return x[0] - y[0] || x[1] - y[1] || x[2] - y[2]; });
      return {kind: "year", year: others[0].year, all: !!others[0].all};
    }
    return groupsPrompt ? {kind: "groups"} : null;
  }

  // The checking clock for a new status: a sync moving again (any stage but idle or dating) starts over.
  function checkingReset(stage, since) {
    return stage === "idle" || stage === "dating" ? since : null;
  }

  // ---- covers on their way (AOTY-152) ----
  //
  // The chart builder writes a new chart before its cover lookups, flagged covers_pending, then again with
  // the covers a few seconds later (at most its 90 s cover budget). While the chart on screen has the flag,
  // the page polls every COVERS_POLL_MS, even where the watcher would stop (idle, the dating cap, the
  // timeout), so the covers fill in without a reload. Keyed on the chart's own generated_at, not on when
  // the watcher started: a chart left flagged by a build that died costs no polling on a later visit.
  const COVERS_POLL_MS = 3000, COVERS_WAIT_MS = 3 * 60 * 1000;

  // ms until the next poll while the chart's covers are on their way, or null.
  function coversPollMs({chart, now}) {
    if (!chart || chart.covers_pending !== true) return null;
    const built = Date.parse(chart.generated_at);
    if (!Number.isFinite(built) || now - built >= COVERS_WAIT_MS) return null;
    return COVERS_POLL_MS;
  }

  const api = {isFirstVisit, describe, makeProgress, soFar, firstVisitEnd, endMessage, makeQueue, waitText,
               queueLines, callerBanner, tabTitle, refusal, historyMinutes, wallSources, queuedPollMs, wallRows, drift,
               CHECKING_POLL_MS, CHECKING_FOR_MS, CHECKING_SLOW_MS, checkingNext, checkingReset, nudgeOffer,
               LATE_MAX_MS, COVERS_POLL_MS, COVERS_WAIT_MS, coversPollMs};
  root.aotyFirstVisit = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

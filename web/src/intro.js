// The intro page's pure rules (AOTY-23): cleaning a typed or pasted name, and turning the API's
// answer to POST sync into "go to this chart" or a message. No DOM here, so node --test runs it
// (web/test/intro.test.mjs). A classic script: it sets globalThis.aotyIntro before app.js runs.
(function (root) {
  "use strict";

  // Last.fm names as the api, sync and chart builder accept them: a copy of
  // lambdas/common/username.py USERNAME_RE, kept the same by tests/test_username.py. A leading "_"
  // is fine (AOTY-80: older accounts like "_korps_").
  const USERNAME_RE = /^[a-z0-9_][a-z0-9_.-]{0,63}$/;
  // A pasted profile link: last.fm/user/<name>, with or without the scheme and www.
  const PROFILE_RE = /^(?:https?:\/\/)?(?:www\.)?last\.fm\/user\/([^/?#\s]+)/i;

  const MESSAGES = {
    empty: "type a last.fm username first.",
    format: "that doesn't look like a last.fm username. they're letters, numbers, dots, dashes and underscores.",
    unknown: "we couldn't find that last.fm user. check the spelling?",
    private: "that profile is private on last.fm, so there's nothing for us to read. make it public and try again.",
    lastfm: "last.fm isn't answering right now. try again in a minute.",
    busy: "lots of charts are being made right now. try again in a few minutes.",
    paused: "we're at capacity right now. come back soon: charts already made still work.",
    tooMany: "that's a lot of new names from here. try again in an hour.",
    throttled: "lots of people are making charts right now. try again in a minute.",
    // History guardrails (AOTY-163). historyLimit's {n}: minutes, firstvisit.historyMinutes' rule.
    historyPaused: "older years are taking a break right now. this year's chart still works.",
    historyLimit: "that's a lot of years for one hour. try again in about {n} min.",
    generic: "something went wrong on our side. try again in a minute.",
  };

  // {name} (lowercased) or {error: key into MESSAGES}.
  function cleanName(raw) {
    let s = String(raw == null ? "" : raw).trim();
    const link = s.match(PROFILE_RE);
    if (link) {
      try { s = decodeURIComponent(link[1]); } catch (_) { s = link[1]; }
    }
    s = s.replace(/^@/, "").trim().toLowerCase();
    if (!s) return {error: "empty"};
    return USERNAME_RE.test(s) ? {name: s} : {error: "format"};
  }

  // The answer to POST <base>api/users/<name>/sync, as {go: name for the URL} or {message}.
  // status is the HTTP status (0 when the request failed or timed out); body is the parsed JSON,
  // or null when there was none.
  //
  // A 200 means the user is known and a sync is running or was just done (cooldown): go. A
  // private profile is only known here if a sync already found it within the cooldown;
  // otherwise the chart page says so when its sync hits Last.fm's error 17.
  function outcome(status, body, name) {
    if (status === 202 || status === 200) {
      const st = (body && body.status) || {};
      if (st.stage === "error" && st.reason === "private") return {message: MESSAGES.private};
      if (st.stage === "error" && st.reason === "not_found") return {message: MESSAGES.unknown};
      const shown = typeof st.display_name === "string" && st.display_name.toLowerCase() === name
          ? st.display_name : name;
      return {go: shown};
    }
    if (status === 400) return {message: MESSAGES.format};
    if (status === 404) return {message: MESSAGES.unknown};
    if (status === 503 && body && body.error === "lastfm_unavailable") return {message: MESSAGES.lastfm};
    if (status === 503 && body && body.error === "busy") return {message: MESSAGES.busy};
    if (status === 503 && body && body.error === "paused") return {message: MESSAGES.paused};
    if (status === 429 && body && body.error === "too_many_new") return {message: MESSAGES.tooMany};
    if (status === 503 && body && body.error === "history_paused") return {message: MESSAGES.historyPaused};
    if (status === 429 && body && body.error === "history_limit") {
      const s = Number(body.retry_after);
      const n = s > 0 ? Math.max(1, Math.ceil(s / 60)) : 60;
      return {message: MESSAGES.historyLimit.replace("{n}", String(n))};
    }
    // API Gateway's own throttle answers 429 with {"message": "Too Many Requests"}.
    if (status === 429) return {message: MESSAGES.throttled};
    return {message: MESSAGES.generic};
  }

  // The user's Last.fm profile, which Last.fm's API terms (2.7) ask pages with profile data to
  // link to (AOTY-29).
  function lastfmUserUrl(name) {
    return `https://www.last.fm/user/${encodeURIComponent(String(name))}`;
  }

  // ---- "ready to see your chart?" under a chart (AOTY-110) ---------------------------------------

  // Whether the signed-in visitor has a chart of their own, from GET api/users/<me>/status: true
  // once one is built or while their sync is running (it's being pressed already), false for a known
  // row with neither or an unknown user (404), null when the check failed.
  const RUNNING = ["queued", "reading", "building"];
  function ownChart(status, body) {
    if (status === 404) return false;
    if (status !== 200 || !body || typeof body !== "object") return null;
    return !!body.chart_built_at || RUNNING.includes(body.stage);
  }

  // Whether the panel shows. painted: a chart is on screen. meLoaded: api/me has answered or failed.
  // me: {username} signed in, null signed out, undefined unknown. own: ownChart's answer, or
  // undefined while it's pending. mine: names this browser pressed charts for. pageUsers: the
  // page's user, or the group's members. Unknown answers show it: the form needs no sign-in.
  function makePromptShown({painted, meLoaded, me, own, mine, pageUsers}) {
    if (!painted || !meLoaded) return false;
    const users = (pageUsers || []).map(u => String(u).toLowerCase());
    const known = new Set(mine || []);
    if (me && me.username) known.add(me.username.toLowerCase());
    if (users.some(u => known.has(u))) return false;
    if (me) return own === false || own === null;
    return true;
  }

  // The remembered names (localStorage aoty-mine): newest first, no repeats, at most MINE_MAX.
  const MINE_MAX = 5;
  function remember(list, name) {
    const n = String(name).toLowerCase();
    const rest = (Array.isArray(list) ? list : []).filter(x => typeof x === "string" && x !== n);
    return [n, ...rest].slice(0, MINE_MAX);
  }
  // A stored value back into a list: anything malformed reads as none.
  function readMine(raw) {
    try {
      const v = JSON.parse(raw);
      return Array.isArray(v) ? v.filter(x => typeof x === "string" && USERNAME_RE.test(x)).slice(0, MINE_MAX) : [];
    } catch (_) {
      return [];
    }
  }

  const api = {USERNAME_RE, MESSAGES, cleanName, outcome, lastfmUserUrl, ownChart, makePromptShown,
               remember, readMine, MINE_MAX};
  root.aotyIntro = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

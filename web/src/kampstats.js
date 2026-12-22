// Analytics (AOTY-38): page views and a few events to kamp.fm's GA4 property, content group
// "aoty". A classic script that sets globalThis.aotyStats before app.js runs; the pure rules are
// exported for node --test (web/test/kampstats.test.mjs).
//
// What is sent comes only from the templates and allowlists below, never from location or
// document.title: no username ever reaches GA (user decision 2026-11-24). Paths are templated
// (/toys/aoty/user/:name); a group's slug is sent on purpose, as group_id. Every replaceState or
// pushState that changes the path, and every popstate app.js handles in place (AOTY-130), is followed
// by setPage(), so later and automatic hits carry the templates too.
//
// The measurement id comes from <meta name="aoty-ga"> (scripts/build_shell.py --ga-id, prod
// only). Empty means nothing loads and every call does nothing. Anywhere but kamp.fm, hits are
// sent with debug_mode, so a local preview shows in DebugView and stays out of the reports.
//
// Named kampstats, not analytics: filter lists block same-origin paths containing "analytics.".
// app.js still guards against this file never loading.
//
// Consent (AOTY-28): gtag.js is injected only once consent.js says granted (Consent Mode's basic
// setup: nothing reaches Google before a yes). The dataLayer still queues the page view and events
// meanwhile, so a yes sends them without a reload. Consent Mode's default (everything denied) is the
// first command; a yes pushes an update granting analytics_storage only. No consent module (the file
// was blocked) means nothing loads.
(function (root) {
  "use strict";

  const PROD_HOST = "kamp.fm";
  const GTAG_URL = "https://www.googletagmanager.com/gtag/js?id=";
  const SIGNIN_KEY = "aoty-signin-pending";
  // The group slug's shape (group.js ID_RE): anything else is sent as no group at all.
  const SLUG_RE = /^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$/;
  const TITLES = {intro: "intro · a kamp toy", user: "user chart · a kamp toy", group: "group chart · a kamp toy"};

  // The intro's answers (intro.js MESSAGES keys), plus "ok" for a name that leads to a chart.
  const OUTCOMES = ["ok", "empty", "format", "unknown", "private", "lastfm", "busy", "paused", "tooMany",
                    "throttled", "historyPaused", "historyLimit", "generic"];  // history*: AOTY-163
  // The events audit (AOTY-28) against AOTY-38's original list: username_submitted and
  // username_invalid are intro_submit's outcomes; sync_started is the page view (every chart page
  // load requests its sync); sync_completed is first_visit_end; chart_viewed is the page view by
  // page_type; share_clicked is share_copy, share_native and share_image. Only wait_abandoned was new.
  //
  // Each event's allowed params: a list of values, or "count" for a small whole number. An
  // unknown event is dropped, and so is any param or value not listed.
  const EVENTS = {
    // at: which username form (AOTY-110): the intro's, the one under a chart, or a chart page's
    // error state.
    intro_submit: {outcome: OUTCOMES, at: ["intro", "chart", "state"]},
    first_visit_end: {result: ["painted", "none", "stalled", "late", "private", "error"]},
    // A first visit left while still waiting (AOTY-28): the stage only.
    wait_abandoned: {stage: ["queued", "reading", "building", "dating"]},
    group_loaded: {group_size: "count"},
    // "content" and "shape" are the share image's #1 | top 3 | top 10 (AOTY-73, AOTY-74) and
    // square | story (AOTY-72).
    // "window" is the year's "in 2020 | since 2020" switch (AOTY-120): its value is all's "1"/"0".
    control_change: {control: ["view", "rank", "filter", "content", "shape", "window"],
                     value: ["poster", "list", "listener", "album", "weighted", "member", "everyone",
                             "top1", "top3", "top10", "square", "story", "1", "0"]},
    // A year picked in the heading's picker (AOTY-120): the year and its window, never whose page.
    year_pick: {year: "year", all: ["1", "0"]},
    // A page still being checked after 30 minutes offered something instead (AOTY-142): a finished year
    // or the groups prompt, and whether it was followed. Never which year or whose page.
    checking_nudge: {offer: ["year", "groups"]},
    checking_nudge_click: {offer: ["year", "groups"]},
    share_copy: {},
    // The system share sheet shared a page's link (AOTY-84): which page is never sent.
    share_native: {},
    // The share image's preview was opened (AOTY-98): nothing else, so previews that never share
    // can be counted against share_image.
    share_preview: {},
    // A share image went out (AOTY-70): its format and how, never whose page or which album.
    share_image: {format: ["top1_square", "top1_story", "top3_square", "top3_story", "top10_square", "top10_story"],
                  via: ["native", "download"]},
    // An owner saved their page's theme (AOTY-65): the theme id only, never whose page.
    theme_set: {theme: ["poster", "kamp", "strawberry-switchblade", "beach-house", "blackpink", "deep-purple",
                        "green-day", "foxy-brown", "golden-smog", "white-stripes", "tangerine-dream",
                        "yellow-magic-orchestra", "mint-royale", "the-blue-nile", "lavender-diamond", "gabbie",
                        "match1"]},
    // An owner saved their page's background (AOTY-96): the id only, never whose page.
    // tests/test_backgrounds.py keeps the list equal to common/backgrounds.py IDS.
    background_set: {background: ["none", "bokeh", "borealis", "chapel", "halation", "sparks", "wintermute"]},
    sign_in: {},
    // A groups prompt was followed, signing in or opening "start a group": the intro's line or the
    // one under a user's chart. Never whose chart.
    groups_prompt: {at: ["intro", "chart"]},
    group_create: {},
    member_add: {},
    member_remove: {},
    // Opting out (AOTY-49): never which group, and "on" is the block's new state.
    group_leave: {},
    group_leave_all: {},
    block_adds: {on: ["1", "0"]},
    kamp_click: {},
    // The eyebrow's link to the intro was followed from a chart page (AOTY-109).
    home_click: {},
    // An album's Last.fm link was followed (AOTY-43): no album, no user, nothing else.
    album_click: {},
    // The footer's "support kamp" link was followed (AOTY-111): nothing else.
    support_click: {},
  };

  // {type, path, group_id} for a pathname. Anything that isn't a chart is the intro, because
  // app.js sends every other path there.
  function template(pathname, base) {
    const rest = String(pathname || "").startsWith(base) ? pathname.slice(base.length) : null;
    // A year (four digits only) and "/all" are fine to send (AOTY-118); any other segment is never
    // copied, so a second name in the path can't leak.
    const u = rest === null ? null : rest.match(/^user\/[^/]+(?:\/(\d{4})(\/all)?)?\/?$/);
    if (u) return {type: "user", path: `${base}user/:name${u[1] ? `/${u[1]}${u[2] ? "/all" : ""}` : ""}`};
    const g = rest === null ? null : rest.match(/^group\/([^/]+)(?:\/(\d{4})(\/all)?)?\/?$/);  // + /all (AOTY-122)
    if (g) {
      const slug = g[1].toLowerCase(), year = g[2] ? `/${g[2]}${g[3] ? "/all" : ""}` : "";
      if (SLUG_RE.test(slug)) return {type: "group", path: `${base}group/${slug}${year}`, group_id: slug};
      return {type: "group", path: `${base}group/:id${year}`};
    }
    return {type: "intro", path: base};
  }

  // The referrer, without anything that could name someone: another site's is cut to its origin
  // (browsers mostly do that already), one of the toy's pages is templated, and any query string
  // is dropped.
  function templateReferrer(ref, origin, base) {
    if (!ref) return "";
    let url;
    try { url = new URL(ref); } catch (_) { return ""; }
    if (url.origin !== origin) return `${url.origin}/`;
    if (url.pathname.startsWith(base)) return `${origin}${template(url.pathname, base).path}`;
    return `${origin}${url.pathname}`;
  }

  // The page-level fields, applied with gtag('set') so every hit carries them.
  function pageFields(pathname, origin, base, referrer) {
    const t = template(pathname, base);
    const fields = {
      page_location: `${origin}${t.path}`,
      page_title: TITLES[t.type],
      page_referrer: referrer,
      content_group: "aoty",
      page_type: t.type,
    };
    // Set even when empty, so a group page that moves to a bad slug doesn't keep the old one.
    fields.group_id = t.group_id || "";
    return fields;
  }

  // The event's params with anything unlisted removed, or null for an event that isn't listed.
  function clean(name, params) {
    if (!Object.prototype.hasOwnProperty.call(EVENTS, name)) return null;
    const spec = EVENTS[name], out = {};
    for (const [k, v] of Object.entries(params || {})) {
      const allowed = spec[k];
      if (allowed === "count") {
        if (Number.isInteger(v) && v >= 0 && v <= 1000) out[k] = v;
      } else if (allowed === "year") {  // AOTY-120: a year the app can chart, 1877 to well past now
        if (Number.isInteger(v) && v >= 1877 && v <= 2200) out[k] = v;
      } else if (Array.isArray(allowed) && allowed.includes(v)) {
        out[k] = v;
      }
    }
    return out;
  }

  // The intro's result (intro.outcome) as an OUTCOMES code.
  function outcomeCode(result, messages) {
    if (result && result.go) return "ok";
    const text = result && result.message;
    const key = Object.keys(messages || {}).find(k => messages[k] === text || filled(messages[k], text));
    return OUTCOMES.includes(key) ? key : "generic";
  }
  // A message with a number filled in for its "{n}" (intro.js historyLimit, AOTY-163): the number is never sent.
  function filled(template, text) {
    if (typeof template !== "string" || !template.includes("{n}") || typeof text !== "string") return false;
    const [head, tail] = template.split("{n}");
    return text.startsWith(head) && text.endsWith(tail) && /^\d+$/.test(text.slice(head.length, text.length - tail.length));
  }

  // A sign-in finished: this browser left for Last.fm (the pending mark) and api/me now names
  // someone. A page that comes back with ?signin=failed clears the mark without counting.
  const signInDone = (pending, me) => !!pending && !!me && typeof me.username === "string";

  const NOOP = {pageView() {}, setPage() {}, event() {}, introSubmit() {}, markSignIn() {}, checkSignIn() {}};

  // Consent Mode v2's default, before anything else: we use no ads, so the ad signals stay denied.
  const CONSENT_DEFAULT = {analytics_storage: "denied", ad_storage: "denied", ad_user_data: "denied",
                           ad_personalization: "denied"};

  // The live wrapper. deps: {id, base, win, loc, referrer, storage, inject, consent}; tests pass
  // stubs. consent: consent.js's kampConsent ({onChange(fn)}), or null.
  function create(deps) {
    const {id, base, win, loc, storage} = deps;
    if (!id) return NOOP;
    win.dataLayer = win.dataLayer || [];
    // gtag.js reads Arguments objects off the dataLayer, not arrays.
    function gtag() { win.dataLayer.push(arguments); }
    const referrer = templateReferrer(deps.referrer, loc.origin, base);
    const fields = () => pageFields(loc.pathname, loc.origin, base, referrer);
    let viewed = false, loaded = false;

    gtag("consent", "default", CONSENT_DEFAULT);
    gtag("js", new Date());
    gtag("set", fields());
    const config = {send_page_view: false};
    if (loc.hostname !== PROD_HOST) config.debug_mode = true;
    gtag("config", id, config);
    if (deps.consent && typeof deps.consent.onChange === "function") {
      deps.consent.onChange(state => {
        if (state === "granted" && !loaded) {
          loaded = true;
          gtag("consent", "update", {analytics_storage: "granted"});
          deps.inject(GTAG_URL + encodeURIComponent(id));
        } else if (state === "denied" && loaded) {
          gtag("consent", "update", {analytics_storage: "denied"});  // gtag stays, but stops measuring
        }
      });
    }

    const store = (fn) => { try { return fn(); } catch (_) { return null; } };
    function event(name, params) {
      const p = clean(name, params);
      if (p) gtag("event", name, p);
    }
    return {
      // Once per page load, after routing.
      pageView() {
        if (viewed) return;
        viewed = true;
        gtag("set", fields());
        gtag("event", "page_view");
      },
      // After a replaceState that changes the path: a rename's new slug, a name's casing.
      setPage() { gtag("set", fields()); },
      event,
      // The intro form's answer (intro.outcome's result, or a cleanName refusal as {message}).
      introSubmit(result, messages, at = "intro") {
        event("intro_submit", {outcome: outcomeCode(result, messages), at});
      },
      markSignIn() { store(() => storage.setItem(SIGNIN_KEY, "1")); },
      // After api/me answers: counts a sign-in this browser started, once.
      checkSignIn(me, failed) {
        const pending = store(() => storage.getItem(SIGNIN_KEY));
        if (!pending) return;
        if (failed || signInDone(pending, me)) store(() => storage.removeItem(SIGNIN_KEY));
        if (!failed && signInDone(pending, me)) event("sign_in");
      },
    };
  }

  const api = {TITLES, OUTCOMES, EVENTS, NOOP, CONSENT_DEFAULT, template, templateReferrer, pageFields, clean, outcomeCode,
               signInDone, create};
  if (typeof module !== "undefined" && module.exports) module.exports = api;

  if (typeof document !== "undefined") {
    const meta = name => {
      const m = document.querySelector(`meta[name="${name}"]`);
      return m ? m.content : "";
    };
    root.aotyStats = create({
      id: meta("aoty-ga"),
      base: meta("aoty-base"),
      win: root,
      loc: root.location,
      referrer: document.referrer,
      storage: (() => { try { return root.sessionStorage; } catch (_) { return null; } })(),
      consent: root.kampConsent || null,  // consent.js runs first (index.html's script order)
      inject(src) {
        const s = document.createElement("script");
        s.async = true;
        s.src = src;
        document.head.appendChild(s);
      },
    });
  }
})(typeof window !== "undefined" ? window : globalThis);

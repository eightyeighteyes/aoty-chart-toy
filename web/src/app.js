// The user page (AOTY-21), ported from M0's build_page.py PAGE_SCRIPT.
//
// kamp.fm serves this shell for every path under the base (AOTY-15), so routing happens here:
//   <base>user/<name>   fetch <base>data/users/<lowercased name>/<year>[/all]/chart.json and render it
//   anything else       a username box (AOTY-23 replaces it with the intro page)
// The CSP allows no inline script and no inline handlers, so everything lives in this file
// and the cover fallback is an event listener, not an onerror attribute.
(() => {
  "use strict";

  const BASE = document.querySelector('meta[name="aoty-base"]').content;
  // The placeholder product name (scripts/build_shell.py NAME) and the page's own title.
  const NAME = document.querySelector('meta[name="aoty-name"]').content;
  const TITLE = document.title;
  // The year a page means when nothing names one: the default year from the clock, in UTC (year.js,
  // AOTY-116), not a build-time constant, because nothing deploys on Jan 1. Fixed for the page's life.
  const years = globalThis.aotyYear;  // web/src/year.js, loaded first
  const YEAR = years.defaultYear(years.now(document));
  const pageLoad = globalThis.aotyPageLoad;  // web/src/pageload.js, loaded first (AOTY-118)
  const stylePick = globalThis.aotyStylePick;  // web/src/stylepick.js, loaded first (AOTY-128)

  // The page's year and window from its path (AOTY-118): user/<name>/<year>[/all]. Routing has
  // already rewritten a bare or junk path to its canonical form, so this is always a real year.
  function routeWindow() {
    const rest = location.pathname.startsWith(BASE) ? location.pathname.slice(BASE.length) : "";
    const r = years.parseRoute(rest, years.now(document));
    return {year: r.year || YEAR, all: !!r.all};
  }
  const windowPath = w => `/${w.year}${w.all ? "/all" : ""}`;
  // Not the default year's listened chart: a past year, or a since-release window. Such a page has no
  // first-visit cover wall: range charts carry no covers, and the wall is a new user's recent plays.
  const isPastPage = () => { const w = routeWindow(); return w.all || w.year !== YEAR; };
  const yearSwitch = globalThis.aotyYearSwitch;  // web/src/yearswitch.js, loaded first (AOTY-130)
  // Set by the first year or window change in place, for the page's life: from then on a window with
  // no chart shows its panel in the chart's place only, and the page's theme, tools and background stay.
  let inPlaceMode = false;
  // A still-checking page's offer (AOTY-142): fv.nudgeOffer's answer once the check has slowed, shown in
  // the sub line until the page changes window or its top is all checked. lastComplete: the newest
  // status's (or group's) finished charts; a POST sync's status has none, so it's kept, not cleared.
  let nudge = null, nudgeShown = false, lastComplete = null;
  // serve_shell's preview can shorten the 30 minutes (its meta tag; build_shell never writes one).
  const CHECKING_FOR_MS = Number((document.querySelector('meta[name="aoty-checking-ms"]') || {}).content) || undefined;
  const intro = globalThis.aotyIntro;  // web/src/intro.js, loaded first
  const lf = globalThis.aotyLastfm;  // web/src/lastfm.js, loaded first (AOTY-43)
  const share = globalThis.aotyShare;  // web/src/share.js, loaded first (AOTY-84)
  // The share links' short host: aoty.kamp.fm on prod, empty elsewhere (build_shell --short-host).
  const SHORT = document.querySelector('meta[name="aoty-short"]').content;
  const fv = globalThis.aotyFirstVisit;  // web/src/firstvisit.js, loaded first
  const grp = globalThis.aotyGroup;  // web/src/group.js, loaded first (AOTY-51)
  const ge = globalThis.aotyGroupEdit;  // web/src/groupedit.js, loaded first (AOTY-52)
  const th = globalThis.aotyTheme;  // web/src/theme.js, loaded first (AOTY-65)
  // Analytics (web/src/kampstats.js, AOTY-38). An ad blocker may drop that file, and nothing it
  // does may ever break the page, so every call goes through here.
  const kampStats = globalThis.aotyStats;
  const track = (method, ...args) => { try { if (kampStats) kampStats[method](...args); } catch (_) {} };
  // The shared analytics choice (web/src/consent.js, AOTY-28): the footer lets every visitor
  // change it. Missing (blocked) means no analytics and no link.
  (() => {
    const consent = globalThis.kampConsent;
    try {
      if (!consent || !consent.enabled) return;
      document.getElementById("consent-choice").hidden = false;
      document.getElementById("consent-reopen").addEventListener("click", () => consent.reopen());
    } catch (_) { /* never break the page over the choice */ }
  })();
  const GROUP_REFRESH_MS = 60000;  // a group page re-reads its chart while members load
  const GROUP_WATCH_MS = 5000;  // and every 5 s after an edit, or while its first chart is pressed
  const API_TIMEOUT_MS = 10000;
  const USERNAME_RE = intro.USERNAME_RE;
  const LOOKUP_TIMEOUT_MS = 10000;
  const CHART_VERSION = 1;
  // Rankings (user decision 2026-11-25, AOTY-63): By Track is gone. A user page, and a member's
  // view of a group, is By Play only (album plays); a group's everyone view picks By Listener
  // (the default), By Play or Weighted.
  const BY_PLAY = "ranked by album plays: track plays divided by the album's track count (singles left out)";
  const GROUP_MODES = {
    listener: "ranked by how many members played them, then album plays (singles left out)",
    album: BY_PLAY,
    weighted: "ranked by album plays per listener (albums with 3 or more listeners, singles left out)",
  };

  const poster = document.querySelector(".poster");
  const $ = id => document.getElementById(id);
  const esc = s => String(s).replace(/[&<>"']/g,
      c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
  const num = (x, digits = 0) => x.toLocaleString("en-US",
      {minimumFractionDigits: digits, maximumFractionDigits: digits});

  // Placeholder text size, in % of the tile's width: big for short names, smaller for
  // long ones, and never so big that the longest word overflows (~0.6em per character).
  function nameSize(name) {
    const longest = Math.max(1, ...String(name).split(/\s+/).map(w => w.length));
    const bySize = name.length <= 10 ? 16 : name.length <= 22 ? 12 : 9;
    return Math.min(bySize, 130 / longest).toFixed(1);
  }

  // A cover failed to load: try the next URL in data-fallbacks (other Last.fm sizes, then the
  // Cover Art Archive), and when none are left, swap in the artist-name tile.
  function coverFallback(img) {
    const rest = (img.dataset.fallbacks || "").split(" ").filter(Boolean);
    if (rest.length) {
      img.dataset.fallbacks = rest.slice(1).join(" ");
      img.src = rest[0];
      return;
    }
    const tile = document.createElement("div");
    tile.className = img.className + " noart";
    const name = tile.appendChild(document.createElement("span"));
    name.textContent = img.dataset.artist;
    name.style.setProperty("--fs", nameSize(img.dataset.artist));
    img.replaceWith(tile);
  }
  // Image errors don't bubble, so listen in the capture phase. Registered before any cover
  // exists: covers are only created by render(), after this script has run.
  document.addEventListener("error", e => {
    const t = e.target;
    if (t instanceof HTMLImageElement && "artist" in t.dataset) coverFallback(t);
  }, true);

  // alt="": every cover is inside its album's link, whose label already names it (AOTY-43).
  // A followed album link (AOTY-43), counted with nothing about which. Delegated, so it survives
  // every re-render's innerHTML. auxclick: a middle-click opens a tab without a click event.
  // (A context-menu "open in new tab" can't be seen.)
  const albumClick = e => {
    if (e.type === "auxclick" && e.button !== 1) return;
    if (e.target instanceof Element && e.target.closest("a.lf")) track("event", "album_click");
  };
  $("ranking").addEventListener("click", albumClick);
  $("ranking").addEventListener("auxclick", albumClick);
  // The eyebrow's link back to the intro (AOTY-109), counted the same way.
  const homeClick = e => {
    if (e.type === "auxclick" && e.button !== 1) return;
    track("event", "home_click");
  };
  $("home-link").addEventListener("click", homeClick);
  $("home-link").addEventListener("auxclick", homeClick);

  // The footer's "support kamp" link (AOTY-111), counted with no params, middle-click included.
  const supportClick = e => {
    if (e.type === "auxclick" && e.button !== 1) return;
    track("event", "support_click");
  };
  $("support-link").addEventListener("click", supportClick);
  $("support-link").addEventListener("auxclick", supportClick);

  function cover(a, cls) {
    if (a.art) return `<img class="${cls}" src="${esc(a.art)}" alt="" loading="lazy" `
        + `data-fallbacks="${esc(a.fallbacks.join(" "))}" data-artist="${esc(a.artist)}">`;
    return `<div class="${cls} noart"><span style="--fs:${nameSize(a.artist)}">${esc(a.artist)}</span></div>`;
  }

  // One cover, loaded off-screen (AOTY-66): the first of urls that loads, as the <img> itself (so
  // it's fetched once and can go straight on the page), or null when every URL failed. cors: a CORS
  // request, so its pixels can be read (AOTY-65's theme). Shared with AOTY-67's cover palette.
  function loadCover(urls, {cors = false} = {}) {
    return new Promise(resolve => {
      const next = i => {
        if (i >= urls.length) return resolve(null);
        const img = new Image();
        if (cors) img.crossOrigin = "anonymous";
        img.decoding = "async";
        img.onerror = () => next(i + 1);
        img.onload = async () => {
          img.onload = img.onerror = null;
          // decode() can reject for an image that loaded fine (Firefox): loaded is loaded.
          if (img.decode) { try { await img.decode(); } catch (_) { /* still shown */ } }
          if (img.naturalWidth > 0) resolve(img); else next(i + 1);
        };
        img.src = urls[i];
      };
      next(0);
    });
  }

  // A user page's one ranking (By Play): the album plays it sorts by, plus the plays behind them.
  function score(a) {
    return `<b>${num(a.score, 1)}</b> album plays · ${num(a.plays)} plays`;
  }

  // Group pages (AOTY-51), as M0's page: one dot per member, the first `listeners` filled (a
  // count, not who), above the stats; not on the small #11+ tiles. groupTotal is every member,
  // still-loading and unavailable ones included, as M0 counted the whole server.
  let groupTotal = 0, groupWho = "";
  function dots(a) {
    if (!groupTotal) return "";
    let s = "";
    for (let i = 0; i < groupTotal; i++) s += `<span class="dot${i < a.listeners ? " on" : ""}"></span>`;
    // Decoration inside the album's link: its label carries the count (AOTY-43).
    return `<div class="dots" aria-hidden="true">${s}</div>`;
  }
  // M0's score words: for one member it's their own album plays, not the group's. By Listener's
  // score is album plays too: the listeners it sorts by first lead the stats line.
  function groupScore(a, mode) {
    if (groupWho) return `<b>${num(a.score, 1)}</b> album plays by ${esc(groupWho)}`;
    if (mode === "weighted") return `<b>${num(a.score, 1)}</b> plays per listener`;
    return `<b>${num(a.score, 1)}</b> album plays`;
  }
  // The stats line: user pages as before; group pages lead with listeners, worded per place.
  function stats(a, mode, place) {
    if (!groupTotal) return score(a);
    const t = groupTotal, n = `<b>${a.listeners}</b>`;
    const lead = place === "hero" ? `${n} of ${t} listeners` : place === "card" ? `${n} listeners`
        : place === "tile" ? `${n}/${t}` : `${n}/${t} listeners`;
    return `${lead} · ${groupScore(a, mode)}`;
  }
  const names = a => `<div class="album">${esc(a.album)}</div><div class="artist">${esc(a.artist)}</div>`;

  // Each album is one link to its Last.fm page (AOTY-43; Last.fm's API terms, 2.7), the whole
  // card, tile or row (user, 2026-11-25). A new tab, with no referrer: the path names the user.
  // The label replaces the content for screen readers, so it carries the rank and the stats too
  // (the hero's wording, the fullest); aria-describedby is skipped on links by some of them.
  // "lastfm" is the album's Last.fm name; charts built before AOTY-43 have only the root title.
  function albumLink(a, cls, mode, extra = "") {
    const href = lf.albumUrl(a.artist, a.lastfm || a.album);
    const said = stats(a, mode, "hero").replace(/<[^>]*>/g, "");  // already escaped text
    const label = `${esc(`#${a.rank}, ${a.album} by ${a.artist} on last.fm`)}, ${said}, opens in a new tab`;
    return `<a class="lf ${cls}" href="${esc(href)}" target="_blank" rel="noopener noreferrer" `
        + `aria-label="${label}"${extra}>`;
  }

  // One ranking's poster view and list view.
  function renderRanking(chart, rows, mode) {
    if (!rows.length) {
      const line = grp.checkingLine(chart);
      const wait = line ? ` ${line}` : "";
      const whose = chart.kind === "group" ? `the ${esc(chart.name)} group` : esc(chart.display_name);
      return `<p class="empty">No ${chart.year} albums in ${whose}'s scrobbles yet.${wait}</p>`;
    }
    const [top, rest, more] = [rows[0], rows.slice(1, chart.featured), rows.slice(chart.featured)];
    const bg = top.art ? ` style="--hero-art:url(&quot;${esc(top.art)}&quot;)"` : "";
    const hero = `${albumLink(top, "hero", mode, bg)}${cover(top, "art")}<div>
        <div class="crown">#1</div>${names(top)}${dots(top)}
        <div class="stats">${stats(top, mode, "hero")}</div>
      </div></a>`;
    const cards = rest.map((a, i) => `<li>${albumLink(a, "card", mode, ` style="--i:${i + 1}"`)}
        <div class="art-wrap">${cover(a, "art")}<span class="rank">${a.rank}</span></div>
        <div class="meta">${names(a)}${dots(a)}<div class="stats">${stats(a, mode, "card")}</div></div>
      </a></li>`).join("");
    const tiles = more.map(a => `<li>${albumLink(a, "tile", mode)}
        <div class="art-wrap">${cover(a, "art")}<span class="tile-rank">${a.rank}</span></div>
        <div class="tile-meta">${names(a)}<div class="stats">${stats(a, mode, "tile")}</div></div>
      </a></li>`).join("");
    const moreSection = more.length ? `<section class="more"><h2>${chart.featured + 1}–${rows.length}</h2>
        <ol class="more-grid">${tiles}</ol></section>` : "";
    const list = rows.map((a, i) => `<li>${albumLink(a, `row${i ? "" : " first"}`, mode, ` style="--i:${i}"`)}
        <span class="row-rank">${a.rank}</span>${cover(a, "row-art")}
        <div class="row-meta">${names(a)}</div>
        <div class="row-numbers">${dots(a)}<div class="stats">${stats(a, mode, "row")}</div></div>
      </a></li>`).join("");
    return `<div class="view-poster">${hero}<ol>${cards}</ol>${moreSection}</div>
      <ol class="list view-list">${list}</ol>`;
  }

  function renderChart(chart) {
    // No chart while a new window loads (AOTY-130): the switches stay on screen, so a click lands here.
    if (!chart) return;
    $("ranking").classList.remove("switching");  // the new window's chart replaces the dimmed one
    if (chart.kind === "group") return renderGroup(chart);
    // One ranking, By Play: no switch (charts built before AOTY-63 also carry "track", unused).
    const mode = "album";
    $("rank-switch").hidden = true;
    const rows = (chart.rankings.album || []).map(([i, s], k) => ({...chart.albums[i], score: s, rank: k + 1}));
    const who = chart.display_name;
    const refocus = nudgeFocused();
    $("sub").textContent = `Top ${rows.length} albums released in ${chart.year} that ${who} played, ${BY_PLAY}.`;
    const span = pendingSpan(chart);
    if (span) $("sub").appendChild(span);
    if (refocus) focusNudge();
    $("ranking").innerHTML = renderRanking(chart, rows, mode);
  }

  // ---- the still-checking offer (AOTY-142) ------------------------------------------------------
  //
  // The sub line's pending span: what's still loading or being checked, or, once a check has run 30
  // minutes, the offer (copy by the Brand Guardian): "still checking older albums… · your 2024 is
  // ready" (a link that switches the page's year in place), or "· compare with friends while you wait"
  // (to the groups prompt below the chart). The sub line isn't a live region: the banner stays the
  // page's one (AOTY-24), so the offer appears quietly.
  function pendingSpan(chart) {
    const wait = visitWait ? grp.waitLine(visitWait, Date.now()) : "";  // a refused visit's turn (AOTY-158)
    // The refresh's one count (AOTY-160): the same N of M the banner's rebuild line shows.
    const loading = chart.kind === "group"
      ? [grp.loadingLine(chart, wait, loadingNow(chart)), visitNote].filter(Boolean) : [];  // AOTY-163's note
    const span = document.createElement("span");
    span.className = "pending";
    if (nudge && chart.pending_top > 0) {
      span.append(` ${[...loading, "still checking older albums…"].join(" · ")} · `, nudgeLink(chart, nudge));
      return span;
    }
    const text = [...loading, grp.checkingLine(chart)].filter(Boolean).join(" · ");
    if (!text) return null;
    span.textContent = ` ${text}`;
    return span;
  }

  function nudgeLink(chart, offer) {
    const a = document.createElement("a");
    a.id = "nudge-link";
    a.className = "nudge";
    if (offer.kind === "groups") {
      a.href = "#groups-cta";
      a.textContent = "compare with friends while you wait";
    } else {
      const group = chart.kind === "group";
      const whose = group ? "the group's" : "your";
      const route = group ? {kind: "group", slug: groupId} : {kind: "user", name: routeName()};
      a.href = `${BASE}${years.routePath({...route, year: offer.year, all: offer.all})}${location.search}`;
      a.textContent = `${whose} ${offer.year} is ready`;
      a.setAttribute("aria-label", `${whose} ${offer.year} is ready, switch to ${whose} ${offer.year} chart`);
      a.dataset.route = JSON.stringify({...route, year: offer.year, all: offer.all});
    }
    return a;
  }

  // The sub line is rebuilt on every repaint: keep a keyboard user's focus on the offer.
  const nudgeFocused = () => !!document.activeElement && document.activeElement.id === "nudge-link";
  const focusNudge = () => { const a = $("nudge-link"); if (a) a.focus(); };

  $("sub").addEventListener("click", e => {
    const a = e.target.closest("#nudge-link");
    if (!a || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // new tabs as usual
    e.preventDefault();
    if (a.dataset.route) {
      track("event", "checking_nudge_click", {offer: "year"});
      switchWindow(JSON.parse(a.dataset.route));  // in place (AOTY-130); its setPage, no year_pick
      return;
    }
    const cta = $("groups-cta");
    if (cta.hidden) return;  // the prompt went (signed out, writes off) since the offer
    track("event", "checking_nudge_click", {offer: "groups"});
    cta.scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
    cta.focus({preventScroll: true});
  });

  // The offer, once per window: complete is the user's (status) or group's (GET api/groups) finished
  // charts. Past pages only: the default year's page keeps "still checking your top albums…".
  function offerNudge(complete) {
    if (nudgeShown || !current || !isPastPage()) return;
    const w = routeWindow();
    const groupsPrompt = routeGroup() === null && !$("groups-cta").hidden;
    const offer = fv.nudgeOffer({complete, year: w.year, all: w.all, groupsPrompt});
    if (!offer) return;
    nudge = offer;
    nudgeShown = true;
    track("event", "checking_nudge", {offer: offer.kind});
    const old = $("sub").querySelector(".pending"), fresh = pendingSpan(current);
    if (old && fresh) old.replaceWith(fresh); else if (fresh) $("sub").appendChild(fresh);
  }

  function resetNudge() {
    nudge = null;
    nudgeShown = false;
    lastComplete = null;
    groupCheckingSince = null;
    nudgeInfoAt = 0;
  }

  // Two pill switches, view (data-view) and ranking (data-rank), each remembered per browser.
  // Storage can be blocked, so fall back to the defaults quietly.
  function setupSwitch(attr, storageKey, onChange) {
    const buttons = document.querySelectorAll(`.switch button[data-${attr}]`);
    const values = [...buttons].map(b => b.dataset[attr]);
    function set(value) {
      poster.dataset[attr] = value;
      buttons.forEach(b => b.setAttribute("aria-pressed", String(b.dataset[attr] === value)));
      try { localStorage.setItem(storageKey, value); } catch (_) {}
    }
    buttons.forEach(b => b.addEventListener("click", () => {
      set(b.dataset[attr]);
      track("event", "control_change", {control: attr, value: b.dataset[attr]});
      if (onChange) onChange();
    }));
    let saved = null;
    try { saved = localStorage.getItem(storageKey); } catch (_) {}
    if (values.includes(saved)) set(saved);
  }

  // user: a chart's username. Its name then links to their page here, and a small "[last.fm]"
  // to their Last.fm profile, as Last.fm's API terms (2.7) ask (AOTY-43). Built node by node.
  // The same page's heading again (another year, a repaint) is updated in place (AOTY-130): #year-pick
  // is never recreated, so focus stays on it through a year change and every paint after.
  function heading(name, year, user) {
    $("home-link").textContent = NAME;  // the eyebrow's link to the intro stays (AOTY-109)
    const h1 = $("title");
    const same = h1.dataset.name === name && h1.dataset.user === (user || "");
    const button = $("year-pick");
    if (same && year && button && h1.contains(button)) {
      button.firstChild.nodeValue = String(year);
      button.setAttribute("aria-label", `pick a year, showing ${year}`);
      const page = h1.querySelector(".user-link");  // its href carries the window (userLinks)
      if (page) page.href = `${BASE}user/${encodeURIComponent(name)}${windowPath(routeWindow())}`;
      document.title = `${name}'s ${NAME} ${year} · a kamp toy`;
      return;
    }
    h1.dataset.name = name;
    h1.dataset.user = user || "";
    if (user) h1.replaceChildren(...userLinks(name, user, "title-lastfm"));
    else h1.textContent = name;
    if (year) {
      h1.appendChild(document.createElement("br"));
      // A user or group page's year opens the year picker (AOTY-120, AOTY-122).
      const pickable = routeGroup() !== null || routeName() !== null;
      const y = h1.appendChild(document.createElement(pickable ? "button" : "span"));
      y.className = "year";
      y.textContent = year;
      if (pickable) {
        y.type = "button";
        y.id = "year-pick";
        y.classList.add("year-pick");
        y.setAttribute("aria-haspopup", "dialog");
        y.setAttribute("aria-label", `pick a year, showing ${year}`);
        const svg = y.appendChild(document.createElementNS("http://www.w3.org/2000/svg", "svg"));
        svg.setAttribute("class", "year-caret");
        svg.setAttribute("aria-hidden", "true");
        svg.setAttribute("viewBox", "0 0 10 6");
        const path = svg.appendChild(document.createElementNS("http://www.w3.org/2000/svg", "path"));
        path.setAttribute("d", "M1 1l4 4 4-4");
      }
    }
    document.title = year ? `${name}'s ${NAME} ${year} · a kamp toy` : TITLE;
  }

  // [the name, linked to user's page here; " "; "[last.fm]", linked to their Last.fm profile in a
  // new tab, with no referrer (the path names whoever's page this is)]. User names are
  // USERNAME_RE's letters, so the path needs no escaping beyond encodeURIComponent.
  function userLinks(name, user, cls) {
    const page = document.createElement("a");
    page.className = "user-link";
    page.href = `${BASE}user/${encodeURIComponent(name)}${windowPath(routeWindow())}`;
    page.textContent = name;
    const wrap = document.createElement("span");
    wrap.className = cls;
    const profile = wrap.appendChild(document.createElement("a"));
    profile.href = intro.lastfmUserUrl(user);
    profile.target = "_blank";
    profile.rel = "noopener noreferrer";
    profile.textContent = "last.fm";
    profile.setAttribute("aria-label", `${name} on last.fm, opens in a new tab`);
    wrap.prepend("[");
    wrap.append("]");
    return [page, " ", wrap];
  }

  // A message panel, optionally with the username box. The footer's profile line goes: the
  // panel may be saying this Last.fm user doesn't exist.
  function state(title, text, withLookup) {
    // The page's background stays (AOTY-96): a group's "making" panel is redrawn on every poll,
    // and a stalled first visit is still the page. Pages that don't exist clear it themselves.
    if (inPlaceMode) {
      // After a year change in place (AOTY-130) the panel takes the chart's place only: the theme, the
      // tools and the footer stay. The page has no chart now, so no ranking switch or member filter.
      noChartTheme();
      chartlessControls();
    } else {
      clearTheme();
      $("controls").hidden = true;
      $("footer-user").hidden = true;
    }
    $("sub").textContent = "";
    // A user page with no chart has nothing to share. Group pages decide in showGroupTools, which
    // runs after their states, so a passing error there never loses the share button.
    if (routeName() !== null) pageTools(null);
    const box = document.createElement("section");
    box.className = "state";
    box.appendChild(document.createElement("h2")).textContent = title;
    box.appendChild(document.createElement("p")).textContent = text;
    if (withLookup) box.appendChild(lookupForm());
    $("ranking").classList.remove("switching");
    $("ranking").replaceChildren(box);
  }

  // A page whose window has no chart to show, after a change in place (AOTY-130): the controls stay
  // where they are, but the ranking switch and the member filter have nothing to act on.
  function chartlessControls() {
    $("rank-switch").hidden = true;
    $("who-wrap").hidden = true;
  }

  // The username form on chart pages' error states: the intro's form, built in script.
  let lookupCount = 0;
  function lookupForm() {
    const id = `lookup-${++lookupCount}`;
    const form = document.createElement("form");
    form.className = "lookup";
    form.noValidate = true;
    const label = form.appendChild(document.createElement("label"));
    label.className = "lookup-label";
    label.htmlFor = `${id}-name`;
    label.textContent = "last.fm username";
    const row = form.appendChild(document.createElement("div"));
    row.className = "lookup-row";
    const input = row.appendChild(document.createElement("input"));
    Object.assign(input, {id: `${id}-name`, name: "user", type: "text", maxLength: 128, autocomplete: "username",
                          spellcheck: false});
    for (const [k, v] of [["autocapitalize", "none"], ["autocorrect", "off"], ["enterkeyhint", "go"],
                          ["aria-describedby", `${id}-msg`]]) input.setAttribute(k, v);
    const button = row.appendChild(document.createElement("button"));
    button.type = "submit";
    button.textContent = "press my chart";
    const msg = form.appendChild(document.createElement("p"));
    Object.assign(msg, {className: "lookup-msg", id: `${id}-msg`});
    msg.setAttribute("role", "status");
    msg.setAttribute("aria-live", "polite");
    bindLookup(form, "state");
    return form;
  }

  // Names this browser pressed a chart for (AOTY-110), so "ready to see your chart?" never shows
  // under the visitor's own chart when they're signed out. A convenience only: storage can be
  // blocked or cleared, and then the panel just shows.
  const MINE_KEY = "aoty-mine";
  function mineNames() {
    try { return intro.readMine(localStorage.getItem(MINE_KEY)); } catch (_) { return []; }
  }
  function rememberMine(name) {
    try { localStorage.setItem(MINE_KEY, JSON.stringify(intro.remember(mineNames(), name))); } catch (_) {}
  }

  // Validate a name through the API (POST sync, which checks it with Last.fm and starts the
  // sync the visitor wants anyway), then go to its chart in Last.fm's casing. The chart page
  // POSTs again; that answers "in_progress" and queues nothing. intro.js has the rules.
  // at: which form, for intro_submit (AOTY-110): "intro", "chart" (under a chart) or "state".
  function bindLookup(form, at = "intro") {
    const input = form.querySelector("input");
    const button = form.querySelector("button");
    const msg = form.querySelector(".lookup-msg");
    const label = button.textContent;
    let busy = false;

    function setBusy(on) {
      busy = on;
      button.setAttribute("aria-busy", String(on));
      button.setAttribute("aria-disabled", String(on));  // not disabled: that would drop focus
      button.textContent = on ? "pressing…" : label;
    }
    function fail(text) {
      setBusy(false);
      msg.textContent = text;
      input.setAttribute("aria-invalid", "true");
      input.focus();
      input.select();
    }
    // Back from a chart page can restore this page from the bfcache mid-"pressing…".
    window.addEventListener("pageshow", () => setBusy(false));
    input.addEventListener("input", () => {
      input.removeAttribute("aria-invalid");
      msg.textContent = "";
    });

    form.addEventListener("submit", async e => {
      e.preventDefault();
      if (busy) return;
      const clean = intro.cleanName(input.value);
      if (clean.error) {
        track("introSubmit", {message: intro.MESSAGES[clean.error]}, intro.MESSAGES, at);
        return fail(intro.MESSAGES[clean.error]);
      }
      setBusy(true);
      msg.textContent = "";
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), LOOKUP_TIMEOUT_MS);
      let status = 0, body = null;
      try {
        const res = await fetch(`${BASE}api/users/${clean.name}/sync`, {
          method: "POST", headers: {"content-type": "application/json"}, body: "{}",
          cache: "no-store", signal: ctl.signal,
        });
        status = res.status;
        try { body = await res.json(); } catch (_) { body = null; }  // e.g. a CloudFront 502 page
      } catch (_) {
        status = 0;  // offline, or the timeout
      } finally {
        clearTimeout(timer);
      }
      const result = intro.outcome(status, body, clean.name);
      track("introSubmit", result, intro.MESSAGES, at);
      if (result.go) {
        rememberMine(result.go);
        location.assign(`${BASE}user/${encodeURIComponent(result.go)}`);
        return;
      }
      fail(result.message);
    });
  }

  // The front door: the bare base path, and any path that isn't a chart (sent to the base).
  function showIntro() {
    if (location.pathname !== BASE) {
      try { history.replaceState(null, "", BASE); } catch (_) {}
    }
    document.title = TITLE;
    clearBackground();
    clearTheme();
    $("intro-year").textContent = String(years.introYear(years.now(document)));
    poster.hidden = true;
    $("intro").hidden = false;
    bindLookup($("intro-form"));
  }

  // The username in <base>user/<name>, or null for any other path.
  function routeName() {
    const path = location.pathname;
    if (!path.startsWith(BASE)) return null;
    const m = path.slice(BASE.length).match(/^user\/([^/]+)(?:\/[^/]*){0,2}\/?$/);  // + /<year>[/all]
    if (!m) return null;
    try { return decodeURIComponent(m[1]); } catch (_) { return ""; }
  }

  // The user's chart.json for the route's year and window (AOTY-119's paths): the chart, null when
  // there's none yet (404), or throws. Every chart has a year in its path (AOTY-126).
  async function loadChart(lower) {
    const w = routeWindow();
    const res = await fetch(`${BASE}data/users/${lower}${windowPath(w)}/chart.json`, {cache: "no-cache"});
    if (res.status === 404) return null;
    const chart = res.ok ? await res.json() : null;
    if (!chart || chart.version !== CHART_VERSION || chart.username !== lower) throw new Error("bad chart");
    return chart;
  }

  // The page's one chart, painted on load and again in place when a sync brings a newer one.
  // current is the chart on screen (it ranks something); loadedAt is the generated_at of the
  // last chart.json fetched, shown or not (a first visit's charts rank nothing for a while).
  let current = null, loadedAt = null, switchesReady = false;

  // Once per page, for user and group pages alike: a second setup would add every click
  // listener twice.
  function setupSwitchesOnce() {
    if (switchesReady) return;
    switchesReady = true;
    setupSwitch("view", "aoty-view");
    setupSwitch("rank", "aoty-rank", () => renderChart(current));
    // The share image's #1 | top 3 (AOTY-73) and square | story (AOTY-72): remembered per viewer,
    // made ahead like the rest. AOTY-72's one switch saved "top1_story": that's the story shape.
    try {
      if (localStorage.getItem("aoty-card-shape") === null && localStorage.getItem("aoty-card-format") === "top1_story") {
        localStorage.setItem("aoty-card-shape", "story");
      }
      localStorage.removeItem("aoty-card-format");
    } catch (_) {}
    setupSwitch("content", "aoty-card-content", () => renderShare());
    setupSwitch("shape", "aoty-card-shape", () => renderShare());
  }

  function paint(chart, raw, lower) {
    // Last.fm's casing in the address bar, but only a name that is this user's.
    const display = typeof chart.display_name === "string" && chart.display_name.toLowerCase() === lower
        ? chart.display_name : lower;
    chart.display_name = display;
    if (display !== raw) {
      try { history.replaceState(null, "", `${BASE}user/${encodeURIComponent(display)}${windowPath(routeWindow())}${location.search}`); } catch (_) {}
      track("setPage");
    }
    const repaint = current !== null;
    if (!repaint && firstView) track("event", "first_visit_end", {result: "painted"});
    // The page's background stays (AOTY-96): themeForChart, below, makes it calmer and gives it
    // the #1's colours.
    current = chart;
    noteFloor(chart.earliest_year);
    heading(display, chart.year, lower);
    renderWindow();
    $("controls").hidden = false;
    pageTools({kind: "user", id: display, name: display});
    const updated = new Date(chart.generated_at);
    profileLine(display, isNaN(updated) ? ""
        : updated.toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"}));
    setupSwitchesOnce();
    if (repaint) {
      // In place: keep the scroll position, and don't replay the entrance animations.
      const y = window.scrollY;
      $("ranking").classList.add("no-anim");
      renderChart(chart);
      window.scrollTo(0, y);
    } else {
      // A new window's first paint after a change in place (AOTY-130) comes in with the entrance
      // animation, where the visitor already is.
      const y = window.scrollY;
      renderChart(chart);
      if (inPlaceMode) window.scrollTo(0, y);
    }
    themeForChart(chart, lower, repaint || inPlaceMode);  // a new window settles into its colours
  }

  // The footer's line about this page's user (AOTY-29): a link to their Last.fm profile, as
  // Last.fm's API terms ask of pages showing profile data, and when the chart was built. Built
  // node by node (never innerHTML) in a line of its own: the credits beside it are static HTML.
  function profileLine(name, updated) {
    const line = $("footer-user");
    const link = document.createElement("a");
    link.href = intro.lastfmUserUrl(name);
    link.textContent = name;
    line.replaceChildren(link, " on last.fm", ...(updated ? [` · updated ${updated}`] : []));
    line.hidden = false;
  }

  // Every user chart fetch goes through one loader (AOTY-118): an answer from an older load never paints.
  const userLoader = pageLoad.createLoader({fetchChart: () => loadChart(routeName().toLowerCase()), onChart: () => {}});

  async function showUser(raw) {
    const lower = raw.toLowerCase();
    heading(raw, routeWindow().year);
    renderWindow();
    if (!USERNAME_RE.test(lower)) {
      state("that isn't a last.fm username", "they're letters, numbers, dots, dashes and underscores. try another?", true);
      return;
    }
    profileLine(raw, "");  // the URL's casing until a chart brings Last.fm's
    paintRememberedTheme({kind: "user", id: lower});  // no dark flash before a light page's chart arrives (AOTY-75)
    startRememberedBackground({kind: "user", id: lower});  // its engine starts loading now (AOTY-96)
    await loadUserWindow(raw);
  }

  // The route's window of a user's page: its chart (or its "making" panel), then the watcher. On a
  // load, and again for each year or window changed in place (AOTY-130).
  let userWatch = null;  // watchSync's handle for the window on screen
  async function loadUserWindow(raw) {
    const lower = raw.toLowerCase();
    let chart;
    const gen = userLoader.generation + 1;  // the load below's
    try {
      const got = await userLoader.load(routeWindow());
      if (got.stale) return;  // a later load owns the page now
      chart = got.chart;
    } catch (_) {
      if (!userLoader.isCurrent(gen)) return;
      state("couldn't load this chart", "check your connection, or try again in a minute.", false);
      return;
    }
    loadedAt = chart ? chart.generated_at : null;
    if (fv.isFirstVisit(chart)) {
      current = null;
      showFirstVisit(raw);
      themeForPage({kind: "user", id: lower}, chart);  // the owner can pick while the chart is pressed (AOTY-65)
    } else {
      paint(chart, raw, lower);
    }
    userWatch = watchSync(lower, async () => {
      const got = await userLoader.load(routeWindow());
      const fresh = got.stale ? null : got.chart;
      if (!fresh || fresh.generated_at === loadedAt) return;
      loadedAt = fresh.generated_at;
      // A chart that ranks nothing yet leaves the first-visit view up. The first one that ranks
      // something paints like any first paint, entrance animation included.
      if (!fv.isFirstVisit(fresh)) paint(fresh, raw, lower);
    });
  }

  // ---- first visit (AOTY-24) ----------------------------------------------------------------
  //
  // While a new user's first chart is pressed: a dim wall of the covers they played most
  // recently (sync's preview, from status), and what's been found so far. The progress line is
  // the banner, so the page keeps its one live region.
  let firstView = null;

  function showFirstVisit(name) {
    if (inPlaceMode) {
      chartlessControls();  // a window changed in place keeps the page's tools (AOTY-130)
      pageTools(null);  // nothing to share yet
    } else {
      clearTheme();
      $("controls").hidden = true;
    }
    const w = routeWindow();
    $("sub").textContent = isPastPage()
      ? `making ${name}'s ${w.year} chart${w.all ? ", every play since" : ""}. it takes a few minutes: we read `
        + `${w.all ? "those years'" : "that year's"} scrobbles, then check every album's release year with musicbrainz.`
      : `making ${name}'s first chart. it takes a few minutes: we read the year's `
        + "scrobbles, then check every album's release year with musicbrainz.";
    const box = document.createElement("section");
    box.className = "firstvisit";
    const queue = box.appendChild(queueBlock());
    const sofar = box.appendChild(document.createElement("p"));
    sofar.className = "fv-sofar";
    const note = box.appendChild(document.createElement("p"));
    note.className = "fv-note";
    note.textContent = "counting every play this year, whatever year the album came out.";
    note.hidden = true;
    const wall = box.appendChild(document.createElement("div"));  // rows of covers (fillWall)
    wall.className = "wall";
    wall.setAttribute("aria-hidden", "true");  // decoration: the numbers above carry the meaning
    wall.hidden = true;  // until its first cover has loaded (fillWall)
    $("ranking").classList.remove("switching");
    $("ranking").replaceChildren(box);
    firstView = {box, queue, sofar, note, wall, walled: false};
    wallPixels = [];  // the background takes the wall's colours (AOTY-67), from this wall on
  }

  // The request line (AOTY-26): the place in line, this page's address with a copy button, and
  // an estimated wait once there's a measured one. Hidden until the status has a position. Not
  // a live region: the banner announces the position, at most once a minute.
  function queueBlock() {
    const block = document.createElement("div");
    block.className = "fv-queue";
    block.hidden = true;
    const caller = block.appendChild(document.createElement("p"));
    caller.className = "fv-caller";
    const link = block.appendChild(document.createElement("p"));
    link.className = "fv-link";
    const wait = block.appendChild(document.createElement("p"));
    wait.className = "fv-wait";
    const copy = block.appendChild(document.createElement("button"));
    copy.type = "button";
    copy.className = "fv-copy";
    copy.textContent = "copy link";
    copy.addEventListener("click", () => {
      track("event", "share_copy");
      copyLink(copy, block.querySelector(".fv-url"), queueUrl());
    });
    return block;
  }

  // The link to a page (AOTY-84): {kind: "user" | "group", id}. Short on prod, else the page's
  // own address, never with a query.
  // Every link carries the page's year and window (AOTY-121); a member's link is their page for the same.
  const linkFor = target => share.shareUrl({origin: location.origin, base: BASE, short: SHORT, ...routeWindow(), ...target});
  // The first visit's queue line names the page's link, in the casing the address bar shows.
  const queueUrl = () => linkFor({kind: "user", id: routeName() || ""});

  // Copy url; with no clipboard (an insecure context, or permission refused), select urlText
  // instead. Says which happened through say(text) (default: the button's own label).
  // The status rail (index.html .tool-rail): the tool bar's messages, in a box of fixed height, so
  // none ever moves a button. A confirmation fades RAIL_FADE_MS after it shows; an error stays until
  // the next message, since it says why a pick was undone (or holds the link to copy by hand).
  // onClear runs once a faded message is gone. Any new message, "" included, cancels a fade.
  const RAIL_FADE_MS = 5000, RAIL_FADE_OUT_MS = 600;
  const railTimers = new Map();
  function railSay(el, text, {fade = false, onClear = null} = {}) {
    clearTimeout(railTimers.get(el));
    el.classList.remove("fading");
    el.textContent = text;
    if (!fade || !text) return;
    railTimers.set(el, setTimeout(() => {
      el.classList.add("fading");
      railTimers.set(el, setTimeout(() => {
        el.textContent = "";
        el.classList.remove("fading");
        if (onClear) onClear();
      }, RAIL_FADE_OUT_MS));
    }, RAIL_FADE_MS));
  }

  async function copyLink(button, urlText, url, say = null) {
    const label = button.textContent;
    const tell = say || (t => { button.textContent = t; });
    try {
      await navigator.clipboard.writeText(url);
      tell(say ? "link copied." : "copied");
    } catch (_) {
      if (urlText) {
        const range = document.createRange();
        range.selectNodeContents(urlText);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
      }
      tell(say ? "couldn't copy it, so the link is selected: copy it from there." : "selected: copy it");
    }
    if (!say) setTimeout(() => { button.textContent = label; }, 2500);
  }

  function updateQueue(position, waitSeconds) {
    const q = firstView.queue;
    q.hidden = !position;
    if (!position) return;
    const lines = fv.queueLines(position, queueUrl(), waitSeconds);
    q.querySelector(".fv-caller").textContent = lines.caller;
    const shown = queueUrl().replace(/^https?:\/\//, "");
    const [before, after] = lines.link.split(shown);
    const link = q.querySelector(".fv-link");
    const url = document.createElement("span");
    url.className = "fv-url";
    url.textContent = shown;
    link.replaceChildren(before, url, after);
    const wait = q.querySelector(".fv-wait");
    wait.textContent = lines.wait;
    wait.hidden = !lines.wait;
  }

  function updateFirstVisit(s, position = null) {
    if (!firstView || !firstView.box.isConnected) return;
    updateQueue(position, s.queue && s.queue.wait_s);
    const text = fv.soFar(s);
    firstView.sofar.textContent = text;
    firstView.note.hidden = !text;
    if (!isPastPage() && !firstView.walled && Array.isArray(s.wall) && s.wall.length) {
      firstView.walled = true;
      fillWall(firstView.wall, s.wall);
    }
  }

  // Only covers that loaded go on the wall (AOTY-66, user decision 2026-11-25): each is added at
  // the end as it arrives, so the tiles already there never move, and fades in with wall-in. Covers
  // that fail every URL, and albums with no cover, never show: no blanks, no broken images, no
  // artist-name tiles. The wall stays hidden until its first cover lands. A burst of arrivals (a
  // warm cache) staggers by its place in the burst, as the chart's cards do.
  const WALL_BURST_MS = 400;
  // The first WALL_COLOUR_COVERS load with CORS, once, and also colour the background (AOTY-67). A
  // cover whose CORS request fails still goes on the wall through a plain load; it just doesn't colour.
  const WALL_COLOUR_COVERS = 6;
  async function wallCover(urls, colours) {
    if (!colours) return loadCover(urls);
    const img = await loadCover(urls, {cors: true});
    if (!img) return loadCover(urls);
    const px = coverPixels(img);
    if (px) wallCoverPixels(px);
    return img;
  }
  function fillWall(wall, entries) {
    let burst = 0, last = -Infinity, loaded = 0;
    const sources = fv.wallSources(entries);
    // Rows that each drift at their own pace (AOTY-68). Loaded covers go round-robin, so the rows
    // grow evenly and a failed cover just shortens them all a little.
    const rows = Array.from({length: fv.wallRows(sources.length)}, (_, k) => {
      const row = wall.appendChild(document.createElement("ul"));
      const {seconds, reverse} = fv.drift(k);
      row.className = "wall-row";
      row.style.setProperty("--drift-s", `${seconds}s`);
      row.style.setProperty("--drift-dir", reverse ? "alternate-reverse" : "alternate");
      return row;
    });
    sources.forEach((urls, n) => {
      wallCover(urls, n < WALL_COLOUR_COVERS).then(img => {
        if (!img || !wall.isConnected) return;  // a newer first-visit view, or the chart, replaced it
        const now = performance.now();
        if (now - last > WALL_BURST_MS) burst = 0;
        last = now;
        img.className = "wall-art";
        img.alt = "";  // decoration: the wall is aria-hidden
        const li = document.createElement("li");
        li.style.setProperty("--i", String(burst++));
        li.appendChild(img);
        rows[loaded++ % rows.length].appendChild(li);
        wall.hidden = false;
      });
    });
  }

  // A loaded cover's pixels, drawn small (32x32), or null when the browser won't let us read them
  // (a tainted canvas: the host didn't allow CORS after all). Shared by AOTY-65's "album of the
  // year" and the aurora.
  function coverPixels(img) {
    if (!img) return null;
    try {
      const c = document.createElement("canvas");
      c.width = c.height = 32;
      const ctx = c.getContext("2d", {willReadFrequently: true});
      ctx.drawImage(img, 0, 0, 32, 32);
      return ctx.getImageData(0, 0, 32, 32).data;
    } catch (_) {
      return null;
    }
  }

  // ---- the page's background (AOTY-67, AOTY-77, AOTY-96) ------------------------------------
  //
  // One of kamp's ported backgrounds (backgrounds.js, build_shell.BACKGROUNDS) fills the viewport
  // behind a user's or a group's page: the page's own, stored server-side (a new page starts with
  // a random one; pages from before AOTY-96 have none). It shows from a first visit on and stays
  // behind the built chart, calmer there (CHART_STRENGTH) and coloured by the #1 cover; on a first
  // visit, by the wall's covers. A preview's ?bg=<id> wins over the page's own.
  //
  // setBackdrop(id) is the one way in: the same id keeps what's on screen (a poll never remounts
  // WebGL), another fades the old one out and mounts the new, null fades it out. backdropGen is
  // bumped by every change, so an engine file that arrives after the page wanted something else
  // never mounts. Each page decides: the intro and pages that don't exist set null; state() leaves
  // it alone (a group's "making" panel is redrawn on every poll).
  //
  // The canvas sits at z-index -1, under body's in-flow content but over the root's background,
  // and html.has-aurora makes body's own background transparent so it shows. That class stays until
  // the fade-out ends: removed earlier, body's background would hide the canvas at once.
  const bgs = globalThis.aotyBg;  // web/src/backgrounds.js, loaded first
  const BACKDROP_FADE_MS = 600;
  const CHART_STRENGTH = 0.6;  // behind a built chart: the art comes first (user decision 2026-11-28)
  // Read once at boot: routing rewrites the address, and not always keeping its query.
  const BG_OVERRIDE = (() => { try { return new URLSearchParams(location.search).get("bg") || ""; } catch (_) { return ""; } })();
  let backdrop = null;  // on screen: {id, canvas, instance}
  let backdropWant = null, backdropGen = 0, backdropStrength = 1, backdropPalette = null;
  let wallPixels = [], wallFeed = 0;

  // The page's own background (an id, or "none"), unless a preview names another.
  function pageBackdrop(id) {
    if (bgs) setBackdrop(bgs.pick({ids: bgs.ids(), override: BG_OVERRIDE, saved: id}));
  }

  function setBackdrop(id) {
    if (!bgs) return;
    const want = id && bgs.ids().includes(id) ? id : null;
    if (want === backdropWant) return;
    backdropWant = want;
    const gen = ++backdropGen;
    if (backdrop && backdrop.id !== want) dropBackdrop();
    if (!want || backdrop) return;
    bgs.load(want).then(engine => {
      if (gen !== backdropGen || !engine || backdrop) return;  // the page moved on, or the file failed
      mountBackdrop(want, engine);
    });
  }

  function pageColors() {
    const css = getComputedStyle(document.documentElement);
    return {bg: css.getPropertyValue("--bg").trim(), accent: css.getPropertyValue("--accent").trim()};
  }

  function mountBackdrop(id, engine) {
    const canvas = document.createElement("canvas");
    canvas.className = "aurora";
    canvas.setAttribute("aria-hidden", "true");
    document.body.prepend(canvas);
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const shown = {id, canvas, instance: null};
    const onLost = () => {
      if (backdrop !== shown) return;
      backdropWant = null;  // a later setBackdrop of the same id mounts afresh
      dropBackdrop(true);
    };
    const instance = engine.mount(canvas, {...pageColors(), reducedMotion, onLost});
    if (!instance) { canvas.remove(); return; }  // no WebGL: the page stays as it always was
    shown.instance = instance;
    backdrop = shown;
    if (instance.setStrength) instance.setStrength(backdropStrength);
    if (backdropPalette) instance.setPalette(backdropPalette);
    document.documentElement.classList.add("has-aurora");
    requestAnimationFrame(() => canvas.classList.add("on"));  // fades in
  }

  // Fade out, then take it down (and its WebGL context). lost: the context is gone already.
  function dropBackdrop(lost = false) {
    const old = backdrop;
    backdrop = null;
    if (!old) return;
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      old.instance.destroy();
      old.canvas.remove();
      if (!backdrop) document.documentElement.classList.remove("has-aurora");
    };
    if (lost) return finish();
    old.canvas.addEventListener("transitionend", finish, {once: true});
    setTimeout(finish, BACKDROP_FADE_MS + 300);  // reduced motion has no transition to end
    old.canvas.classList.remove("on");
  }

  // Full strength on a first visit, calmer behind a built chart.
  function setBackdropStrength(built) {
    const s = built ? CHART_STRENGTH : 1;
    if (s === backdropStrength) return;
    backdropStrength = s;
    if (backdrop && backdrop.instance.setStrength) backdrop.instance.setStrength(s);
  }

  // A palette lands only on a real change (backgrounds.paletteChanged), so a warm cache's six
  // covers make one surge, not six. Kept for an engine that mounts later.
  function setBackdropPalette(colors) {
    if (!colors || !bgs || !bgs.paletteChanged(backdropPalette, colors)) return;
    backdropPalette = colors;
    if (backdrop) backdrop.instance.setPalette(colors);
  }

  // A first visit: the wall covers' pixels, recomputed once per burst of arrivals.
  function wallCoverPixels(px) {
    if (!firstView || !firstView.box.isConnected) return;
    wallPixels.push(px);
    clearTimeout(wallFeed);
    wallFeed = setTimeout(feedWall, WALL_BURST_MS);
  }
  function feedWall() {
    wallFeed = 0;
    if (!bgs || current || !wallPixels.length) return;  // the chart's #1 colours it now
    const all = new Uint8ClampedArray(wallPixels.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of wallPixels) { all.set(p, at); at += p.length; }
    const {colors, source} = bgs.extractPalette(all, pageColors().accent);
    if (source === "art") setBackdropPalette(colors);
  }

  // A built chart: the #1 cover's colours (a group's By Listener #1, as "album of the year"),
  // through the same one CORS load the theme uses. No cover, or one that won't read, keeps the
  // colours it has.
  let backdropCoverKey = "";
  async function chartBackdropPalette(chart) {
    const urls = topCovers(chart);
    const key = urls[0] || "";
    if (!bgs || !key || key === backdropCoverKey) return;
    backdropCoverKey = key;
    const px = await topCoverPixels(urls);
    if (!px || key !== backdropCoverKey) return;
    const {colors, source} = bgs.extractPalette(px, pageColors().accent);
    if (source === "art") setBackdropPalette(colors);
  }

  // The page's colours changed (a theme): the background paints its own --bg.
  function backdropColors() {
    if (backdrop) backdrop.instance.setColors(pageColors());
  }

  // ---- whose background (AOTY-96) -----------------------------------------------------------
  //
  // As the theme's (below): the page's saved background comes from chart.json, the status API (a
  // first visit) or GET api/groups/<id>, and the owner's pick wins until its save lands, so a poll
  // never undoes it. The last one a page had is remembered per viewer (aoty-bg:<kind>:<id>), so its
  // engine starts loading before chart.json arrives.
  const validBg = id => (bgs && bgs.ids().includes(id) ? id : "none");
  // The shared picker state (web/src/stylepick.js, AOTY-128). Its stored value ("none" included) is
  // null until chart.json or a status says.
  const bgPick = stylePick.createStylePicker({
    fallback: "none",
    storageKey: target => `aoty-bg:${target.kind}:${target.id}`,
    savePath: target => bgs.savePath(target),
    body: id => ({background: id}),
    apiCall: (...a) => apiCall(...a),
    saveMs: () => THEME_SAVE_MS,
    onRollback: savedId => { pageBackdrop(savedId || "none"); markBackgroundPills(); },
    onSaved: () => markBackgroundPills(),
    say: (text, opts) => railSay($("style-msg"), text, opts),
    track: id => track("event", "background_set", {background: id}),
    onSignedOut: () => { me = null; renderAccount(); },
    savedText: "background saved. everyone sees it now.",
    failText: "couldn't save the background. try again in a minute.",
    errors: {
      signed_out: "you're signed out. sign in again to change the background.",
      not_owner: "only this page's owner can change its background.",
      no_chart: "one moment: your page is still being set up. try again in a few seconds.",
      writes_off: "background changes are switched off for now. the page keeps its background.",
      "not your group": "only this group's owner can change its background.",
      "no such group": "this group isn't here any more.",
      groups_unavailable: "background changes are switched off for now. the group keeps its background.",
    },
  });

  function startRememberedBackground(target) {
    pageBackdrop(validBg(bgPick.recall(target)));
  }

  // A user's or a group's page, whatever its chart's state (called with themeForPage).
  // With no chart yet (a first visit, a group's first build), nothing is known from it: the
  // remembered head start stays until the status (or GET groups/<id>) says.
  function backgroundForPage(target, chart) {
    if (bgPick.setTarget(target)) bgPick.setSaved(null);  // a new page: its stored value is unknown again
    const built = !!chart && !(target.kind === "user" && fv.isFirstVisit(chart));
    // After a year change in place (AOTY-130) the background only ever calms for a built chart: a
    // window with none yet keeps what's on screen, so nothing outside the chart moves.
    if (built || !inPlaceMode) setBackdropStrength(built);
    if (chart) {
      bgPick.setSaved(validBg(chart.background));
      bgPick.remember(target, bgPick.saved);
    }
    if (bgPick.picked || bgPick.saved) pageBackdrop(bgPick.picked || bgPick.saved);
    if (built) chartBackdropPalette(chart);
    markBackgroundPills();
  }

  // The status API (a user) or GET api/groups/<id> (a group) carries the stored background too:
  // newer than a chart.json the restyle hasn't reached, and the only source before any chart.
  function backgroundFromStatus(s) {
    if (!s) return;
    const id = bgPick.fromStatus(validBg(s.background));
    if (id === null) return;
    pageBackdrop(id);
    markBackgroundPills();
  }

  // Off a page (the intro, a user or group that doesn't exist): no background.
  function clearBackground() {
    bgPick.reset(null);
    setBackdrop(null);
  }

  // ---- sync on visit (AOTY-22) ------------------------------------------------------------
  //
  // Ask for a sync (the API answers a running sync or the 10-minute cooldown without queueing),
  // then poll the status: every 2 s, backing off to 5 s, every 30 s while release years are
  // checked, and by place while waiting in line (AOTY-26; see queuedPollMs), pausing while the tab
  // is hidden.
  // When the chart builder writes a newer chart, onNewChart repaints it in place. Nothing here
  // ever blocks the chart: errors only show a quiet line. A throttled or busy status (429/503)
  // is retried with a back-off, not given up on: a queued crowd is exactly when that happens.
  const POLL_FIRST_MS = 2000, POLL_MAX_MS = 5000, POLL_DATING_MS = 30000;
  // While in line the pace goes by place (firstvisit.queuedPollMs): the normal back-off near the
  // front, 8-10 s in a short line, 20-25 s in a crowd. POLL_QUEUED_MS is a throttled poll's floor.
  const POLL_QUEUED_MS = 20000, POLL_RETRY_MAX_MS = 60000, RETRIES_MAX = 10;
  // The watch only counts once the sync has left the queue: a long wait in line isn't a stall.
  const WATCH_FOR_MS = 10 * 60 * 1000, DATING_FOR_MS = 2 * 60 * 1000;
  // A stalled first visit keeps watching quietly this long, every POLL_DATING_MS, so its "this page
  // will catch up on its own" is true (AOTY-79: never send people away to come back).
  const STALLED_WATCH_MS = 30 * 60 * 1000;

  // The banner: #banner-msg is the page's one polite live region and changes only with the
  // stage; the counts beside it change on every poll and are hidden from screen readers.
  // shown (AOTY-160): words to show instead of msg, hidden from screen readers, while msg keeps speaking
  // visually hidden. In line, msg is the place announced at most once a minute and shown is this poll's,
  // the number the request line and the tab title carry.
  function say(msg, detail = "", shown = "") {
    const box = $("banner"), live = $("banner-msg"), seen = $("banner-shown");
    if (live.textContent !== msg) live.textContent = msg;
    live.classList.toggle("quiet", !!shown);
    seen.textContent = shown;
    seen.hidden = !shown;
    $("banner-detail").textContent = detail;
    box.classList.toggle("show", !!(msg || shown));
  }

  // wait_abandoned (AOTY-28): the stage a first visit was still waiting in when the page went away,
  // sent once, on pagehide (gtag flushes by beacon). Null once it ends or a chart shows.
  let waitingStage = null, abandonSent = false;
  window.addEventListener("pagehide", () => {
    if (current || !waitingStage || abandonSent) return;
    abandonSent = true;
    track("event", "wait_abandoned", {stage: waitingStage});
  });

  // Returns {stop}: a year or window changed in place (AOTY-130) stops the old window's watcher. Every
  // step after an await checks `stopped`, since routeWindow() reads the address, which names the new
  // window by then.
  function watchSync(lower, onNewChart) {
    // A first visit keeps watching through the release-year checks, even once its chart shows,
    // because that's when most of it fills in.
    const firstSession = current === null;
    const progress = fv.makeProgress();
    const queue = fv.makeQueue();
    const baseTitle = document.title;
    let delay = POLL_FIRST_MS, timer = null, stopped = false, datingSince = null, watchFrom = null, retries = 0;
    let stalledSince = null, lateUntil = 0;
    // Keep checking (AOTY-133): when this watcher started polling quietly for a chart still being
    // filled in (firstvisit.checkingNext); null until then.
    let checkingSince = null;
    const onVisible = () => {
      if (!document.hidden && !stopped && timer === null) schedule(0);
    };
    const stop = msg => {
      stopped = true;
      waitingStage = null;
      clearTimeout(timer);
      timer = null;
      document.removeEventListener("visibilitychange", onVisible);
      say(msg || "");
      if (!current) document.title = baseTitle;  // a painted chart set its own title
    };
    // A chart still being filled in keeps the page watching quietly instead of stopping
    // (firstvisit.checkingNext, AOTY-133). Reads `current`: showWindow (AOTY-130) stops this watcher
    // before it resets that, so it's always this window's chart.
    const keepChecking = reason => {
      const next = fv.checkingNext({reason, chart: current, since: checkingSince, now: Date.now(),
                                    forMs: CHECKING_FOR_MS});  // fmt: skip
      if (!next) return false;
      checkingSince = next.since;
      delay = next.ms;
      say("");
      if (next.slow) offerNudge(lastComplete);  // past 30 minutes: offer something instead (AOTY-142)
      schedule(next.ms);
      return true;
    };
    const quiet = () => { if (!keepChecking("failure")) stop("Couldn't update right now."); };
    const schedule = ms => { if (!stopped && !document.hidden) timer = setTimeout(tick, ms); };
    const timedOut = () => watchFrom !== null && Date.now() - watchFrom > WATCH_FOR_MS;
    // Covers on their way (AOTY-152): while the chart on screen was written before its cover lookups,
    // poll every few seconds, quietly, even where the watcher would stop, until the second write lands.
    // Set per status in handle(); null when there's nothing to wait for.
    let coversMs = null;
    const coversWait = () => {
      if (coversMs === null) return false;
      say("");
      schedule(coversMs);
      return true;
    };

    async function maybeRefresh(s) {
      const built = s.chart_built_at || 0;
      const have = loadedAt ? Date.parse(loadedAt) / 1000 : 0;
      if (built > have) {
        try { await onNewChart(); } catch (_) {}
      }
    }

    // Still nothing ranked: the wall, the progress line, and a clear end when there's no more
    // to wait for. True when it handled the status.
    function handleFirstVisit(s) {
      if (current) return false;
      if (stalledSince !== null) return stalledWatch(s);
      const inLine = s.stage === "queued";
      const place = queue(s, Date.now());
      const position = inLine ? place.position : null;
      updateFirstVisit(s, position);
      const end = fv.firstVisitEnd(s, timedOut());
      if (end) {
        track("event", "first_visit_end", {result: end});
        const [title, text] = fv.endMessage(end, routeWindow().year, s, isPastPage());
        state(title, text, false);
        if (end === "stalled" || end === "late") {
          // Not an end after all: the chart keeps pressing, so keep watching, quietly (AOTY-79). A late
          // chart (AOTY-143) is watched for as long as its request can still run: 6 hours past the sync.
          stalledSince = Date.now();
          lateUntil = end === "late" ? (s.finished_at ? s.finished_at * 1000 : Date.now()) + fv.LATE_MAX_MS : 0;
          waitingStage = null;  // the wait is over as far as wait_abandoned goes
          say("");
          document.title = baseTitle;
          schedule(POLL_DATING_MS);
          return true;
        }
        stop("");
        return true;
      }
      if (s.stage === "idle") { gaveUp(); stop(""); return true; }
      waitingStage = s.stage;
      const {live, detail, percent} = progress(s);
      // In line, the banner shows this poll's place, the request line's and the title's (AOTY-160), and
      // announces it at most once a minute; after, progress.
      if (position) say(place.live, "", fv.callerBanner(position)); else say(live, detail);
      document.title = fv.tabTitle(baseTitle, position, percent);
      delay = fv.queuedPollMs(s) ?? Math.min(Math.round(delay * 1.5), POLL_MAX_MS);
      schedule(delay);
      return true;
    }

    // After a stall: the panel stays; handle()'s maybeRefresh paints a chart that ranks something
    // over it. A turn to "none" says so instead; after STALLED_WATCH_MS it stops quietly.
    function stalledWatch(s) {
      if (fv.firstVisitEnd(s, false) === "none") {
        track("event", "first_visit_end", {result: "none"});
        state(...fv.endMessage("none", routeWindow().year, s, isPastPage()), false);
        stop("");
        return true;
      }
      if (Date.now() - stalledSince > STALLED_WATCH_MS) {
        // A late chart keeps being looked for, every 5 minutes, while its request can still run (AOTY-143).
        if (Date.now() < lateUntil) { schedule(fv.CHECKING_SLOW_MS); return true; }
        stop("");
        return true;
      }
      schedule(POLL_DATING_MS);
      return true;
    }

    // The sync is over but there's still no chart to show (first visit): say so, don't wait on.
    function gaveUp(reason) {
      if (current) return;
      if (firstView) track("event", "first_visit_end", {result: reason === "private" ? "private" : "error"});
      if (reason === "private") {
        clearBackground();  // nothing of theirs to show (AOTY-96)
        state("this profile is private", "its last.fm listening isn't public, so there's nothing for us to read.", false);
      } else {
        state("couldn't build a chart this time", "something went wrong reading the scrobbles. try again in a few minutes.", false);
      }
    }

    async function handle(s) {
      if (stopped) return;
      noteFloor(s.earliest_year);
      if (typeof s.registered_year === "number") pageRegistered = s.registered_year;
      renderWindow();
      const w = routeWindow();
      // (A year before anyone scrobbled is renderWindow's: its note wins, and routing already made it since release.)
      if (typeof s.registered_year === "number" && w.year < s.registered_year && w.year >= years.FIRST_SCROBBLE_YEAR) {
        // Before the user's first scrobble (AOTY-118): listened that year can only be empty, so the
        // page opens on since release, and says why in one quiet line (a reload keeps it: it follows
        // from the route). In place (AOTY-130), replacing this history entry.
        if (!w.all) {
          stop("");
          switchWindow({kind: "user", name: routeName(), year: w.year, all: true}, {push: false, force: true});
          return;
        }
        const note = $("year-note");
        note.textContent = `you weren't scrobbling yet in ${w.year}, so this counts every play since`;
        note.hidden = false;
      }
      themeFromStatus(s);
      backgroundFromStatus(s);  // AOTY-96
      if (watchFrom === null && s.stage !== "queued") watchFrom = Date.now();
      await maybeRefresh(s);
      if (stopped) return;
      checkingSince = fv.checkingReset(s.stage, checkingSince);  // a sync moving again starts it over
      if (Array.isArray(s.complete)) lastComplete = s.complete;  // the user's finished charts (AOTY-142)
      if (s.stage === "error") { gaveUp(s.reason); return current ? quiet() : stop(""); }
      if (handleFirstVisit(s)) return;
      coversMs = fv.coversPollMs({chart: current, now: Date.now()});  // after the repaint: the chart on screen
      if (s.stage === "idle" && coversWait()) return;
      if (s.stage === "idle") return keepChecking("idle") || stop("");
      // A first session keeps its progress line (and its quarters) once the chart shows.
      const [msg, detail] = firstSession ? Object.values(progress(s)) : fv.describe(s);
      say(msg, detail);
      if (s.stage === "dating") {
        datingSince = datingSince || Date.now();
        if (!firstSession && Date.now() - datingSince > DATING_FOR_MS && coversWait()) return;
        if (!firstSession && Date.now() - datingSince > DATING_FOR_MS) return keepChecking("dating_cap") || stop("");
        delay = POLL_DATING_MS;
      } else if (fv.queuedPollMs(s) !== null) {
        delay = fv.queuedPollMs(s);
      } else {
        delay = Math.min(Math.round(delay * 1.5), POLL_MAX_MS);
      }
      if (coversMs !== null) delay = Math.min(delay, coversMs);
      if (timedOut()) {
        if (coversWait()) return;
        if (current && keepChecking("timeout")) return;
        gaveUp();
        return stop("");
      }
      schedule(delay);
    }

    async function tick() {
      timer = null;
      if (stopped) return;
      if (document.hidden) return;  // visibilitychange resumes it
      let res;
      try {
        const w = routeWindow();
        res = await fetch(`${BASE}api/users/${lower}/status?year=${w.year}${w.all ? "&all=1" : ""}`, {cache: "no-store"});
      } catch (_) { return stopped ? undefined : quiet(); }
      if (stopped) return;
      if (res.status === 404) return stop("");
      if (res.status === 429 || res.status === 503) {
        // Throttled or briefly unavailable: wait longer and ask again, without a word.
        if (++retries > RETRIES_MAX) return quiet();
        delay = Math.min(Math.max(delay * 2, POLL_QUEUED_MS), POLL_RETRY_MAX_MS);
        return schedule(delay);
      }
      if (!res.ok) return quiet();
      let s;
      try { s = await res.json(); } catch (_) { return stopped ? undefined : quiet(); }
      retries = 0;
      await handle(s);
    }

    document.addEventListener("visibilitychange", onVisible);

    say(current ? "Checking for new scrobbles…" : progress({stage: "queued"}).live);
    (async () => {
      let res, body = null;
      try {
        res = await fetch(`${BASE}api/users/${lower}/sync`, {
          method: "POST", headers: {"content-type": "application/json"}, cache: "no-store",
          body: JSON.stringify({year: routeWindow().year, all: routeWindow().all}),
        });
      } catch (_) { return stopped ? undefined : quiet(); }
      try { body = await res.json(); } catch (_) { body = null; }
      if (stopped) return;
      if (res.status === 404) {
        if (!current) { clearBackground(); state("we couldn't find that last.fm user", "check the spelling and try again.", true); }
        return stop("");
      }
      // At capacity (AOTY-26): a new user hears why and when to come back. A chart on screen
      // just stays as it is.
      const refused = fv.refusal(res.status, body);
      if (refused) {
        if (!current) { clearBackground(); state(refused[0], refused[1], false); }
        return stop("");
      }
      if (!res.ok || !body || !body.status) return quiet();
      await handle(body.status);
    })();
    return {stop: () => { if (!stopped) stop(""); }};
  }

  // ---- group pages (AOTY-51) ---------------------------------------------------------------
  //   <base>group/<id>/<year>[/all]   fetch <base>data/groups/<id>/<year>[/all]/chart.json
  //   (lambdas/chart/group_core.py; AOTY-122). Every chart has a year in its path (AOTY-126).
  // Everyone's rankings come from the chart; picking a member re-ranks in group.js and is kept
  // in ?user= (replaceState, matched in any casing, unknown = everyone), as in M0.

  function routeGroup() {
    const path = location.pathname;
    if (!path.startsWith(BASE)) return null;
    const m = path.slice(BASE.length).match(/^group\/([^/]+)(?:\/[^/]*){0,2}\/?$/);  // + /<year> (AOTY-118)
    return m ? m[1].toLowerCase() : null;
  }

  // The ranking the switch shows (the page's, so the share image follows it too).
  const groupMode = () => (grp.MODES.includes(poster.dataset.rank) ? poster.dataset.rank : "listener");

  function renderGroup(chart) {
    const mode = groupMode();
    const who = grp.memberIndex(chart, $("who").value);
    const rows = grp.rows(chart, mode, who);
    groupTotal = chart.members.length + (chart.waiting || 0) + (chart.unavailable || 0);
    groupWho = who < 0 ? "" : chart.members[who];
    renderShare();  // a member's view also offers the member's own page (AOTY-84)
    // A member's view has one listener, so every mode is By Play: no switch (AOTY-63).
    $("rank-switch").hidden = who >= 0;
    // A member's view names them with their links, as a user page's heading does (AOTY-43).
    const whose = who < 0 ? [`${chart.name}'s members`] : userLinks(chart.members[who], chart.members[who], "sub-lastfm");
    const how = who < 0 ? GROUP_MODES[mode] : BY_PLAY;
    const refocus = nudgeFocused();
    $("sub").replaceChildren(`Top ${rows.length} albums released in ${chart.year} that `, ...whose, ` played, ${how}.`);
    const span = pendingSpan(chart);
    if (span) $("sub").appendChild(span);
    if (refocus) focusNudge();
    $("ranking").innerHTML = renderRanking(chart, rows, mode);
  }

  function groupPicklist(chart) {
    const select = $("who");
    const want = new URLSearchParams(location.search).get("user") || select.value;
    const options = [new Option("everyone", ""), ...chart.members.map(m => new Option(m, m))];
    select.replaceChildren(...options);
    const i = grp.memberIndex(chart, want);
    select.value = i < 0 ? "" : chart.members[i];
    $("who-wrap").hidden = false;
  }

  async function loadGroup(id) {
    const w = routeWindow();
    const res = await fetch(`${BASE}data/groups/${id}${windowPath(w)}/chart.json`, {cache: "no-cache"});
    // S3 behind CloudFront answers 403 for a missing key
    if (res.status === 404 || res.status === 403) return null;
    const chart = res.ok ? await res.json() : null;
    if (!grp.valid(chart, id)) throw new Error("bad chart");
    return chart;
  }

  // The group page's state (AOTY-52). One poller per page: every scheduled read carries the
  // generation it was made in, and a rename (which moves the group to a new id) or a delete bumps
  // it, so a read for the old id can never paint over the page.
  // groupInfo: GET api/groups/<id>'s answer; null once it said there's no such group; undefined
  // until it has been read.
  let groupId = null, groupInfo, groupGen = 0, groupTimer = null, groupWake = false, watch = null;
  let syncW = null;  // grp.syncWatch's state after this visit queued its members' syncs (AOTY-55)
  // A visit the group's claim rules refused (AOTY-158): visitWait is when the api said the next one can start
  // (epoch ms, for the sub line), visitTimer asks again then, visitDue holds a retry that fell due while the
  // tab was hidden. All three are per window: showWindow clears them with the generation.
  let visitWait = null, visitTimer = null, visitDue = null;
  // A visit refused because older years are paused (AOTY-163): grp.visitNote's line, "" otherwise. Per
  // window, cleared with the others.
  let visitNote = "";
  let createW = null;  // grp.createWatch's state after this visit asked for the window's chart (AOTY-136)
  // GET api/groups/<id>'s answer when the latest refresh fetched it, else null (AOTY-160): the banner and the
  // sub line both show loadingNow's "N of M still loading", the api's then, else the chart's waiting. Cleared
  // with the window (showWindow) and a rename, so a count never outlives the window it was read for.
  let groupLive = null;
  const loadingNow = chart => grp.loadingCount(chart, groupLive);
  // A group page's own clock for the still-checking offer (AOTY-142): it polls while pending anyway, so it
  // only needs when the top started being checked, and reads the group's finished windows at most every
  // CHECKING_SLOW_MS (a read of up to 50 members; never folded into the 60 s loop).
  let groupCheckingSince = null, nudgeInfoAt = 0;

  function groupHeading(name, year) {
    heading(name, year);
    document.title = `${name} · ${NAME} ${year} · a kamp toy`;
  }

  async function showGroup(id) {
    clearTheme();
    heading(NAME, "");
    if (!grp.ID_RE.test(id)) {
      state("there's no group here", "check the link you were given.", false);
      return;
    }
    groupId = id;
    paintRememberedTheme({kind: "group", id});  // no dark flash before a light group's chart (AOTY-76)
    startRememberedBackground({kind: "group", id});  // its engine starts loading now (AOTY-96)
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && groupWake) { groupWake = false; refreshGroup(); }
      if (!document.hidden && visitDue && visitDue.gen === groupGen) { const tries = visitDue.tries; visitDue = null; visitSync(tries); }
    });
    await meReady;
    await refreshGroup({first: true});
    if (groupInfo !== null) visitSync();
  }

  // A visit syncs the group's members (AOTY-55): once per window shown (AOTY-130), quietly. The api decides
  // who's due (each member's cooldown, the group's own, pause_syncs); a refusal changes nothing on the page,
  // except one that says when the next visit would be let through (AOTY-158): the sub line names the wait
  // while members are still loading, and the page asks once more then (at most VISIT_RETRIES times).
  // When it queued someone, keep re-reading while they sync. tries: the retries so far.
  async function visitSync(tries = 0) {
    const gen = groupGen;
    const r = await apiCall("POST", `groups/${groupId}/sync`, routeWindow());  // this page's window (AOTY-122)
    if (gen !== groupGen) return;  // renamed or deleted meanwhile: that page's poller is in charge
    visitNote = r.status === 200 ? grp.visitNote(r.body) : "";
    if (visitNote) {  // older years paused (AOTY-163): nothing queued or created, and no wait to retry on
      visitWait = null;
      scheduleGroup(0);  // repaint the sub line (or the panel) with it now; the refresh reschedules any watch
      return;
    }
    if (r.status === 200 && r.body && r.body.creating && !current) {
      // The builder was asked for this window's chart (AOTY-136): keep looking until it's there.
      createW = grp.createWatch(null, false, Date.now());
      if (!watch) scheduleGroup(createW.ms);
    }
    if (r.status === 200 && r.body && r.body.queued > 0) {
      visitWait = null;
      syncW = grp.syncWatch(null, undefined, Date.now());
      if (!watch) scheduleGroup(GROUP_REFRESH_MS);  // an edit's watch already looks every 5 s
      return;
    }
    const ms = r.status === 200 ? grp.retryAfterMs(r.body) : null;
    const stranded = !current || current.waiting > 0;  // members still loading, or no chart yet
    if (ms === null || !stranded) { visitWait = null; return; }
    visitWait = Date.now() + ms;
    if (current && !watch) scheduleGroup(0);  // repaint the sub line with the wait now
    if (tries >= grp.VISIT_RETRIES) return;
    clearTimeout(visitTimer);
    visitTimer = setTimeout(() => {
      if (gen !== groupGen) return;
      if (document.hidden) { visitDue = {gen, tries: tries + 1}; return; }  // visibilitychange resumes it
      visitSync(tries + 1);
    }, ms);
  }

  function scheduleGroup(ms) {
    clearTimeout(groupTimer);
    const gen = groupGen;
    groupTimer = setTimeout(() => {
      if (gen !== groupGen) return;
      if (document.hidden) { groupWake = true; return; }  // visibilitychange resumes it
      refreshGroup();
    }, ms);
  }

  // GET api/groups/<id>: {id, name, owner, members, ready, total}, null for no such group, or
  // undefined when it couldn't be read.
  async function loadGroupInfo(id) {
    const w = routeWindow();  // the members' states for this page's window (AOTY-122)
    const r = await apiCall("GET", `groups/${id}?year=${w.year}${w.all ? "&all=1" : ""}`);
    if (r.status === 200 && r.body && Array.isArray(r.body.members)) return r.body;
    return r.status === 404 ? null : undefined;
  }

  // Read the chart (and the group's own record when needed), paint, and decide when to look again.
  async function refreshGroup({first = false} = {}) {
    const gen = groupGen, id = groupId;
    clearTimeout(groupTimer);
    let chart, failed = false;
    try { chart = await loadGroup(id); } catch (_) { failed = true; }
    // The group's record: for the owner's edit controls, while watching an edit, and to tell a
    // group whose first chart isn't written yet from no group at all.
    const needInfo = !chart || watch || syncW || canWrite();
    const info = needInfo ? await loadGroupInfo(id) : groupInfo;
    if (gen !== groupGen) return;
    if (info !== undefined) groupInfo = info;
    groupLive = needInfo && info ? info : null;  // this refresh's count source, before anything paints
    if (groupInfo === null && !current) {
      clearBackground();  // AOTY-96
      state("there's no group here", "check the link you were given.", false);
      return hideGroupTools();
    }
    if (chart) {
      paintGroup(chart);
    } else if (!current) {
      // A chart is on screen through a rename (the new id's chart isn't written yet); otherwise
      // say what's happening.
      if (failed || !groupInfo) {
        state("we couldn't load this chart", "try again in a minute.", false);
      } else {
        const w = routeWindow();
        groupHeading(groupInfo.name, w.year);
        renderWindow();
        if (visitNote) {  // older years paused (AOTY-163): no chart is coming for this window yet
          const [title, text] = fv.refusal(503, {error: "history_paused"});
          state(title, text, false);
        } else state("making this group's chart…", w.all
          ? `it takes a few minutes: we read each member's plays since ${w.year}, then check every album's release year.`
          : "it takes a few minutes for new members: we read each one's year of scrobbles, then check every "
            + "album's release year.", false);
        themeForPage({kind: "group", id: groupId}, null);  // the owner can pick before the first chart
        if (!watch) startWatch(false);
      }
    }
    // The group's record carries the owner (who gets the picker) and its stored theme.
    if (info && themePick.target) { themeFromStatus(info); backgroundFromStatus(info); renderThemeTools(); }
    showGroupTools(first);
    let next = null;
    if (watch) {
      const r = ge.rebuild(watch, groupLive, chart || null, Date.now(), chart ? loadingNow(chart) : null);
      if (r.state === "done" || r.state === "timeout") { watch = null; say(""); } else { say(r.line); next = GROUP_WATCH_MS; }
    }
    if (next === null && chart && (chart.waiting || chart.pending)) next = GROUP_REFRESH_MS;
    if (syncW) {  // members re-syncing after this visit: no banner, the chart just repaints
      syncW = grp.syncWatch(syncW, info === undefined ? undefined : groupInfo, Date.now());
      if (syncW && next === null) next = GROUP_REFRESH_MS;
    }
    if (chart && chart.pending_top > 0 && isPastPage() && !nudgeShown) {
      const now = Date.now();
      groupCheckingSince = groupCheckingSince === null ? now : groupCheckingSince;
      if (now - groupCheckingSince >= (CHECKING_FOR_MS || fv.CHECKING_FOR_MS) && now - nudgeInfoAt >= fv.CHECKING_SLOW_MS) {
        nudgeInfoAt = now;
        loadGroupInfo(id).then(i => { if (gen === groupGen && i) offerNudge(i.complete); });
      }
    }
    if (createW) {  // a window being created (AOTY-136): until its chart arrives, or the time is up
      createW = grp.createWatch(createW, !!chart, Date.now());
      if (createW && next === null) next = createW.ms;
    }
    if (next !== null) scheduleGroup(next);
  }

  // Watch the chart rebuild after an edit (or a new group's first chart), in the banner.
  function startWatch(soon = true) {
    watch = {since: Date.now(), before: current ? current.generated_at : null};
    say("rebuilding the chart…");
    if (soon) scheduleGroup(GROUP_WATCH_MS);
  }

  // Once per page, however many windows it shows (AOTY-130): the member filter's listener and the
  // group_loaded event. first, below, is per window: a window changed in place paints like a load.
  let groupWired = false;
  function paintGroup(chart) {
    const first = current === null;
    current = chart;
    // The group's theme, on every view of it: a member's (?user=) only re-ranks the page.
    themeForPage({kind: "group", id: groupId}, chart, !first || inPlaceMode);
    noteFloor(chart.earliest_year);  // the members' earliest release year: the picker's floor (AOTY-116)
    groupHeading(groupInfo && groupInfo.id === chart.id ? groupInfo.name : chart.name, chart.year);
    renderWindow();
    $("controls").hidden = false;
    groupPicklist(chart);
    // Each member's Last.fm profile, as Last.fm's API terms (2.7) ask; built node by node.
    const line = $("footer-user");
    const parts = [];
    chart.members.forEach((m, i) => {
      const a = document.createElement("a");
      a.href = intro.lastfmUserUrl(m);
      a.textContent = m;
      parts.push(...(i ? [", ", a] : [a]));
    });
    line.replaceChildren(...parts, " on last.fm");
    line.hidden = false;
    if (!groupWired) {
      groupWired = true;
      track("event", "group_loaded",
            {group_size: chart.members.length + (chart.waiting || 0) + (chart.unavailable || 0)});
      setupSwitchesOnce();
      $("who").addEventListener("change", () => {
        const url = new URL(location.href);
        if ($("who").value) url.searchParams.set("user", $("who").value); else url.searchParams.delete("user");
        try { history.replaceState(null, "", url); } catch (_) {}
        // Never the member's name: whether someone was picked is all that's counted.
        track("event", "control_change", {control: "filter", value: $("who").value ? "member" : "everyone"});
        renderChart(current);
      });
    }
    if (first) {
      const y = window.scrollY;
      renderChart(chart);
      if (inPlaceMode) window.scrollTo(0, y);  // a window changed in place: where the visitor is
    } else {
      const y = window.scrollY;  // in place: no entrance animations, same scroll position
      $("ranking").classList.add("no-anim");
      renderChart(chart);
      window.scrollTo(0, y);
    }
  }

  // ---- the API, signed in (AOTY-52) ----------------------------------------------------------
  //
  // Writes are JSON with the session cookie; the JSON content type is what keeps other sites'
  // forms out, so there's never a form-post fallback. {status, body}: status 0 when the request
  // failed or timed out, body null when there was none (a 204, or a CloudFront error page).
  async function apiCall(method, path, body) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), API_TIMEOUT_MS);
    const opts = {method, cache: "no-store", credentials: "same-origin", signal: ctl.signal};
    if (method !== "GET") {
      opts.headers = {"content-type": "application/json"};
      opts.body = JSON.stringify(body || {});
    }
    try {
      const res = await fetch(`${BASE}api/${path}`, opts);
      let parsed = null;
      try { parsed = await res.json(); } catch (_) { parsed = null; }
      return {status: res.status, body: parsed};
    } catch (_) {
      return {status: 0, body: null};
    } finally {
      clearTimeout(timer);
    }
  }

  // A button busy with a request: aria-busy, not disabled, so focus stays put (as bindLookup).
  function busy(button, on, text) {
    if (on) button.dataset.label = button.textContent;
    button.setAttribute("aria-busy", String(on));
    button.setAttribute("aria-disabled", String(on));
    button.textContent = on ? text : button.dataset.label;
  }
  const isBusy = button => button.getAttribute("aria-busy") === "true";

  function formError(input, msg, text) {
    msg.textContent = text;
    input.setAttribute("aria-invalid", "true");
    input.focus();
    input.select();
  }
  function clearOnInput(input, msg) {
    input.addEventListener("input", () => { input.removeAttribute("aria-invalid"); msg.textContent = ""; });
  }

  // ---- who's signed in --------------------------------------------------------------------------
  //   me: {username, group_writes} signed in; null signed out; undefined unknown (api/me failed,
  //   or a 503 because the session keys can't be read: that is not "signed out").
  //   writesOn: whether group writes are on in this env (api/me says so either way).
  //   meLoaded: api/me has answered or failed, so me's undefined means "unknown", not "not yet".
  //   own: {user, value}, intro.ownChart's answer for that signed-in name (AOTY-110). A value for
  //   another name (a sign-out, then someone else) counts as pending.
  let me, writesOn = false, meLoaded = false, own = null;
  const canWrite = () => !!me && writesOn;

  async function loadMe() {
    const r = await apiCall("GET", "me");
    if (r.status === 200 && r.body && typeof r.body.username === "string") {
      me = {username: r.body.username};
      writesOn = !!r.body.group_writes;
    } else if (r.status === 401) {
      me = null;
      writesOn = !!(r.body && r.body.group_writes);
    } else {
      me = undefined;
    }
    meLoaded = true;
    renderAccount();
    if (canWrite()) loadGroupCount();
    if (me) loadOwnChart(me.username);
  }

  // Whether the signed-in visitor has a chart of their own: one status read per page load.
  async function loadOwnChart(user) {
    const r = await apiCall("GET", `users/${encodeURIComponent(user)}/status`);
    own = {user, value: intro.ownChart(r.status, r.body)};
    renderMakePrompt();
  }

  // Where a sign-in starts: back to this page, minus a failed sign-in's mark. startGroup comes
  // back with "start a group" open (?start=group, read by startGroupOnReturn).
  function signInHref(startGroup) {
    const here = new URL(location.href);
    here.searchParams.delete("signin");
    here.searchParams.delete("start");
    if (startGroup) here.searchParams.set("start", "group");
    return `${BASE}api/auth/start?next=${encodeURIComponent(here.pathname + here.search)}`;
  }
  // A sign-in link: counted when api/me says so (kampstats sign_in).
  function signInLink(a, startGroup) {
    a.href = signInHref(startGroup);
    return a;
  }
  for (const id of ["intro-signin", "groups-cta-signin"]) {
    $(id).addEventListener("click", () => track("markSignIn"));
  }
  $("intro-signin").addEventListener("click", () => track("event", "groups_prompt", {at: "intro"}));
  $("groups-cta-signin").addEventListener("click", () => track("event", "groups_prompt", {at: "chart"}));

  // How many groups the signed-in visitor has (owned plus others' they're in), or null until both
  // lists have answered. Shown on the "your groups" pill.
  let ownedCount = null, memberOfKnown = false;
  const groupCount = () => ownedCount === null || !memberOfKnown ? null : ownedCount + memberOf.length;
  function renderGroupCount() {
    const pill = $("account-groups");
    if (!pill) return;
    const n = groupCount();
    pill.textContent = n ? `your groups · ${n}` : "your groups";
  }
  async function loadGroupCount() {
    const [r, m] = await Promise.all([apiCall("GET", "me/groups"), apiCall("GET", "me/memberships")]);
    if (!canWrite()) return;
    if (r.status === 200 && r.body && Array.isArray(r.body.groups)) ownedCount = r.body.groups.length;
    if (m.status === 200 && m.body && Array.isArray(m.body.groups)) {
      memberOf = m.body.groups.filter(g => g && typeof g.id === "string");
      memberOfKnown = true;
    }
    renderGroupCount();
  }

  // The row under the top bar. Hidden while api/me is unknown, and where group writes are off
  // (group_writes): signing in would offer nothing there. Signed out: the sign-in pill and the line
  // saying why. Signed in: your name and the "your groups" pill.
  function renderAccount() {
    renderThemeTools();  // the theme picker is the page owner's (AOTY-65)
    renderGroupsPrompts();
    renderMakePrompt();  // every change of who's signed in comes through here (AOTY-110)
    const row = $("account-row");
    $("account").hidden = me === undefined || !writesOn;
    $("account-tag").hidden = me !== null;
    if (me === undefined) return row.replaceChildren();
    if (!me) {
      const a = signInLink(document.createElement("a"), false);
      a.className = "pill account-signin";
      a.textContent = "sign in with last.fm";
      a.addEventListener("click", () => track("markSignIn"));
      return row.replaceChildren(a);
    }
    const name = document.createElement("button");
    name.type = "button";
    name.className = "pill";
    name.id = "account-you";
    name.textContent = me.username;
    name.setAttribute("aria-haspopup", "dialog");
    name.addEventListener("click", () => openYou(name));
    const groups = document.createElement("button");
    groups.type = "button";
    groups.className = "pill";
    groups.id = "account-groups";
    groups.setAttribute("aria-haspopup", "dialog");
    groups.addEventListener("click", () => openMyGroups(groups, false));
    row.replaceChildren(name, groups);
    renderGroupCount();
  }

  // The intro's groups line and the prompt under a user's chart: signed out they sign in (and come
  // back to "start a group"), signed in they open it. Both need group writes and a known api/me.
  let chartPrompt = false;  // a user page with a painted chart (pageTools)
  function renderGroupsPrompts() {
    const known = me !== undefined && writesOn;
    $("intro-groups").hidden = !known;
    $("intro-groups-out").hidden = !!me;
    $("intro-groups-in").hidden = !me;
    $("groups-cta").hidden = !known || !chartPrompt;
    $("groups-cta-signin").hidden = !!me;
    $("groups-cta-start").hidden = !me;
    if (!me) {
      signInLink($("intro-signin"), true);
      signInLink($("groups-cta-signin"), true);
    }
  }
  $("groups-cta-start").addEventListener("click", () => {
    track("event", "groups_prompt", {at: "chart"});
    openMyGroups($("groups-cta-start"), true);
  });

  // "ready to see your chart?" under a painted chart (AOTY-110), for a visitor with no chart of
  // their own: intro.makePromptShown has the rule. Worked out from the page as it is now, never
  // cached: a group's "making" panel has a share target but no chart (current is null).
  let makeTouched = false;  // the visitor typed in the form: never prefill over it
  function renderMakePrompt() {
    const group = !!shareTarget && shareTarget.kind === "group";
    const pageUsers = !current ? [] : group ? (current.members || []) : [routeName()].filter(Boolean);
    const shown = intro.makePromptShown({
      painted: !!shareTarget && current !== null, meLoaded, me,
      own: me && own && own.user === me.username ? own.value : undefined,
      mine: mineNames(), pageUsers,
    });
    $("make-cta").hidden = !shown;
    // Signed in without a chart: their name is the one they'd type.
    if (shown && me && !makeTouched && !$("make-name").value) $("make-name").value = me.username;
  }
  bindLookup($("make-form"), "chart");
  $("make-name").addEventListener("input", () => { makeTouched = true; });

  // Back from a sign-in started at a groups prompt: open "start a group", and take the mark out of
  // the address so a reload doesn't open it again.
  function startGroupOnReturn() {
    const url = new URL(location.href);
    if (url.searchParams.get("start") !== "group") return;
    url.searchParams.delete("start");
    try { history.replaceState(null, "", url); } catch (_) {}
    if (canWrite()) openMyGroups($("account-groups"), true);
  }

  // Your name's dialog: "alice [last.fm]" (your page, your profile), then signing out.
  function openYou(opener) {
    if (!me) return;
    $("you-title").replaceChildren(...userLinks(me.username, me.username, "title-lastfm"));
    $("you-msg").textContent = "";
    openDialog($("you"), opener, $("signout"));
  }
  // A click on the backdrop closes it. Backdrop clicks target the dialog itself, and so do clicks
  // on its padding, so it must also fall outside its box. A keyboard click targets the button.
  $("you").addEventListener("click", e => {
    if (e.target !== $("you")) return;
    const box = $("you").getBoundingClientRect();
    if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) {
      $("you").close();
    }
  });

  async function signOut(button, everywhere) {
    if (isBusy(button)) return;
    busy(button, true, "signing out…");
    const r = await apiCall("POST", everywhere ? "auth/signout?everywhere=1" : "auth/signout");
    const already = everywhere && r.status === 401;  // this session was already revoked elsewhere
    busy(button, false);
    if (r.status !== 200 && !already) {
      $("you-msg").textContent = "couldn't sign out just now. try again?";
      return;
    }
    me = null;
    ownedCount = null;
    memberOfKnown = false;
    renderAccount();
    showGroupTools(false);
    $("you").close();
    $("account-msg").textContent = already ? "you were already signed out."
      : everywhere ? "signed out everywhere." : "signed out.";
    $("account-row").querySelector("a").focus();
  }
  $("signout").addEventListener("click", () => signOut($("signout"), false));
  $("signout-all").addEventListener("click", () => signOut($("signout-all"), true));

  // Back from Last.fm with ?signin=failed: say so quietly, and take it out of the address. True
  // when it failed.
  function signinResult() {
    const url = new URL(location.href);
    if (url.searchParams.get("signin") !== "failed") return false;
    url.searchParams.delete("signin");
    try { history.replaceState(null, "", url); } catch (_) {}
    $("account-msg").textContent = "sign-in didn't go through. try again?";
    return true;
  }

  // ---- the year picker and the window switch (AOTY-120, AOTY-130) -----------------------------
  //
  // A pick changes the page in place (AOTY-130; it was a page load until then): pushState, then only
  // the chart changes. The old window's watcher stops and the poller's generation moves on, so nothing
  // still running for it can paint; the old chart dims until the new window's chart (or its panel)
  // takes its place. The heading's year button is updated, never rebuilt, so focus stays on it. Back
  // and Forward between a page's windows do the same; any other history entry is a full load.
  let pageFloor = null, pageRegistered = null;

  const routeHere = () => years.parseRoute(location.pathname.startsWith(BASE) ? location.pathname.slice(BASE.length) : "",
                                           years.now(document));
  let shownRoute = null;  // the route on screen, for popstate (set at boot and by every switch)

  // Go to route ({kind, name | slug, year, all}): in place when it's another window of this page
  // (yearswitch.inPlace), else a full load. push: false replaces the history entry instead (the
  // before-signup move to since release). force: skip the check (that move is this page by construction).
  function switchWindow(route, {push = true, force = false} = {}) {
    const path = `${BASE}${years.routePath(route)}${location.search}`;  // ?user= stays on a group
    const here = routeHere();
    if (!force && !yearSwitch.inPlace(here, route)) {
      if (!yearSwitch.samePage(here, route)) location.assign(path);  // the window on screen: nothing to do
      return;
    }
    try {
      history[push ? "pushState" : "replaceState"](null, "", path);
    } catch (_) {
      location.assign(path);
      return;
    }
    track("setPage");  // a path change, not a page view (AOTY-38)
    showWindow();
  }

  window.addEventListener("popstate", () => {
    const to = routeHere();
    if (shownRoute && yearSwitch.inPlace(shownRoute, to)) {
      track("setPage");
      showWindow();
    } else if (!shownRoute || !yearSwitch.samePage(shownRoute, to) || to.year !== shownRoute.year
               || to.all !== shownRoute.all) {
      location.reload();  // another page's entry (or a slug a rename has since moved): load it as a link would
    }  // else the window on screen already (an entry only ?user= tells apart): nothing to do
  });

  // The route's window, on the page already showing: everything the old window had running stops,
  // and its chart dims until the new one's chart or panel replaces it.
  function showWindow() {
    const w = routeWindow();
    shownRoute = routeHere();
    inPlaceMode = true;
    if (userWatch) { userWatch.stop(); userWatch = null; }  // before current changes: stop() reads it
    if (previewOpen()) $("preview").close();  // its image is the old window's
    resetNudge();  // the offer and its clock are per window (AOTY-142)
    say("");
    $("year-note").hidden = true;
    clearTimeout(wallFeed);
    wallFeed = 0;
    wallPixels = [];
    firstView = null;
    waitingStage = null;
    loadedAt = null;
    current = null;
    const ranking = $("ranking");
    ranking.classList.remove("no-anim");  // the new window's chart comes in with its entrance animation
    ranking.classList.add("switching");
    // "album of the year" came from the old window's #1: the default until the new #1 is read.
    if (yearSwitch.themeWhileLoading(shownTheme, th.MATCH)) noChartTheme();
    const h1 = $("title");
    if (routeGroup() !== null) {
      groupHeading(h1.dataset.name, w.year);
      renderWindow();
      groupGen++;  // nothing the old window's poller has in flight may paint now
      clearTimeout(groupTimer);
      groupWake = false;
      syncW = null;
      createW = null;
      clearTimeout(visitTimer);  // a refused visit's retry belongs to the window it was for (AOTY-158)
      visitWait = visitDue = null;
      visitNote = "";  // AOTY-163: the pause's note was this window's
      watch = null;
      groupLive = null;  // the old window's members' count (AOTY-160)
      refreshGroup().then(() => { if (groupInfo !== null) visitSync(); });
    } else {
      heading(h1.dataset.name, w.year, h1.dataset.user || undefined);
      renderWindow();
      loadUserWindow(routeName());
    }
  }

  // The floor is the lowest earliest_year any of the page's charts or statuses carried, so the range
  // never jumps up between them (charts built before AOTY-116 have none).
  function noteFloor(y) {
    if (Number.isInteger(y) && (pageFloor === null || y < pageFloor)) pageFloor = y;
  }

  function renderWindow() {
    const sw = $("window-switch");
    if (!sw) return;
    const page = pickTarget();
    const w = routeWindow(), nowMs = years.now(document);
    // Before the account's first scrobble the window is forced: #year-note says why, in its place. So it is
    // before anyone's (AOTY-159): routing has already made the address since release, for users and groups.
    const early = w.year < years.FIRST_SCROBBLE_YEAR;
    const forced = early || (page.kind === "user" && typeof pageRegistered === "number" && w.year < pageRegistered);
    sw.hidden = !page.id || forced || !years.showsWindow(w.year, nowMs);
    if (early && page.id) {
      const note = $("year-note");
      note.textContent = `nobody was scrobbling before ${years.FIRST_SCROBBLE_YEAR}, so this counts every play since`;
      note.hidden = false;
    }
    const [listened, since] = sw.querySelectorAll("button");
    listened.textContent = `in ${w.year}`;
    since.textContent = `since ${w.year}`;
    listened.setAttribute("aria-pressed", String(!w.all));
    since.setAttribute("aria-pressed", String(w.all));
  }

  $("window-switch").addEventListener("click", e => {
    const b = e.target.closest("button");
    const page = pickTarget();
    if (!b || !page.id || b.getAttribute("aria-pressed") === "true") return;
    const all = b.dataset.all === "1", w = routeWindow();
    track("event", "control_change", {control: "window", value: all ? "1" : "0"});
    const route = page.kind === "group" ? {kind: "group", slug: page.id} : {kind: "user", name: page.id};
    switchWindow({...route, year: w.year, all});  // in place: the pressed button keeps focus (AOTY-130)
  });

  // The page the picker and switch move between: a user's name or a group's slug (AOTY-122).
  function pickTarget() {
    const slug = routeGroup();
    return slug !== null ? {kind: "group", id: slug} : {kind: "user", id: routeName()};
  }

  function renderYears(decade) {
    const page = pickTarget(), w = routeWindow(), nowMs = years.now(document);
    const picker = years.pickerYears(years.pickerRange(nowMs, pageFloor), w.year);
    const decades = $("decades");
    decades.hidden = picker.decades.length < 2;
    decades.replaceChildren(...picker.decades.map(d => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = `${d}s`;
      b.dataset.decade = String(d);
      b.setAttribute("aria-pressed", String(d === decade));
      return b;
    }));
    $("year-grid").replaceChildren(...(picker.years[decade] || []).map(y => {
      const a = document.createElement("a");
      a.href = `${BASE}${years.pickPath(page.id, y, w.all, nowMs, pageRegistered, page.kind)}`;
      a.textContent = String(y);
      a.dataset.year = String(y);
      if (y === w.year) a.setAttribute("aria-current", "page");
      return a;
    }));
  }

  function openYears(opener) {
    const w = routeWindow();
    $("years-hint").textContent = pickTarget().kind === "group"
      ? "albums released that year, ranked by the group's plays." : "albums released that year, ranked by your plays.";
    renderYears(years.pickerYears(years.pickerRange(years.now(document), pageFloor), w.year).open);
    openDialog($("years"), opener, $("years-close"));
  }

  $("title").addEventListener("click", e => {
    const b = e.target.closest("#year-pick");
    if (b) openYears(b);
  });
  $("decades").addEventListener("click", e => {
    const b = e.target.closest("button[data-decade]");
    if (b) renderYears(Number(b.dataset.decade));
  });
  $("year-grid").addEventListener("click", e => {
    const a = e.target.closest("a[data-year]");
    if (!a || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // new tabs as usual
    e.preventDefault();
    const y = Number(a.dataset.year);
    const all = a.pathname.endsWith("/all");
    track("event", "year_pick", {year: y, all: all ? "1" : "0"});
    $("years").close();  // focus goes back to #year-pick, which the change updates in place (AOTY-130)
    const page = pickTarget();
    const route = page.kind === "group" ? {kind: "group", slug: page.id} : {kind: "user", name: page.id};
    switchWindow({...route, year: y, all});
  });
  $("years-close").addEventListener("click", () => $("years").close());
  $("years").addEventListener("click", e => { if (e.target === $("years")) $("years").close(); });

  // ---- dialogs ----------------------------------------------------------------------------------
  //
  // Native <dialog> with showModal: it traps focus and closes on Escape. Focus goes back to the
  // button that opened it, unless that button is gone (then the caller decides).
  function openDialog(dialog, opener, focusEl) {
    dialog.addEventListener("close", () => {
      if (opener && opener.isConnected && !opener.closest("[hidden]")) opener.focus();
    }, {once: true});
    dialog.showModal();
    if (focusEl) focusEl.focus();
  }

  // Resolves true when the visitor confirms. Cancel is focused first: the safe default.
  function confirmDialog(opener, title, text, yes) {
    const d = $("confirm");
    $("confirm-title").textContent = title;
    $("confirm-text").textContent = text;
    $("confirm-yes").textContent = yes;
    d.returnValue = "";
    return new Promise(resolve => {
      d.addEventListener("close", () => resolve(d.returnValue === "yes"), {once: true});
      openDialog(d, opener, $("confirm-no"));
    });
  }
  $("confirm-yes").addEventListener("click", () => $("confirm").close("yes"));
  $("confirm-no").addEventListener("click", () => $("confirm").close("no"));

  // ---- your groups ------------------------------------------------------------------------------

  async function openMyGroups(opener, toCreate) {
    const d = $("mygroups");
    const list = $("mygroups-list");
    $("create-form").hidden = !canWrite();
    list.replaceChildren();
    $("mygroups-empty").hidden = true;
    $("optout").hidden = true;
    $("optout-msg").textContent = "";
    openDialog(d, opener, toCreate && canWrite() ? $("create-name") : $("mygroups-close"));
    const [r, m] = await Promise.all([
      apiCall("GET", "me/groups"),
      canWrite() ? apiCall("GET", "me/memberships") : Promise.resolve(null),
    ]);
    if (r.status === 401 || (m && m.status === 401)) { signedOutInDialog(); return; }
    renderOptOut(m);
    const groups = r.status === 200 && r.body && Array.isArray(r.body.groups) ? r.body.groups : null;
    if (!groups) {
      $("mygroups-empty").textContent = "couldn't load your groups just now.";
      $("mygroups-empty").hidden = false;
      return;
    }
    ownedCount = groups.length;
    renderGroupCount();
    list.replaceChildren(...groups.map(g => {
      const li = document.createElement("li");
      const a = li.appendChild(document.createElement("a"));
      a.href = `${BASE}group/${encodeURIComponent(g.id)}`;
      a.textContent = g.name;
      const n = Number(g.member_count) || 0;
      li.append(` · ${n} ${n === 1 ? "member" : "members"}`);
      return li;
    }));
    $("mygroups-empty").textContent = "you haven't started a group yet.";
    $("mygroups-empty").hidden = groups.length > 0;
  }
  $("mygroups-close").addEventListener("click", () => $("mygroups").close());
  $("intro-start").addEventListener("click", () => {
    track("event", "groups_prompt", {at: "intro"});
    openMyGroups($("intro-start"), true);
  });

  // ---- opting out (AOTY-49): leave others' groups, block future adds ----------------------------
  //
  // memberOf: the groups someone else owns that the visitor is in ({id, name, owner}), as last
  // listed and then kept by this page (by_member is eventually consistent, so a fresh list just
  // after a leave could still show the group).
  let memberOf = [];

  function signedOutInDialog() {
    me = null;
    ownedCount = null;
    memberOfKnown = false;
    renderAccount();
    showGroupTools(false);
    $("mygroups").close();
  }

  function renderOptOut(r) {
    const ok = r && r.status === 200 && r.body && Array.isArray(r.body.groups);
    if (!ok) {
      if (r) $("optout-msg").textContent = ge.MESSAGES.listFailed;
      return;
    }
    memberOf = r.body.groups.filter(g => g && typeof g.id === "string");
    memberOfKnown = true;
    $("block-adds").checked = r.body.block_group_adds === true;
    renderMemberOf();
    $("optout").hidden = false;
  }

  function renderMemberOf() {
    $("memberof-list").replaceChildren(...memberOf.map(g => {
      const li = document.createElement("li");
      const a = li.appendChild(document.createElement("a"));
      a.className = "member-name";
      a.href = `${BASE}group/${encodeURIComponent(g.id)}`;
      a.textContent = g.name || g.id;
      const b = li.appendChild(document.createElement("button"));
      b.type = "button";
      b.className = "quiet danger";
      b.textContent = "leave";
      b.setAttribute("aria-label", `leave ${g.name || g.id}`);
      b.addEventListener("click", () => leaveGroups(b, [g]));
      return li;
    }));
    $("memberof-empty").hidden = memberOf.length > 0;
    $("leave-all").hidden = memberOf.length < 2;
    renderGroupCount();
  }

  // Leave one group or several, one request at a time; a refusal stops nothing but itself.
  async function leaveGroups(button, groups) {
    if (isBusy(button) || !me) return;
    const [title, text, yes] = groups.length === 1 ? ge.leaveText(groups[0].name || groups[0].id)
      : ge.leaveAllText(groups.length);
    if (!await confirmDialog(button, title, text, yes)) return;
    busy(button, true, "leaving…");
    $("optout-msg").textContent = "";
    const left = [];
    let failed = null;
    for (const g of groups) {
      const r = await apiCall("DELETE", `groups/${encodeURIComponent(g.id)}/members/${encodeURIComponent(me.username)}`);
      const out = ge.answer("remove", r.status, r.body);
      if (out.signedOut) { signedOutInDialog(); return; }
      if (out.ok || out.gone) left.push(g.id);  // a group that's gone has no one in it
      else failed = out;
    }
    if (button.isConnected) busy(button, false);
    memberOf = memberOf.filter(g => !left.includes(g.id));
    renderMemberOf();
    $("memberof-title").focus();  // the rows and their buttons may be gone
    track("event", groups.length === 1 ? "group_leave" : "group_leave_all");
    const n = left.length;
    $("optout-msg").textContent = failed && !n ? failed.message
      : ge.leftLine(n, groups.length, groups.length === 1 ? groups[0].name : null);
    if (groupId && left.includes(groupId)) refreshGroup();  // the page behind is one they just left
  }
  $("leave-all").addEventListener("click", () => leaveGroups($("leave-all"), memberOf.slice()));

  (() => {
    const box = $("block-adds");
    let saving = false;
    box.addEventListener("change", async () => {
      if (saving) { box.checked = !box.checked; return; }
      saving = true;
      const on = box.checked;
      box.setAttribute("aria-busy", "true");
      $("optout-msg").textContent = "";
      const r = await apiCall("PUT", "me/settings", {block_group_adds: on});
      box.removeAttribute("aria-busy");
      saving = false;
      const out = ge.answer("settings", r.status, r.body);
      if (out.signedOut) { signedOutInDialog(); return; }
      if (!out.ok) {
        box.checked = !on;
        $("optout-msg").textContent = out.message === ge.MESSAGES.generic ? ge.MESSAGES.blockFailed : out.message;
        return;
      }
      track("event", "block_adds", {on: on ? "1" : "0"});
      $("optout-msg").textContent = on ? ge.MESSAGES.blockOn : ge.MESSAGES.blockOff;
    });
  })();

  // Create, then go to the new group's page with its edit panel open.
  (() => {
    const form = $("create-form"), input = $("create-name"), msg = $("create-msg");
    const button = form.querySelector("button");
    clearOnInput(input, msg);
    form.addEventListener("submit", async e => {
      e.preventDefault();
      if (isBusy(button)) return;
      const clean = ge.checkName(input.value);
      if (clean.error) return formError(input, msg, ge.MESSAGES[clean.error]);
      busy(button, true, "starting…");
      msg.textContent = "";
      const r = await apiCall("POST", "groups", {name: clean.name});
      const out = ge.answer("create", r.status, r.body);
      if (out.ok && out.id) {
        track("event", "group_create");
        location.assign(`${BASE}group/${encodeURIComponent(out.id)}?edit=1`);
        return;
      }
      busy(button, false);
      if (out.signedOut) { me = null; renderAccount(); }
      formError(input, msg, out.message || ge.MESSAGES.generic);
    });
    window.addEventListener("pageshow", () => { if (isBusy(button)) busy(button, false); });
  })();

  // ---- sharing (AOTY-84) -------------------------------------------------------------------------

  // What the page's share button shares: {kind, id, name}, or null when there's nothing to share.
  // A member's view of a group (groupWho) adds a second button for the member's own page.
  let shareTarget = null, sharing = false;

  // The share row, for user and group pages alike. Edit controls are the group owner's alone, so
  // a user page always hides them.
  function pageTools(target) {
    shareTarget = target;
    $("page-tools").hidden = !target;
    chartPrompt = !!target && target.kind === "user";
    renderGroupsPrompts();
    renderMakePrompt();
    if (!target || target.kind !== "group") {
      $("edit").hidden = true;
      $("edit-toggle").hidden = true;
    }
    renderShare();
  }

  const coarse = () => { try { return matchMedia("(pointer: coarse)").matches; } catch (_) { return false; } };
  const native = data => share.useNative(navigator, coarse(), data);
  const memberTarget = () => ({kind: "user", id: groupWho, name: groupWho});

  // A tap opens the share sheet (touch only) or copies; the labels say "share" either way (AOTY-98).
  function renderShare() {
    const member = shareTarget && shareTarget.kind === "group" && groupWho ? groupWho : null;
    const labels = share.shareLabels(member);
    $("share").textContent = labels.main;
    $("share-member").hidden = !member;
    if (member) $("share-member").textContent = labels.member;
    // The share image (AOTY-70, AOTY-71): any page whose ranking on screen has a #1. Its preview
    // (AOTY-98) closes if that goes; the image button is hidden then, so focus goes to the link's.
    const image = $("share-image"), s = cardSubject();
    image.hidden = !s;
    if (!s && previewOpen()) {
      $("preview").close();
      $("share").focus();
    }
    // #1 | top 3 | top 10 (AOTY-73, AOTY-74), in the preview: each only with that many on screen,
    // and the switch only once there's a choice (three). Hiding keeps the saved choice: a view with
    // fewer draws the biggest that fits, and the next view with enough is the saved one again. The
    // pressed button is the one the image will be; focus on a button that hides goes to "close".
    const contents = $("content-switch"), count = s ? s.albums.length : 0;
    const focused = document.activeElement;
    contents.hidden = count < share.CONTENTS.top3;
    for (const b of contents.querySelectorAll("button[data-content]")) b.hidden = count < share.CONTENTS[b.dataset.content];
    if (contents.contains(focused) && (contents.hidden || focused.hidden) && previewOpen()) $("preview-close").focus();
    const shown = cardContentFor(s);
    contents.querySelectorAll("button[data-content]")
        .forEach(b => b.setAttribute("aria-pressed", String(b.dataset.content === shown)));
    cardSoon();
  }

  // The share sheet where it applies, else copy. navigator.share must be the click's first await:
  // it needs the tap's user activation (and Safari uses it up, so a failed share can't copy to
  // the clipboard after it; the link is shown to copy by hand instead).
  async function shareOrCopy(button, target) {
    if (sharing || !target) return;  // a second tap while the sheet is open does nothing
    const url = linkFor(target);
    const span = $("share-url"), msg = $("share-msg");
    railSay(msg, "");
    span.textContent = url.replace(/^https?:\/\//, "");
    span.hidden = true;
    const year = current ? current.year : YEAR;
    const data = {url, title: share.shareTitle({kind: target.kind, name: target.name, year, product: NAME,
                                                all: routeWindow().all})};
    let shown = false;
    if (native(data)) {
      sharing = true;
      try {
        await navigator.share(data);
        track("event", "share_native");
        return;
      } catch (e) {
        // Cancelled, or a sheet already open: nothing to say.
        if (e && (e.name === "AbortError" || e.name === "InvalidStateError")) return;
        span.hidden = false;
        shown = true;
      } finally {
        sharing = false;
      }
    }
    track("event", "share_copy");
    copyLink(button, span, url, text => {
      const failed = text.startsWith("couldn't");
      // "link copied." fades, and the link shown beside it (after a failed share sheet) goes with it.
      railSay(msg, text, {fade: !failed, onClear: () => { span.hidden = true; }});
      span.hidden = !shown && !failed;
    });
  }

  $("share").addEventListener("click", () => shareOrCopy($("share"), shareTarget));
  $("share-member").addEventListener("click", () => shareOrCopy($("share-member"), groupWho ? memberTarget() : null));

  // ---- the share image (AOTY-70) ----------------------------------------------------------------
  //
  // The #1 or the top 3 (AOTY-73) as a PNG in the page's theme, 1080x1080 or a 1080x1920 story
  // (AOTY-72), drawn here on a canvas from sharecard.js's operations. Touch devices that can share
  // files get the share sheet with the PNG alone (the only way into Instagram from the web, and iOS
  // drops the image if text rides along); everything else downloads it.
  //
  // The image is made ahead, so the preview (AOTY-98) usually opens on it: once the button scrolls
  // into view, or is hovered, focused or touched, never on every page load (it costs a CORS fetch
  // of each cover). iOS refuses share() after slow work since the tap, so the preview's button is
  // live only once the image is made.
  const sc = globalThis.aotyShareCard;  // web/src/sharecard.js, loaded first
  // A cover still loading after this is drawn as its tile: a top 10 waits less, so ten covers on
  // a cold cache still come to an image within a few seconds (AOTY-74).
  const coverWaitMs = count => (count >= 10 ? 5000 : 8000);
  // What the image will show for subject s: the saved content when there are enough albums on
  // screen, else the #1 (data-content and data-shape on <main>, set by setupSwitch).
  const cardContentFor = s => share.cardContent(poster.dataset.content, s ? s.albums.length : 0);
  const cardFormat = s => share.formatId(cardContentFor(s), poster.dataset.shape);
  // The theme on screen, complete: what applyTheme last painted (the default's tokens for null).
  let shownTokens = th.complete(th.THEMES[th.DEFAULT]);
  // Per format, {key, promise, file}: the last image made or being made. One per format, so
  // flipping the switch back doesn't throw away a ready image (iOS wants it ready at the tap).
  const cards = {};
  let cardInView = false, cardTimer = 0;

  // What the image shows (share.imageSubject): the top of the ranking on screen, and for a member's
  // view of a group, the member's own (AOTY-71). groupWho and the switch are set by renderGroup
  // before it calls renderShare. Up to 3 albums, the most any content draws.
  function cardSubject() {
    if (!shareTarget || !current || !current.rankings) return null;
    const group = shareTarget.kind === "group" && current.kind === "group";
    if (shareTarget.kind === "group" && !group) return null;
    const tops = group ? grp.tops(current, groupMode(), grp.memberIndex(current, groupWho), 10)
        : share.userTops(current, 10);
    return share.imageSubject({target: shareTarget, chart: current, tops, member: group ? groupWho : ""});
  }

  // What the image shows now, and a key that changes whenever any of it does: the chart, the name,
  // the link, the format, every album drawn and the resolved colours ("album of the year" settles
  // after its cover loads).
  function cardInput() {
    const s = cardSubject();
    if (!s) return null;
    const format = cardFormat(s), shown = s.albums.slice(0, sc.FORMATS[format].count);
    const texts = share.cardTexts(s, current.year, linkFor(s.link), shown.length, !!current.all);  // as the card Lambda's (AOTY-91)
    // A group's file is named by its slug: its name may be all emoji or CJK, which fileName drops.
    const file = sc.fileName(s.kind === "group" ? s.link.id : s.name, current.year, format, !!current.all);
    const urls = shown.map(a => (a.art ? [a.art, ...(a.fallbacks || [])] : []));
    const tokens = shownTokens;
    const key = JSON.stringify([format, current.generated_at, texts, urls.map(u => u[0] || ""), tokens]);
    return {key, format, texts, file, urls, tokens};
  }

  // The image for the page as it is now: the one already made, or a promise of it (null on failure).
  function makeCard() {
    const input = cardInput();
    if (!input) return Promise.resolve(null);
    const had = cards[input.format];
    if (had && had.key === input.key) return had.promise;
    const mine = {key: input.key, file: null};
    // A failure isn't kept, so the next try makes it again; only this entry is dropped, never a
    // newer one for the same format.
    mine.promise = renderCard(input).catch(() => null).then(file => {
      mine.file = file;
      if (!file && cards[input.format] === mine) delete cards[input.format];
      return file;
    });
    cards[input.format] = mine;
    return mine.promise;
  }
  const readyCard = () => {
    const input = cardInput(), had = input && cards[input.format];
    return had && had.file && had.key === input.key ? had.file : null;
  };

  // Ahead of a tap: soon after the button is on screen, again after a theme or chart change. An
  // open preview follows the same changes at once: a restyle ("album of the year" settling, an
  // owner's pick) reaches here through applyTheme, not renderShare.
  function cardSoon() {
    if (previewOpen()) refreshPreview();
    clearTimeout(cardTimer);
    if (!cardInView || $("share-image").hidden) return;
    cardTimer = setTimeout(() => {
      // Safari has no requestIdleCallback.
      if (window.requestIdleCallback) requestIdleCallback(() => makeCard(), {timeout: 2000});
      else makeCard();
    }, 300);
  }
  if (window.IntersectionObserver) {
    new IntersectionObserver(entries => {
      cardInView = entries.some(e => e.isIntersecting);
      cardSoon();
    }).observe($("share-image"));
  }
  for (const type of ["pointerenter", "focus", "touchstart"]) {
    $("share-image").addEventListener(type, () => { makeCard(); }, {passive: true});
  }

  async function renderCard({format, texts, file, urls, tokens}) {
    // With the real text, so the unicode-range subsets it needs load (é, Cyrillic, CJK).
    if (document.fonts && document.fonts.load) {
      await Promise.all(sc.fontLoads({texts, tokens, format})
          .map(([f, t]) => document.fonts.load(f, t).catch(() => null)));
    }
    // Every cover at once, each given up on after coverWaitMs, and each one that would taint the
    // canvas (it loaded without CORS after all) dropped on its own, so only its slot is a tile.
    const wait = coverWaitMs(sc.FORMATS[format].count);
    const imgs = await Promise.all(urls.map(u => (u.length ? withTimeout(loadCover(u, {cors: true}), wait)
        .then(img => (img && readable(img) ? img : null)) : null)));
    // A taint the check missed still makes toBlob throw, and a tainted canvas stays tainted: the
    // tiles go on a fresh one.
    const blob = (imgs.some(Boolean) && await drawCard(format, texts, tokens, imgs))
        || await drawCard(format, texts, tokens, imgs.map(() => null));
    return blob ? new File([blob], file, {type: "image/png"}) : null;
  }

  // p, or null once ms have passed.
  const withTimeout = (p, ms) => Promise.race([p, new Promise(resolve => setTimeout(() => resolve(null), ms))]);
  // Whether a canvas holding img can still be read back (getImageData throws on a tainted one).
  function readable(img) {
    try {
      const c = document.createElement("canvas");
      c.width = c.height = 1;
      const ctx = c.getContext("2d");
      ctx.drawImage(img, 0, 0, 1, 1);
      ctx.getImageData(0, 0, 1, 1);
      return true;
    } catch (_) {
      return false;
    }
  }

  // One attempt on a new canvas: the PNG, or null (tainted, or toBlob gave nothing, as iOS can
  // under memory pressure). imgs: per album, its cover or null for its tile.
  function drawCard(format, texts, tokens, imgs) {
    const {width, height} = sc.FORMATS[format];
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) return Promise.resolve(null);
    const measure = (t, f) => { ctx.font = f; return ctx.measureText(t).width; };
    const covers = imgs.map(Boolean);
    globalThis.aotyCardDraw.drawCard(ctx, sc.compose({format, texts, tokens, covers, measure}), imgs);
    return new Promise(resolve => {
      try { canvas.toBlob(b => resolve(b && b.size ? b : null), "image/png"); } catch (_) { resolve(null); }
    });
  }

  // The ops are played by web/src/carddraw.js (drawOp), shared with the card Lambda (AOTY-91).

  // A file for the share sheet, or a download: one dummy PNG asks canShare whether files go.
  const nativeFiles = files => {
    try { return native({files: files || [new File([new Uint8Array(0)], "aoty.png", {type: "image/png"})]}); }
    catch (_) { return false; }
  };

  // ---- the preview (AOTY-98) --------------------------------------------------------------------
  //
  // "share image" opens a dialog showing the image, with its two switches; its button saves the
  // image, or shares it where files go to the share sheet. The button is live only while the image
  // it would send is on screen, so share() is always the tap's first await (iOS). shown is that
  // image ({key, format, file}), and the button sends shown.file: looking one up at the tap
  // could find nothing, since a restyle may have moved the key since.
  let shown = null, previewGen = 0;
  function previewOpen() { return $("preview").open; }

  function openPreview() {
    if (!cardSubject()) return;
    $("preview-msg").textContent = "";
    track("event", "share_preview");
    // "close" first: the button may not be live yet, and an aria-disabled one would read oddly.
    openDialog($("preview"), $("share-image"), $("preview-close"));
    refreshPreview();
  }

  // Show the image for the page as it is now: at once if it's made, else the last one dimmed under
  // "making…" with the button off. Only the newest call paints (previewGen), and only while open.
  async function refreshPreview() {
    const input = cardInput();
    if (!input) return;
    const gen = ++previewGen;
    $("preview").dataset.shape = input.format.endsWith("_story") ? "story" : "square";
    if (shown && shown.key === input.key) return showPreview(input, shown.file);
    const ready = readyCard();
    if (ready) return showPreview(input, ready);
    $("preview-frame").classList.add("making");
    $("preview-making").hidden = false;
    setGo(null);
    const file = await makeCard();
    if (gen !== previewGen || !previewOpen()) return;
    const now = cardInput();
    if (!now) return;
    if (now.key !== input.key) return refreshPreview();  // it moved while this one was made
    if (!file) {
      $("preview-making").hidden = true;
      $("preview-msg").textContent = "couldn't make the image. try again in a minute.";
      return;
    }
    showPreview(input, file);
  }

  // The preview's src is a data: URL, never a blob: one: kamp.fm's CSP img-src allows data: and not
  // blob: (AOTY-106; the download's <a href> isn't covered by img-src, so it keeps its blob URL).
  function showPreview(input, file) {
    const img = $("preview-img");
    if (!shown || shown.file !== file) {
      shown = {key: input.key, format: input.format, file};
      const reader = new FileReader();
      // Shown once it has a src: an <img> without one draws its alt text in the frame.
      reader.addEventListener("load", () => {
        if (!shown || shown.file !== file || typeof reader.result !== "string") return;
        img.src = reader.result;
        img.hidden = false;
      });
      reader.readAsDataURL(file);
    }
    shown.key = input.key;
    img.alt = share.previewAlt(input.texts);
    $("preview-frame").classList.remove("making");
    $("preview-making").hidden = true;
    setGo(file);
  }

  // The button says what a tap does (share.imageLabel), and is live only with an image to send.
  function setGo(file) {
    const go = $("preview-go");
    go.setAttribute("aria-disabled", String(!file));
    go.textContent = share.imageLabel(nativeFiles(file ? [file] : undefined));
  }

  $("share-image").addEventListener("click", openPreview);
  $("preview-go").addEventListener("click", () => {
    if (!shown || $("preview-go").getAttribute("aria-disabled") === "true") return;
    deliver(shown.file, shown.format);
  });
  $("preview-close").addEventListener("click", () => $("preview").close());
  // The dialog has no padding of its own (its body fills it), so a click on the dialog itself is
  // on the backdrop. A keyboard click always targets the focused button, never the dialog.
  $("preview").addEventListener("click", e => { if (e.target === $("preview")) $("preview").close(); });
  // Every way out (close, Escape, the backdrop, the page dropping its #1) lands here.
  $("preview").addEventListener("close", () => {
    previewGen++;
    shown = null;
    const img = $("preview-img");
    img.removeAttribute("src");
    img.hidden = true;
    $("preview-frame").classList.remove("making");
    $("preview-making").hidden = true;
  });

  // The share sheet with the PNG alone where files can go there, else a download. share() is the
  // tap's first await (the preview's button is live only with the image ready).
  async function deliver(file, format) {
    const msg = $("preview-msg");
    msg.textContent = "";
    if (nativeFiles([file])) {
      sharing = true;
      try {
        await navigator.share({files: [file]});
        track("event", "share_image", {format, via: "native"});
        return;
      } catch (e) {
        const why = e && e.name;
        if (why === "AbortError" || why === "InvalidStateError") return;  // cancelled, or a sheet open
      } finally {
        sharing = false;
      }
    }
    const url = URL.createObjectURL(file);
    const a = document.createElement("a");
    a.href = url;
    a.download = file.name;
    a.hidden = true;
    $("preview").appendChild(a);  // inside the modal: everything outside it is inert
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);  // Firefox cancels a download revoked at once
    track("event", "share_image", {format, via: "download"});
    msg.textContent = "image saved.";
  }

  // ---- the group page's share and edit controls -------------------------------------------------

  function hideGroupTools() {
    pageTools(null);
    $("edit").hidden = true;
  }

  // Share for everyone once the group exists; edit for its owner only (the API refuses everyone
  // else's writes anyway). first: open the panel if the address asks (?edit=1, after a create).
  function showGroupTools(first) {
    if (groupInfo === null || (!groupInfo && !current)) return hideGroupTools();
    const name = (groupInfo && groupInfo.name) || (current && current.name) || groupId;
    pageTools({kind: "group", id: groupId, name});
    const owner = !!groupInfo && canWrite() && ge.isOwner(me.username, groupInfo);
    const toggle = $("edit-toggle");
    toggle.hidden = !owner;
    if (!owner) {
      $("edit").hidden = true;
      toggle.setAttribute("aria-expanded", "false");
      return;
    }
    const url = new URL(location.href);
    if (first && url.searchParams.has("edit")) {
      url.searchParams.delete("edit");
      try { history.replaceState(null, "", url); } catch (_) {}
      setEditOpen(true);
      $("add-name").focus();
    }
    renderMembers();
  }

  function setEditOpen(open) {
    $("edit").hidden = !open;
    $("edit-toggle").setAttribute("aria-expanded", String(open));
    if (open) {
      const input = $("rename-name");
      if (document.activeElement !== input) input.value = groupInfo.name;
      renderMembers();
    }
  }
  $("edit-toggle").addEventListener("click", () => {
    const open = $("edit").hidden;
    setEditOpen(open);
    if (open) $("edit-title").focus();
  });

  function renderMembers() {
    if (!groupInfo || $("edit").hidden) return;
    const list = $("members");
    const members = groupInfo.members;
    // Polls re-read the group every few seconds: rebuild the list only when it changed, or a
    // focused remove button would be replaced under the visitor.
    const key = JSON.stringify([groupInfo.owner, members]);
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    $("members-title").textContent = `members · ${members.length} of ${ge.MAX_MEMBERS}`;
    list.replaceChildren(...members.map(m => {
      const li = document.createElement("li");
      const name = li.appendChild(document.createElement("span"));
      name.className = "member-name";
      name.textContent = m;
      if (m === groupInfo.owner) {
        const tag = li.appendChild(document.createElement("span"));
        tag.className = "member-tag";
        tag.textContent = "owner";
      }
      const b = li.appendChild(document.createElement("button"));
      b.type = "button";
      b.className = "quiet";
      b.textContent = "remove";
      b.setAttribute("aria-label", m === me.username ? "remove yourself" : `remove ${m}`);
      b.addEventListener("click", () => removeMember(b, m));
      return li;
    }));
    if (!members.length) {
      const li = list.appendChild(document.createElement("li"));
      li.className = "members-empty";
      li.textContent = "nobody yet. add someone below.";
    }
  }

  // After any write: re-read the group's record, show it, and watch the chart rebuild.
  async function afterWrite() {
    const gen = groupGen;
    const info = await loadGroupInfo(groupId);
    if (gen !== groupGen) return;
    if (info) groupInfo = info;
    if (info && themePick.target) { themeFromStatus(info); backgroundFromStatus(info); renderThemeTools(); }  // an owner change moves the picker
    renderMembers();
    startWatch();
  }

  // A write answered "signed out" or "gone": put the page right.
  function writeFailed(out) {
    if (out.signedOut) { me = null; renderAccount(); showGroupTools(false); }
    if (out.gone) {
      groupGen++;
      hideGroupTools();
      state("this group isn't here anymore", "it may have been renamed or deleted.", false);
    }
  }

  (() => {
    const form = $("add-form"), input = $("add-name"), msg = $("add-msg");
    const button = form.querySelector("button");
    clearOnInput(input, msg);
    form.addEventListener("submit", async e => {
      e.preventDefault();
      if (isBusy(button)) return;
      const clean = intro.cleanName(input.value);
      if (clean.error) return formError(input, msg, intro.MESSAGES[clean.error]);
      busy(button, true, "adding…");
      msg.textContent = "";
      const r = await apiCall("POST", `groups/${groupId}/members`, {username: clean.name});
      busy(button, false);
      const out = ge.answer("add", r.status, r.body);
      if (!out.ok) {
        writeFailed(out);
        if (!out.signedOut && !out.gone) formError(input, msg, out.message);
        return;
      }
      track("event", "member_add");
      input.value = "";
      msg.textContent = out.note || `added ${clean.name}.`;
      input.focus();
      if (out.member) await afterWrite();
    });
  })();

  async function removeMember(button, name) {
    if (isBusy(button)) return;
    const [title, text] = ge.removeText(name, me.username);
    if (!await confirmDialog(button, title, text, name === me.username ? "take me out" : "remove")) return;
    busy(button, true, "removing…");
    const r = await apiCall("DELETE", `groups/${groupId}/members/${encodeURIComponent(name)}`);
    const out = ge.answer("remove", r.status, r.body);
    if (!out.ok) {
      busy(button, false);
      writeFailed(out);
      if (!out.signedOut && !out.gone) $("add-msg").textContent = out.message;
      return;
    }
    track("event", "member_remove");
    groupInfo = {...groupInfo, members: groupInfo.members.filter(m => m !== name)};
    renderMembers();
    $("members-title").focus();  // the row and its button are gone
    $("add-msg").textContent = name === me.username ? "you're out of the chart." : `removed ${name}.`;
    await afterWrite();
  }

  (() => {
    const form = $("rename-form"), input = $("rename-name"), msg = $("rename-msg");
    const button = form.querySelector("button");
    clearOnInput(input, msg);
    form.addEventListener("submit", async e => {
      e.preventDefault();
      if (isBusy(button)) return;
      const clean = ge.checkName(input.value);
      if (clean.error) return formError(input, msg, ge.MESSAGES[clean.error]);
      if (clean.name === groupInfo.name) { msg.textContent = "that's its name already."; return; }
      busy(button, true, "renaming…");
      msg.textContent = "";
      const r = await apiCall("PATCH", `groups/${groupId}`, {name: clean.name});
      busy(button, false);
      const out = ge.answer("rename", r.status, r.body);
      if (!out.ok) {
        writeFailed(out);
        if (!out.signedOut && !out.gone) formError(input, msg, out.message);
        return;
      }
      const moved = !!out.id && out.id !== groupId;
      if (moved) {
        // The group moved: the old id's chart is deleted, so nothing may read it again.
        groupGen++;
        groupLive = null;  // read for the old id (AOTY-160)
        groupId = out.id;
        // The theme moved with it (the meta carries it): follow it, keeping a pick not yet saved.
        themePick.followRename(out.id);
        // So did its background (AOTY-96): the same way, keeping a pick not yet saved.
        bgPick.followRename(out.id);
        const url = new URL(location.href);
        url.pathname = `${BASE}group/${encodeURIComponent(out.id)}${windowPath(routeWindow())}`;  // the year stays
        try { history.replaceState(null, "", url); } catch (_) {}
        track("setPage");  // later hits carry the new slug
        shownRoute = routeHere();  // Back to an entry under the old slug is a full load (AOTY-130)
        resetNudge();  // its link named the old slug (AOTY-142)
      }
      groupInfo = {...groupInfo, id: groupId, name: clean.name};
      groupHeading(clean.name, current ? current.year : YEAR);
      input.value = clean.name;
      msg.textContent = moved ? "renamed. its link changed too, so share the new one." : "renamed.";
      await afterWrite();
    });
  })();

  $("delete-group").addEventListener("click", async () => {
    const button = $("delete-group");
    if (isBusy(button)) return;
    const ok = await confirmDialog(button, `delete ${groupInfo.name}?`,
        "the group and its chart go for good. everyone's own charts stay as they are.", "delete it");
    if (!ok) return;
    busy(button, true, "deleting…");
    const r = await apiCall("DELETE", `groups/${groupId}`);
    const out = ge.answer("delete", r.status, r.body);
    if (out.ok || out.gone) {
      groupGen++;
      location.assign(BASE);
      return;
    }
    busy(button, false);
    writeFailed(out);
    if (!out.signedOut) $("rename-msg").textContent = out.message;
  });

  // ---- page themes (AOTY-65) -------------------------------------------------------------------
  //
  // A user chart page shows its owner's theme (chart.json "theme", from the users row). Every other
  // view is the default (the poster look). "match1", shown as "album of the year", is derived here
  // from the chart's #1 cover: drawn small to a canvas (both cover hosts send CORS headers), then
  // theme.derive. The page fades into it once the cover has loaded; no cover, or one the browser
  // won't let us read, keeps the default.
  //
  // The owner (signed in as the page's user, where writes are on) gets a picker: a pick shows at
  // once and saves THEME_SAVE_MS later, so a run of clicks is one save. Once they've picked, their
  // pick wins over the chart.json this page fetches: the chart builder's restyle may land after a
  // repaint, and the page mustn't flick back.
  const THEME_SAVE_MS = 800;
  const THEME_FADE_MS = 450;
  // Whose page's theme is on screen (AOTY-76): themePick.target, {kind: "user", id: lowercased name}
  // or {kind: "group", id: slug}; null on any other view. The stored and picked theme, the save
  // timer and the remembered value are the shared picker's (web/src/stylepick.js, AOTY-128).
  const themePick = stylePick.createStylePicker({
    fallback: th.DEFAULT,
    storageKey: target => th.themeKey(target),
    savePath: target => th.savePath(target),
    body: id => ({theme: id}),
    apiCall: (...a) => apiCall(...a),
    saveMs: THEME_SAVE_MS,
    onRollback: savedId => showTheme(savedId, true),
    say: (text, opts) => railSay($("style-msg"), text, opts),
    track: id => track("event", "theme_set", {theme: id}),
    onSignedOut: () => { me = null; renderAccount(); },
    savedText: "theme saved. everyone sees it now.",
    failText: "couldn't save your theme. try again in a minute.",
    // By the answer's error word, not its status (as groupedit does): a 404 is also "no such route",
    // which an api without the theme route (an older deploy) answers.
    errors: {
      signed_out: "you're signed out. sign in again to change your theme.",
      not_owner: "only this page's owner can change its theme.",
      no_chart: "one moment: your page is still being set up. try again in a few seconds.",
      writes_off: "theme changes are switched off for now. your page keeps its theme.",
      // a group's (AOTY-76): the group routes' own words
      "not your group": "only this group's owner can change its theme.",
      "no such group": "this group isn't here any more.",
      groups_unavailable: "theme changes are switched off for now. the group keeps its theme.",
    },
  });
  themePick.setSaved(th.DEFAULT);
  let themeChart = null;  // that page's chart, for the #1 cover
  let shownTheme = th.DEFAULT;
  let themeGen = 0, fadeTimer = 0;

  function fade(on) {
    if (!on) return;
    document.documentElement.classList.add("theme-fade");
    clearTimeout(fadeTimer);
    fadeTimer = setTimeout(() => document.documentElement.classList.remove("theme-fade"), THEME_FADE_MS);
  }

  // The cover URLs to try for the #1 (the chart's art, then its fallbacks), or [] for none.
  function topCovers(chart) {
    const top = th.topRanking(chart)[0];
    const a = top ? chart.albums[top[0]] : null;
    return a && a.art ? [a.art, ...(a.fallbacks || [])] : [];
  }

  // The #1 cover's colours as a theme, or null. Its own CORS request: the chart's <img>s aren't
  // readable.
  async function coverTheme(urls) {
    const px = await topCoverPixels(urls);
    return px ? th.derive(px) : null;
  }

  // The #1 cover's pixels (coverPixels), loaded once per cover for both "album of the year" and
  // the page's background (AOTY-96): one CORS fetch, not two.
  let topPixels = {key: "", promise: Promise.resolve(null)};
  function topCoverPixels(urls) {
    const key = urls[0] || "";
    if (key !== topPixels.key) {
      topPixels = {key, promise: key ? loadCover(urls, {cors: true}).then(coverPixels, () => null) : Promise.resolve(null)};
    }
    return topPixels.promise;
  }

  // Paint a theme's tokens (null: the default), and tell the background (AOTY-67) its new colours.
  function applyTheme(tokens) {
    th.apply(tokens);
    backdropColors();
    // The share image (AOTY-70) draws from the same tokens, so its tests cover what's on screen.
    shownTokens = th.complete(tokens || th.THEMES[th.DEFAULT]);
    cardSoon();
  }

  let matchKey = "", matchTokens = null;  // the cover the "album of the year" colours came from
  async function showTheme(id, withFade) {
    const gen = ++themeGen;
    shownTheme = th.IDS.includes(id) ? id : th.DEFAULT;
    markSwatches();
    if (shownTheme !== th.MATCH) {
      fade(withFade);
      return applyTheme(th.tokens(shownTheme));
    }
    const urls = topCovers(themeChart);
    const key = urls[0] || "";
    if (key !== matchKey) {
      matchKey = key;
      matchTokens = key ? await coverTheme(urls) : null;
      if (gen !== themeGen) return;  // another pick, or another page, since
      withFade = true;  // a cover's colours arrive after the first paint: settle into them
    }
    fade(withFade);
    applyTheme(matchTokens);
  }

  // Off a themed page (intro, a message, "your groups"): the default, no picker.
  function clearTheme() {
    themeGen++;
    themeChart = null;
    themePick.reset(th.DEFAULT);
    shownTheme = th.DEFAULT;
    applyTheme(null);
    renderThemeTools();
  }

  // A window with no #1 to read (AOTY-130: loading after a change in place, or a panel in the chart's
  // place): "album of the year" fades to the default until a chart brings one. Other themes stay.
  function noChartTheme() {
    if (!themeChart) return;
    themeChart = null;
    if (shownTheme === th.MATCH) showTheme(th.MATCH, true);
  }

  // A user chart was painted (first paint or in place).
  function themeForChart(chart, lower, repaint) {
    themeForPage({kind: "user", id: lower}, chart, repaint);
  }

  // A user's or a group's page, whatever its chart's state (user, 2026-11-25: a theme doesn't
  // wait for the chart). chart: the one on screen, or a first visit's (null, or one that ranks
  // nothing yet), which may still carry the saved theme; "album of the year" has no #1 to read
  // until a chart ranks something, and keeps the default until then. A group's member view
  // (?user=) only re-ranks the page: the theme and its #1 stay the group's.
  function themeForPage(target, chart, withFade = false) {
    themePick.setTarget(target);
    themeChart = chart && !(target.kind === "user" && fv.isFirstVisit(chart)) ? chart : null;
    // With no chart (or a first visit's, which carries no theme) the stored theme is unknown, not
    // the default (AOTY-157): the remembered one stays on screen and in storage until the status
    // says, so a light page doesn't flash dark on every reload while its chart is made.
    const unknown = !chart || (chart.theme === undefined && target.kind === "user" && fv.isFirstVisit(chart));
    if (unknown) {
      themePick.setSaved(null);
      const back = themePick.recall(target);
      showTheme(themePick.picked || (back && th.IDS.includes(back) ? back : th.DEFAULT), withFade);
      renderThemeTools();
      backgroundForPage(target, chart);
      return;
    }
    themePick.setSaved(chart && th.IDS.includes(chart.theme) ? chart.theme : th.DEFAULT);
    themePick.remember(target, themePick.saved);
    showTheme(themePick.picked || themePick.saved, withFade);
    renderThemeTools();
    backgroundForPage(target, chart);  // the page's other style (AOTY-96)
  }

  // The status API (a user) or GET api/groups/<id> (a group) carries the stored theme too, which
  // is newer than a chart.json the restyle hasn't reached, and the only source while there's no
  // chart at all.
  function themeFromStatus(s) {
    if (!s) return;
    const id = themePick.fromStatus(th.IDS.includes(s.theme) ? s.theme : th.DEFAULT);
    if (id !== null) showTheme(id, true);
  }

  // The theme a page last had, per viewer (AOTY-75): painted before chart.json arrives, so a
  // light page doesn't open dark and then flip. A convenience only: chart.json and the status
  // stay the truth, and replace it as soon as they arrive. "album of the year" isn't painted early
  // (its colours need the #1 cover). Storage can be blocked: then there's just no head start.
  function paintRememberedTheme(target) {
    const id = themePick.recall(target);
    if (id && id !== th.MATCH && th.IDS.includes(id)) applyTheme(th.tokens(id));
  }

  // A group's owner is only known once GET api/groups/<id> answers; until then, no picker.
  const isThemeOwner = () => {
    const t = themePick.target;
    return !!t && canWrite() && th.ownsTheme(t, me.username, t.kind === "group" && groupInfo ? groupInfo.owner : null);
  };

  function renderThemeTools() {
    renderBackgroundTools();  // the page's other style, for the same owner (AOTY-96)
    const owner = isThemeOwner();
    $("theme-tools").hidden = !owner;
    if (!owner) {
      $("theme-row").hidden = true;
      $("theme-toggle").setAttribute("aria-expanded", "false");
      return;
    }
    buildSwatches();
  }

  let swatchesBuilt = false;
  function buildSwatches() {
    const row = $("theme-row");
    if (!swatchesBuilt) {
      swatchesBuilt = true;
      for (const id of th.ORDER) {
        const b = row.appendChild(document.createElement("button"));
        b.type = "button";
        b.className = "pill swatch";
        b.dataset.theme = id;
        const dot = b.appendChild(document.createElement("span"));
        dot.className = id === th.MATCH ? "swatch-dot cover" : "swatch-dot";
        dot.setAttribute("aria-hidden", "true");
        const t = th.THEMES[id];
        if (t) {
          dot.style.setProperty("--sw-bg", t.bg);
          dot.style.setProperty("--sw-a", t.accent);
          dot.style.setProperty("--sw-b", t.accent2);
        }
        b.append(th.LABELS[id]);
        b.addEventListener("click", () => pickTheme(id));
      }
    }
    // "album of the year" shows the current #1 in its dot.
    const cover = row.querySelector(".swatch-dot.cover");
    const url = topCovers(themeChart)[0];
    if (url) cover.style.setProperty("--sw-img", `url("${url.replace(/["\\]/g, "")}")`);
    else cover.style.removeProperty("--sw-img");
    markSwatches();
  }

  function markSwatches() {
    for (const b of $("theme-row").querySelectorAll(".swatch")) {
      b.setAttribute("aria-pressed", String(b.dataset.theme === shownTheme));
    }
  }

  $("theme-toggle").addEventListener("click", () =>
    toggleStyleRow($("theme-row"), $("theme-toggle"), $("background-row"), $("background-toggle")));

  function pickTheme(id) {
    if (!isThemeOwner()) return;
    themePick.pick(id);  // saves THEME_SAVE_MS later, to the page's target as it is then (a rename)
    showTheme(id, true);
  }

  // ---- the owner's background picker (AOTY-96) --------------------------------------------------
  //
  // Beside "theme" (user decision 2026-11-28: the page's two style options), for the same owner:
  // "none" first, then every background alphabetically (backgrounds.pickerOrder). A pick shows at
  // once (a 0.6 s fade, a cut under reduced motion) and saves THEME_SAVE_MS later, as a theme does;
  // until that save lands, the pick wins over polls and chart.json (backgroundFromStatus).
  let bgPillsBuilt = false;

  function renderBackgroundTools() {
    const owner = isThemeOwner() && !!bgs && bgs.ids().length > 0;
    $("background-tools").hidden = !owner;
    if (!owner) {
      $("background-row").hidden = true;
      $("background-toggle").setAttribute("aria-expanded", "false");
      return;
    }
    if (!bgPillsBuilt) {
      bgPillsBuilt = true;
      for (const id of bgs.pickerOrder(bgs.ids())) {
        const b = $("background-row").appendChild(document.createElement("button"));
        b.type = "button";
        b.className = "pill swatch";
        b.dataset.background = id;
        b.textContent = id;
        b.addEventListener("click", () => pickBackground(id));
      }
    }
    markBackgroundPills();
  }

  function markBackgroundPills() {
    const shown = bgPick.picked || bgPick.saved || "none";
    for (const b of $("background-row").querySelectorAll("[data-background]")) {
      b.setAttribute("aria-pressed", String(b.dataset.background === shown));
    }
  }

  // One row open at a time: theme's or background's.
  function toggleStyleRow(row, toggle, other, otherToggle) {
    row.hidden = !row.hidden;
    toggle.setAttribute("aria-expanded", String(!row.hidden));
    if (!row.hidden) {
      other.hidden = true;
      otherToggle.setAttribute("aria-expanded", "false");
      (row.querySelector('[aria-pressed="true"]') || row.querySelector(".swatch")).focus();
    }
  }
  $("background-toggle").addEventListener("click", () =>
    toggleStyleRow($("background-row"), $("background-toggle"), $("theme-row"), $("theme-toggle")));

  function pickBackground(id) {
    if (!isThemeOwner() || !bgPick.target) return;
    bgPick.pick(id);  // saves THEME_SAVE_MS later, to the page's target as it is then (a rename)
    pageBackdrop(id);
    markBackgroundPills();
  }

  // ---- routing ---------------------------------------------------------------------------------

  $("kamp-link").addEventListener("click", () => track("event", "kamp_click"));

  const signinFailed = signinResult();
  const meReady = loadMe();
  meReady.then(() => {
    track("checkSignIn", me, signinFailed);
    startGroupOnReturn();
  });
  // A bare or junk year, or a current year's /all, is rewritten to the canonical path before routing
  // and the page view (AOTY-118), so the view's template carries the real year.
  const parsedRoute = years.parseRoute(location.pathname.startsWith(BASE) ? location.pathname.slice(BASE.length) : "",
                                       years.now(document));
  if (parsedRoute.kind !== "other" && parsedRoute.rewrite) {
    try { history.replaceState(null, "", `${BASE}${years.routePath(parsedRoute)}${location.search}`); } catch (_) {}
  }
  shownRoute = routeHere();  // what popstate compares against (AOTY-130)
  const routedGroup = routeGroup();
  const name = routedGroup === null ? routeName() : null;
  if (routedGroup !== null) {
    showGroup(routedGroup);
  } else if (name === null) {
    showIntro();
  } else {
    showUser(name);
  }
  // One page view per load (AOTY-38), once routing has settled the path: showIntro has already
  // sent any other path to the base. Later replaceStates call setPage(), never a new page view.
  track("pageView");
})();

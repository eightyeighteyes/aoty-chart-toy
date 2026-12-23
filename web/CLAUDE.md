# web/: the page

Notes for `web/src/` (the shell, `app.js` and its pure modules) and `web/test/`. Cross-cutting rules (years, rankings, usernames, MusicBrainz) are in the root `CLAUDE.md`.

## Intro page and kamp chrome (AOTY-23, 2026-11-23)

- Brand (Brand Guardian, 2026-11-21): **"a kamp toy"**, an endorsement, not a sub-brand. Every
  page gets a slim bar: kamp's record mark (inline SVG, from kamp-site's favicon) and "a kamp
  toy" in DM Sans, periwinkle `#7c86e1` (about 5.9:1 on `--bg`), linking to kamp.fm. Periwinkle
  stays in the chrome; the chart keeps its coral/gold poster look.
- **Two endorsements in the top bar** (user, AOTY-29, 2026-11-23): "a kamp toy" at the start and
  "inspired by the community of New Bands for Old Heads" (linked to its Substack) at the end.
  - New Bands for Old Heads is a **primary endorsement**: it belongs in the header, not the footer.
  - Keep the two visually separate: opposite ends of the bar, no shared colour, nothing joining
    them (no "×"). New Bands for Old Heads is never periwinkle, and keeps its own casing.
- **Credits footer** (AOTY-29) on every page, outside `main`: data from last.fm with a "powered by
  audioscrobbler" text link to Last.fm, release years from musicbrainz, covers from last.fm and
  the cover art archive, "not affiliated…".
  - Chart pages add `#footer-user`, the user's Last.fm profile link (ToS 2.7). `state()` hides it.
  - The footer has no id on purpose: nothing may overwrite it with `textContent`.
  - Last.fm's API terms (read 2026-11-23): no Last.fm logo or marks without written approval
    (7.1), and its brand-guidelines page is a 404, so the credit is text. Open questions on
    artwork, commercial use and publicity are AOTY-44; album links to Last.fm are AOTY-43.
- **Support link** (AOTY-111): "💿 support kamp" in the credits footer, a plain `<a id="support-link">` to
  `buymeacoffee.com/88eyes` (new tab, `noopener noreferrer`, `referrerpolicy="no-referrer"`), on every page.
  - It borrows Buy Me a Coffee's button look (black outline and text, fill `#7c87da`) but none of its
    widget: no script (the CSP allows none), no font, no iframe.
  - **The fill is fixed, never `--kamp`**: black on a light theme's `--kamp` (#4c55b8) is ~3:1.
    `web/test/support_link.test.mjs` checks 4.5:1 on every theme.
  - `.credits a.support-link` outranks `.credits a`; hover and focus restate the text colour, and
    `text-shadow: none` keeps the aurora's halo off black text.
  - Counted as `support_click` (no params; click and middle-click).
- Voice: lowercase, short, warm; explain waits plainly; never snarky about taste; no hype.
  - **No "gen AI" flourishes** (user, AOTY-113, 2026-11-30). "your 2026, pressed to wax", "the albums
    you actually lived with, pressed into a chart" and "charts are pressing right now" were cut. The
    headline is "your 2026 in records". Waits say "making" or "being made". "press my chart" and its
    "pressing…" button state are the one vinyl nod left.
- **The chart pages' eyebrow links to the intro** (AOTY-109): a static `#home-link` inside
  `#eyebrow`, same tab, underlined only on hover. `heading()` sets the link's text, never the
  eyebrow's, so a repaint can't drop it. The intro's own eyebrow stays plain. Counted as `home_click`.
- **Product name undecided** (user): the placeholder is `build_shell.NAME` = "albums of the
  year" (header), title "albums of the year · a kamp toy". Avoid "AOTY" alone and "Wrapped".
- The intro validates through `POST sync` (it checks `user.getInfo` and starts the sync the
  visitor wants anyway); the chart page's own POST then answers `in_progress`. A private
  profile is only known there if a sync already found it within the cooldown; otherwise the
  chart page says so when its sync hits Last.fm error 17.
- Preview every intro message with `serve_shell.py`'s special names: `nobody*`, `lastfm-down`,
  `busy-busy`, `broken`, `private-*`, and AOTY-26's `capacity*`, `too-many`, `throttled`. The
  queue screen: `caller*` (a minute in line), `crowded*` (throttled polls that recover).

## First visit (AOTY-24, 2026-11-22)

- User decisions: the progress visual is the **crate-dig cover wall**, not a tonearm or VU
  meters. **Cut:** phase labels (corny), liner-notes lines, and a "record of the year" reveal:
  the #1 can still change while albums are dated, so a reveal would be a false moment.
- **A first visit = nothing ranked yet**: no chart.json, *or* a chart whose By Play (`album`)
  ranking is empty (By Track until AOTY-63). The first build runs before the mb lane dates anything, so that empty chart is the usual
  first chart, not an edge case. The first chart that ranks anything paints with its animation.
- Data: a first sync fetches **one** getRecentTracks page before the weeks and writes the users
  row's `preview` (a JSON string, because `dynamo.from_item` drops lists). The cover harvest reuses
  that page. A retry skips it if `preview` exists. The chart builder REMOVEs `preview` once a chart
  ranks anything. `progress` gains `albums` and `top_*` (all plays, any release year) and is written
  **every week**, not only at the 8-week checkpoints.
- Progress shown only moves forward (`makeProgress`): a retried sync recounts `weeks_total` as the
  weeks left. The banner stays the one live region; it changes only on a stage or a quarter.
- Counts say "plays", not "scrobbles": charts leave out album-less scrobbles.
- Ends: every album checked and none from the year ("none"); the chart stopped rebuilding with
  albums unchecked, or 10 minutes passed ("stalled").
- **"late"** (AOTY-143, 2026-12-19): the sync finished but its chart hasn't been built yet. On staging the
  chart builder's requests waited up to ~22 minutes while the status reported `building` for only 5
  (`BUILDING_MAX`), so a page with no chart said "couldn't build a chart this time" and a reload showed
  it fine. Now idle with no album totals and a sync finished within 6 hours (`fv.LATE_MAX_MS`; a chart
  request waits in the chart queue, AOTY-144: until processed, two failed runs send it to the DLQ, or
  retention expires; there is no async max event age since AOTY-145), or a watch timeout while `building`, says "making your chart… this
  page will catch up on its own" and watches quietly (every 30 s for 30 minutes, then every 5 until 6 h
  past the sync). Past 6 h, or with no finished sync, `gaveUp` is honest. No server change: a 6 h
  `building` would hide "ready to see your chart?" for members synced only by group visits.
  Preview: `serve_shell.py`, `user/late1`.
- **Since-release windows carry their own totals** (AOTY-146): `albums` is the window chart's
  (`lambdas/CLAUDE.md`, "A window's album totals"), null until a build newer than every year's sync, so
  "none" means nothing in the whole window is dated X, and null reads "late". `scrobbles` is the window's
  sum (the "we read N plays" line); there's no `so_far`, so a window's panel has no so-far line.
  `firstVisitEnd` didn't change.
  Preview (AOTY-165): `serve_shell.py --sample alice`, then `user/<name>/2020/all` with a `window-` name. Each builds a
  users row (`all_albums_<X>`, `all_pending_<X>`, `all_hits_<X>`, `all_built_at_<X>`, per-year `finished_at`) and answers
  through the real `api_core.window_status` (`tests/test_serve_shell.py` keeps it equal to the api handler's):
  `window-making1` (the default year reads 15 s, then building: "making your chart"), `window-none1` (built, 40
  albums, no hits: "no 2020 albums here yet"), `window-stalled1` (12 of 40 unchecked: "still checking release
  years"), `window-late1` (build older than the last finish, no totals: "making your chart", taking longer),
  `window-hits1` (12 hits: the chart paints once the sync starts).
- **Never send people away to come back** (user, 2026-11-25: "they'll never come back"; AOTY-79).
  The queue line says "stay put: it starts the moment you're up." "stalled" isn't a real
  end: its panel says "this page will catch up on its own", and the page keeps polling every 30 s
  for 30 minutes (`STALLED_WATCH_MS`), painting a chart that ranks something over it, or turning to
  "none". Capacity refusals still say "come back soon": they're refusals, not waits.
- **The wall shows only covers that loaded** (user decision 2026-11-25, AOTY-66).
  - Never a blank, half-loaded or broken cover, and never an artist-name tile; the chart keeps its
    tiles.
  - Each cover loads off-screen (`app.js` `loadCover`, shared with AOTY-65's theme and AOTY-67).
  - It's added at the end **in arrival order**, not most recent first, so tiles already there
    never move.
  - It fades in staggered by its place in a burst. Under reduced motion covers just appear.
  - Covers that fail every URL, and albums with no art, are dropped (`firstvisit.wallSources`), so
    the wall may be smaller. The wall stays hidden until its first cover lands.
  - Gotchas:
    - The loaded `<img>` itself goes on the wall, so each cover is fetched once.
    - It has no `data-artist`, so the global `coverFallback` never touches it.
    - `decode()` rejecting after `load` (Firefox) still counts as loaded.
    - SVGs need `width`/`height`, or Firefox's `naturalWidth` is 0.
- **The wall drifts in rows** (user decision 2026-11-25, AOTY-68: slow drift, rows at slightly
  different speeds).
  - Up to four rows of fixed-size covers (`firstvisit.wallRows`). Loaded covers go round-robin, so
    rows grow evenly, and new covers land at a row's end.
  - Each row sways ±28 px (±20 on phones) with its own period, 46/59/72/85 s, and neighbours go
    opposite ways (`firstvisit.drift`). Reduced motion: still.
  - Rows are wider than the wall by the sway on both sides and the wall clips them, so a sway never
    shows a bare edge or scrolls the page sideways. The edges fade by `mask-image`, which also
    carries the old 0.5 opacity: one effect, not two.
  - The rows' infinite transforms keep them on their own layers (Seam fix 1's condition).
    Offscreen pixel samples with and without WebGL found the background exactly `--bg`; redo
    that after changing the wall's layering.
- Preview with `serve_shell.py`: `newbie*` (the whole flow, about 40 s) and `nothing*`. The fake
  status goes through `api_core.status()` from fake rows. The fake wall mixes ready, slow
  (`<base>preview/slow-cover`, up to 10 s), broken and missing covers.

## Group editing UI (AOTY-52, 2026-11-24)

- User decisions: the sign-in state is **its own quiet row under the top bar**, right-aligned,
  never between the two endorsements. "Start a group" is on the intro (signed-in only) and in the
  "your groups" dialog.
- `api/me` carries `group_writes` (signed in or not). Where it's off, the page
  shows no sign-in row, no "start a group" and no edit controls. A 503 from `me` is "unknown",
  never "signed out".
- **One poller per group page**, with a generation counter checked after every await. A rename
  moves the slug, and a stale loop for the old id would paint "there's no group here".
- **A rebuilt chart isn't a ready one:** after an edit, the banner follows `GET api/groups/<id>`
  and the chart's `waiting`, not only `generated_at` (`groupedit.rebuild`). Its count is the sub line's
  since AOTY-160 (below, "One loading count").
- **Refusals are mapped by the body's `error` first:** a 404 is both "unknown user" and "no such
  group". Ownership is `group.owner`, not membership: an owner who removed themselves still owns it.
- Live regions: only the banner speaks on its own; the rest answer the visitor's own action
  (`tests/test_build_shell.py` lists them).

## Sign-in and groups visibility (2026-11-28)

- A tester never found sign-in or groups. User decisions:
  - **Sign-in is a pill** at the right of the account row (still under the bar, never between the
    endorsements), reading "sign in with last.fm", with "sign in to decorate your page, make groups,
    and be awesome" under it (`#account-tag`).
  - **Signed in, the row is two pills: your name and "your groups"**, the latter with a count
    (owned plus others' groups, from `me/groups` and `me/memberships` on load). Your name opens a
    dialog (`#you`): "alice [last.fm]" (your page, your profile) over "sign out" and "sign out
    everywhere". Escape or the backdrop closes it.
  - **The intro's groups line shows signed out too**: "sign in to start a group". The privacy line
    says "no login needed for your chart".
  - **A user page's painted chart ends with "compare with friends"** (`#groups-cta`, a panel, so no
    background shows through). Signed out it signs in; signed in it opens "start a group".
- Signing in from either prompt comes back with `?start=group`, which opens "start a group" once
  api/me answers and is then taken out of the address (`startGroupOnReturn`).
- Analytics: `groups_prompt` with `at` (`intro`, `chart`), on the prompt's sign-in or start.

## "Ready to see your chart?" (AOTY-110, 2026-11-30)

- Under a painted user or group chart (member views included), `#make-cta`: "ready to see your
  chart?" and the intro's form (`#make-form`, bound once, `bindLookup(form, "chart")`). On user pages
  it sits above "compare with friends", whose sign-in only comes back to the page being viewed.
- **Who sees it** (`intro.makePromptShown`, user decisions):
  - Signed out, or `api/me` unknown (503, network): shown. Hidden until `api/me` has answered, so
    it never flashes.
  - Signed in: one `GET api/users/<me>/status` (`intro.ownChart`). A built chart **or a first sync
    that's queued, reading or building** hides it; a 404 or a bare row shows it, prefilled with
    their name (never over typing). A failed check shows it.
  - **Never under the visitor's own chart**: not on their signed-in name's page, and not on a page
    for a name this browser pressed a chart for (`localStorage` `aoty-mine`, newest 5, written on
    any form's successful submit), nor a group with one of them as a member. Most people press
    their chart signed out, so without it they'd be asked to make the chart they're looking at.
- `painted` is worked out at render time (`shareTarget && current !== null`): a group's
  "making" panel has a share target but no chart.
- Analytics: `intro_submit` gains `at` (`intro`, `chart`, `state`).
- Preview: signed in as alice (has a chart), any unknown name (no chart, prefilled), `syncing-1`
  (mid first sync), or `me-down` (`api/me` answers 503).

## Analytics (AOTY-38, 2026-11-24)

- User decisions: **kamp.fm's GA4 property** (`G-QNJVBYWDYN`, kamp-site's), content group `aoty`,
  so the toy → kamp.fm → `file_download` funnel (kamp-site already sends that event) is one
  property. Prod only: `deploy.yml` passes `build_shell.py --ga-id` for prod; staging builds with
  none. **Group slugs are sent** (`group_id`, plus `group_size` on `group_loaded`); **usernames never
  are**.
- **The guarantee is in `kampstats.js`, not in GA settings.** Everything sent comes from templates
  (`/toys/aoty/user/:name`, fixed titles, referrers cut to an origin or templated) and the `EVENTS`
  allowlist. Every `replaceState` or `pushState` that changes the path (and every `popstate` the page
  handles in place, AOTY-130) is followed by `track("setPage")`. A new
  event or param means adding it to `EVENTS`, and the sentinel test checks that no username leaks.
- **One page view per load**, sent by hand after routing (`send_page_view: false`). GA's "page
  changes based on browser history events" must stay off in the stream (shared with kamp.fm,
  which makes no history calls): the member filter alone would be a page view per pick, and since
  AOTY-130 every year pick and window switch too.
- The file is called `kampstats.js` because filter lists block same-origin `analytics.` paths. app.js
  reaches it only through `track()`, which does nothing when it's missing and swallows its errors.
- Events that navigate away (`intro_submit` ok, `group_create`, `kamp_click`) rely on gtag's beacon
  flush on page hide.
- `sign_in` is counted from a sessionStorage mark set on the sign-in link, once `api/me` names
  someone. `last.fm` is on the property's unwanted-referrals list, so the return trip doesn't start
  a new session.
- The kamp.fm link has `referrerpolicy="origin"`: same-origin referrers carry the full path, and
  kamp.fm's own gtag doesn't template it.
- Preview: `tools/serve_shell.py --ga-id G-QNJVBYWDYN`. Off kamp.fm every hit has `debug_mode`, so it
  shows in DebugView and the property's developer-traffic filter keeps it out of reports.

## User themes (AOTY-65, 2026-11-25)

- User decisions:
  - **The owner sets their user page's theme and every visitor sees it.**
  - The choices are the poster look (the default), kamp's 8 dark palettes, and a theme from the
    chart's #1 cover, labelled **"album of the year"** (id `match1`; "match my #1" was only the
    ticket's working name).
  - The picker lists **"album of the year" first, then the presets in rainbow order** by accent hue
    (`theme.ORDER`, red first). The default's id stays `poster`, but it reads **"oranger"**.
  - Visitors see a new pick **within seconds** (a restyle, not the next build).
  - "album of the year" **fades in** once the #1 cover loads, with no fade under reduced motion.
  - Groups (AOTY-76) and light themes (AOTY-75) are their own stories (both below).
- **The ids are an allowlist.**
  - Two copies: `lambdas/common/themes.py` and `web/src/theme.js` (`tests/test_themes.py` keeps them
    the same), plus `kampstats` `theme_set`, which a JS test keeps in step.
  - Only an id is stored or published, never colours or CSS.
  - A new preset means all three places, and its contrast must pass `web/test/theme.test.mjs`.
- **Contrast is tested:** every preset and derived theme keeps text at 4.5:1 on bg and panel,
  muted and both accents included, on-accent on both accents, and kamp's periwinkle on bg.
  - Kamp's values are kept wherever they pass. Measured 2026-11-25: `textDim` on the panel fails in
    beach house (4.27), blackpink (4.46), deep purple (3.78) and golden smog (4.48), and deep
    purple's accent is 4.48. Those are lifted (theme.js header).
  - `accent2` is picked per preset, because the poster has two accents.
- **All of app.css's colours are tokens.** `--line`, `--on-accent`, `--tile` and `--bg-seam` were
  added, and the overlays use `color-mix` with `--bg`.
  - Seam fix 2's other end is `--bg-seam` (`theme.seamOf`: blue ±1, never wrapping), and
    `test_build_shell` still guards it.
  - `.theme-fade` transitions colours only, never transforms, so no layers are promoted (Seam fix).
- **Where it lives:**
  - The users row's `theme`, set by `POST api/users/<name>/theme` (the owner only, through
    `session_user`). It needs an existing row (404 `no_chart`), and `group_writes` is its kill
    switch too.
  - The api then sends the chart Lambda `{"username", "restyle": true}`, which copies **the row's**
    theme (never the event's: async events repeat) into the published chart.json, without a build.
  - Full builds carry it as well. The default is left out of chart.json.
- **On the page:**
  - **A theme doesn't wait for the chart** (user, 2026-11-25). The owner's picker and the saved
    theme show on their page in every state, the first-visit screen included (`themeForPage`).
    - The saved theme comes from chart.json or, with no chart yet, from the status API's `theme`.
    - "album of the year" stays on the default until a chart has a #1 to read.
    - The api's one remaining need is a users row (404 `no_chart`, "still being set up"). A
      visit's sync request creates it, so it's only a moment. The check stays because a bare
      theme-only row would read as a known user and skip the new-user guards.
  - `clearTheme()` runs on every view that isn't a themed page: state, intro.
  - Once the owner picks in a page session, their pick wins over a re-fetched chart.json, which
    may not be restyled yet.
  - "album of the year" uses its own `new Image()` with `crossOrigin` (the chart's `<img>`s aren't
    readable), drawn at 32×32. A tainted canvas or a grey cover keeps the default.
- Preview: `tools/serve_shell.py --sample alice --port 8001`, then "sign in with last.fm" (alice)
  shows the picker; the stand-in API writes the theme into the preview chart at once.
- **Group themes (AOTY-76, 2026-11-25).** The group's owner (`group.owner`, not membership) picks,
  with the same choices and picker. Decisions:
  - **A member's view (`?user=`) keeps the group's theme**: the filter only re-ranks the page.
  - **"album of the year" on a group reads its By Listener #1** (then `track`, then `album` on
    older charts), never a member's re-ranked #1 (`theme.topRanking`).
  - Stored on the group's **meta item** (`theme`, `theme_set_at`) by `POST api/groups/<id>/theme`,
    one conditional update that is also the owner check. `GET api/groups/<id>` carries it, like the
    status API does for a user. The restyle event is `{"group", "restyle": true}`.
  - **Rename vs save:** rename copies the meta, and its delete of the old meta requires
    `theme_set_at` unchanged, so a save in between cancels the transaction and the retry re-reads.
    The page reads the target when its save timer fires, so it posts to the new slug.
  - The page code keys on a **target** `{kind, id}`, not a username (`theme.themeKey`, `savePath`,
    `ownsTheme`). A group's remembered theme is `aoty-theme:group:<slug>`, so a slug equal to a
    username never shares its key.
  - Preview: `group/full-house` signed in as alice (its owner); `bobs-crew` is bob's.
- **One controller for both pickers (AOTY-128, 2026-12-18).** `web/src/stylepick.js`'s
  `createStylePicker` holds what the theme and background pickers share: the target, stored and
  picked ids, the save timer (target read when it fires), the save's moved rule, rollback and error
  words, the remembered value and `followRename`.
  - Each kind keeps its own `forPage`/`clear` in `app.js`, because those differ:
    - a background's stored value is null until known, and resets on a new page;
    - a theme falls back to the default;
    - a background shows only once known, keeping the remembered head start;
    - clearing a background drops a `?bg=` preview.
  - `test_build_shell` fails if any of the old duplicated names come back. `app.js` has no runtime
    tests, so that guard is the wiring net.
- **Light themes (AOTY-75, 2026-11-25).** User decisions:
  - Seven light presets, named after bands and musicians, one per hue like the dark set: white
    stripes, tangerine dream, yellow magic orchestra, mint royale, the blue nile, lavender diamond,
    and **gabbie** (New Bands for Old Heads' RIYL Old Heads palette; the name is cleared).
  - gabbie's headings are **Arial**. The first visit goes light too, aurora included, and the
    periwinkle darkens on light pages (`LIGHT_KAMP` `#4c55b8`).
  - The picker lists dark presets, then light ones, each group in rainbow order.
- **Tokens they added** (`theme.complete` fills defaults for dark and derived themes):
  - `scheme`: `apply` sets `color-scheme` and `data-scheme` on `<html>`. app.css keys light-page
    rules on `html[data-scheme="light"]`: a lighter hero shadow, and a wall mask at 0.85, because a
    0.5 mask over white washes covers out where over black it only dims.
  - `kamp`: the periwinkle, per theme.
  - `tileInk` and `tileEnd`: the artist-name tile's text and its gradient's end, which eases back
    toward the tile until the name reads in the middle. For beach house, green day and golden smog
    that slightly tames a light accent under light text.
  - `font`: gabbie's `display-arial`. Every display rule reads `--font-display`, `--display-weight`
    and `--display-track`. Arial is 700, because it has no 800, and tracked looser, because its
    glyphs collide at Bricolage's tight spacing.
- **gabbie's own `#ec4899` is ~3.5:1 on white**, too light for text. It colours the tiles, and the
  accents are deeper pinks.
- Rank numbers over covers keep a fixed light ink, whatever `--ink` is.
- A theme fade drops body's Seam fix 2 gradient while it runs, so the background fades instead of
  snapping, since gradients can't transition.
- **The last theme a page had is remembered per viewer** (`localStorage` `aoty-theme:<user>`) and
  painted before chart.json arrives, so a light page doesn't open dark. It's a convenience only:
  the chart and status replace it, and "album of the year" isn't painted early.
- **With no chart the stored theme is unknown, not the default** (AOTY-157). A first visit or a group's
  first build used to save "poster" as the page's theme, which painted dark and deleted the remembered
  value, so a gabbie page flashed dark on every reload (every 3 s while covers load) until the status
  faded it back. `themeForPage` now keeps the remembered theme on screen and in storage until the status
  or chart says. `test_build_shell` has the wiring guard.
- Offscreen captures: every light page's background samples are exactly its `--bg`, white
  included (Seam fix 2's `#fffffe`).

## Borealis (AOTY-67, 2026-11-25)

- User decisions:
  - **kamp's Now Playing "Borealis"** (aurora curtains) fills the viewport behind a **first visit
    only**, coloured by the wall's covers.
  - Ported: the flow, the 1 s palette crossfade, and the **surge band** when a new cover shifts
    the palette. Not kamp's cursor lean, rare flicker or title mask.
  - **The repo is GPLv3**, as kamp is (`LICENSE`). Every ported file has the same single author.
  - More backgrounds, picked at random, are AOTY-77 (see "Background registry").
- **`web/src/borealis.js`** is the port. Its header lists the kamp files and commit, and the pure
  parts are node-tested. Its palette code and program setup moved to `backgrounds.js` (AOTY-77);
  the shader, its timing and its loop stayed.
  - The engine is WebGL 1, low-power, `failIfMajorPerformanceCaveat`. It runs at a quarter of the
    resolution with DPR capped at 1.5, and at 30 fps.
  - **There's no GLSL compiler in CI.** `web/test/borealis.test.mjs` checks statically that every
    declared uniform is set by `draw()`, and that the palette is indexed only by the loop counter.
    The shader was compiled and drawn once by hand in Chromium (kamp's Electron, offscreen). Do
    that again after shader edits.
  - `mount()` returns null without WebGL. The page then stays exactly as before.
  - kamp rules kept:
    - A stopped loop (reduced motion, a hidden tab) lands a new palette directly.
    - A resize clears the buffer, so same-size resizes are skipped and real ones redrawn.
    - `destroy()` calls `WEBGL_lose_context`, because browsers cap live contexts at about 16.
- **On the page** (`app.js` "the aurora"):
  - It mounts 1.5 s into a first visit, so a chart that's already there never flashes it.
  - The canvas is fixed at `z-index: -1`, and `html.has-aurora` makes body's background transparent:
    negative z-index paints over the root's background but under body's. **The class stays until
    the 0.6 s fade-out ends**, or the canvas vanishes at once.
  - The first 6 wall covers load once, with CORS. A CORS failure still puts the cover on the
    wall, through a plain load, without colouring the aurora.
  - The palette is recomputed once per arrival burst and set only on a real change
    (`paletteChanged`), so a warm cache makes one surge, not six.
  - A theme change repaints its background (`applyTheme` → `auroraColors`).
  - Text gets a halo in the page colour. A panel would shift the layout when the aurora mounts.
- Preview: `tools/serve_shell.py --port 8001`, then a fresh `user/newbieN`.

## Background registry (AOTY-77, 2026-11-28)

- User decisions (sprint 1419):
  - kamp's chapel, bokeh, halation, sparks and wintermute are ported, each its own story (AOTY-99
    to AOTY-103).
  - **The random pick is per page, not per visitor**, stored server-side by AOTY-96 (see "Page
    backgrounds"); the page never rolls its own. "Random" is never a choice in a picker.
- **`web/src/backgrounds.js`** is loaded on every page, before app.js. It holds:
  - the shared palette code and `createQuad(gl, frag)`;
  - the **engine contract**, documented there: `mount(canvas, {bg, accent, reducedMotion, onLost})`
    returns `{setPalette, setColors, setStrength?, destroy}` or null;
  - `register`, `pick`, `load`, and the picker's `pickerOrder` and `savePath` (AOTY-96).
- **One list:** `build_shell.BACKGROUNDS` (id → file).
  - Each engine is a hashed asset that no `<script src>` names.
  - The page gets their URLs in the `#aoty-backgrounds` JSON block (`{{BGMAP}}`), and its ids are
    that map's keys.
  - **A new background is one entry there plus its file**, which calls
    `aotyBg.register("<id>", …)`. `test_build_shell` checks each file names its id.
- **`load(id)` adds the `<script src>` once** and resolves with what the file registered. It gives
  null for an unknown id, a failed load, or a file that registers nothing, and never retries in that
  page session. The CSP's `script-src 'self'` allows it.
- **On the page:** AOTY-96's backdrop controller replaced AOTY-77's first-visit-only lifecycle
  (see "Page backgrounds"). `?bg=<id>` previews one, and is read once at boot (routing rewrites the
  address).
- **One loop, two ways to draw.** `backgrounds.runLoop` is private.
  - It was extracted from Borealis by AOTY-103; AOTY-102 split it to add Canvas 2D.
  - It owns the rAF at `spec.fps` with `FRAME_MS - 1` of slack, the 0.25 s clock clamp, resizing
    only on a real change, visibility, `onLost`, `destroy`, and `scene.dispose`.
  - An engine file is a **scene**: it draws, and it owns its own palette fade. Borealis's
    `surge.cancel()` is its `onStart`.
- **`runShader`** (WebGL 1): it sets `uRes`/`uTime`/`uBg`, and the scene's `draw(gl, quad, frame)`
  sets the rest. `destroy` calls `WEBGL_lose_context`.
- **`runCanvas`** (Canvas 2D, AOTY-102):
  - The context is `{alpha: false}`. Every frame starts with `--bg`, in CSS px, at alpha 1 and
    source-over. A resize resets a 2D context's whole state, so all of it is set every frame.
    Never `clearRect`, which paints black on an opaque canvas.
  - `draw(ctx, frame)` gets `w`/`h` in CSS px, `scale`, `bg` and `light`.
  - `contextlost` ends it the way a lost WebGL context does. `destroy` sets the canvas to 0×0.
  - Sparks (AOTY-100) and Wintermute (AOTY-101) reuse it.
- **Shared helpers:**
  - `isLight(bg)` is `lum > 0.5`, the midpoint of the shaders' smoothstep. Canvas engines draw
    `multiply` on light pages instead of `screen`/`lighter`.
  - `spriteCanvas(side)` is an `OffscreenCanvas` with a 2D context, else a `<canvas>`.
  - `DrunkWalk` and `Pace` (Chapel's `RetargetPace`) live here.
- **Frames:** `frame.still` is any repaint outside the loop. `frame.atRest` is reduced motion's
  rest frame only, so a theme repaint never snaps an animation to its rest pose.
- **Tests:** `web/test/fakegl.mjs` has stand-ins for a WebGL context, a 2D context (it records ops
  and gradients), `OffscreenCanvas` (with or without `filter`), a canvas, and the rAF clock. With
  them, tests check that a mounted WebGL engine sets every uniform it declares.
- **No context means no background:** if `mount` gives null, the page stays as it was. Canvas 2D
  always gets a context, so it has no "slow GPU" exit.
- **The CSS keeps `canvas.aurora` / `html.has-aurora`**, whatever the engine and on every page.
- Preview: `tools/serve_shell.py --port 8001`, then `user/newbieN?bg=borealis`.

## Page backgrounds (AOTY-96, 2026-11-28)

- User decisions:
  - **User and group pages.** The owner picks, as for themes: `group.owner` on a group.
  - **"theme" and "background" are the page's two style options.** The background is a field of
    its own: `background`, `background_set_at`.
  - **Choices:** "none" first, then every ported background alphabetically. "Random" isn't one.
  - **A new page starts with a random engine**, stored once, so every visitor sees the same.
    **Pages with nothing stored get none.**
  - **The art comes first once the chart is built.** The background is never drawn over, or seen
    through, a cover, card, tile or row.
  - Colours come from the #1 cover (a group's By Listener #1). A built chart is calmer (strength
    0.6).
  - No frame-rate changes: kamp's tuning stays. Engines pause while hidden.
  - Member views keep the group's background. Share images and link previews never show it.
- **The server picks the random start** (`common/backgrounds.random_engine`, `Deps.rng` in tests):
  - **users:** `request_sync` passes one to `_mark_queued` for a new sync (no `last_synced_at`),
    written as `if_not_exists`, so a retry never re-rolls it and a pick is never overwritten;
  - **groups:** `group_create` passes one to `groups_store.create`.
  - So users mid-first-sync at deploy counted as existing (none), and a member first synced by a
    group add is a new page (random).
- **The allowlist is `common/backgrounds.py`**: `NONE` plus `ENGINES`, which
  `tests/test_backgrounds.py` keeps equal to `build_shell.BACKGROUNDS` and to `kampstats`'
  `background_set`.
  - Reads take only `ENGINES` ids (`backgrounds.engine`): status, `GET groups/<id>`,
    `chart_core.with_background`. An engine since removed shows nothing.
  - "none" is stored, but never published: absent means none.
- **Routes:** `POST api/users/<name>/background` and `POST api/groups/<id>/background` share the
  theme routes' code (`_post_style`, `group_style`, `groups_store.set_style`) and restyle.
  - The restyle copies both fields (`_restyle_published` returns `(chart, theme_changed)`), and the
    preview card is redrawn only for a theme change.
  - A rename's meta delete guards `background_set_at` like `theme_set_at`.
- **The page's backdrop controller** (`app.js` "the page's background"):
  - `setBackdrop(id)` keeps a matching id, so polls never remount WebGL. Any other id fades the old
    out and mounts the new; null fades it out.
  - **`state()` leaves it alone** (a group's "making" panel is redrawn on every poll). The intro
    and pages that don't exist (not found, private, a refusal, no group) call `clearBackground()`.
  - **Whose background** mirrors the theme's:
    - `backgroundForPage` (from `themeForPage`) and `backgroundFromStatus`;
    - `savedBackground` is null until chart.json or a status says, so a remembered head start
      (`aoty-bg:<kind>:<id>`) isn't cancelled by a page with no chart yet;
    - `pickedBackground` wins for the session once picked;
    - the remembered value moves with a group's rename.
  - **Colours:** the wall's covers on a first visit, the #1 cover on a chart. `topCoverPixels`
    shares one CORS load with "album of the year".
- **CSS while a background shows:**
  - tiles get `--panel` (cards, hero and rows already had it);
  - the header becomes a solid `--bg` box, drawn by a spread `box-shadow`, so nothing moves and no
    phone scrolls sideways;
  - the labels outside it get the halo.
- Preview: `tools/serve_shell.py --sample alice --port 8001`. The sample chart and
  `group/full-house` start with borealis. Each `newbieN` gets its own random start, seeded by its
  name, so it's the same on every poll and reload (`newbie1` sparks, `newbie2` halation, `newbie3`
  borealis, `newbie4` wintermute, `newbie5` chapel). Sign in as alice for the picker.

## Chapel (AOTY-103, 2026-11-28)

- **`web/src/chapel.js`** is kamp's Chapel, ported from kamp commit 10fd636: three stacked,
  feathered fields of cover colour that breathe, with dry-brush texture.
  - It's a scene on `runShader`, at kamp's tuning: 0.33 scale, 15 fps.
  - Dropped: the pointer's seam and field warmth, the art skip, the title band and `uTexture`.
- User decisions:
  - **The seams breathe their own faint glow.** In kamp only the pointer lit them. Each seam has its
    own 20–40 s cycle, at a quarter to all of `SEAM_AMBIENT` (0.45) of kamp's `GLOW_ALPHA`, and holds
    the middle at rest.
  - The rare bloom (every 90–300 s) stays. `aotyChapel.pop()` in the console forces one for a
    check by hand.
  - **Phones keep three bands.** If they read badly on a phone, the fix is a follow-up ticket.
- **Palettes:**
  - Field colours are sorted by luminance once per palette, then crossfaded over 4 s. They're never
    sorted per frame.
  - A palette set before the first live frame lands without a fade. That's the one `mountBackdrop`
    passes on a chart page.
  - The first palette from the covers never re-proportions the fields.
- **Re-proportioning** (7 s) comes from a new palette, paced by `RetargetPace` on the animation
  clock. The first one goes at once; any asked for within 7 s fold into one more when the window
  ends. Otherwise a first visit's wall bursts would keep the fields moving.
- **Light pages:**
  - Fields go on thicker (`LIGHT_ALPHA` 1.25) and a tone deeper (`LIGHT_TONE` 0.8).
  - Glows multiply toward their colour instead of screening, because `screen()` over white does
    nothing.
  - Measured with headless Chrome and SwiftShader: field pixels around `212,163,156` on white, and
    `103,86,77` on the dark `--bg`.
- `setStrength` scales the fields, the ground tint, the seams and the bloom together (`uDim`).
- **How it was checked by hand** (no GLSL compiler in CI):
  - A scratch page loads the three engine files and draws each shader, then reads pixels. Run it in
    headless Chrome with `--use-angle=swiftshader --enable-unsafe-swiftshader
    --allow-file-access-from-files --dump-dom`.
  - SwiftShader fails `failIfMajorPerformanceCaveat`, so the page calls `createQuad` and the
    scene directly, not `mount`.
  - Redo it after shader edits.
- Preview: `tools/serve_shell.py --port 8001`, then `user/newbieN?bg=chapel`. Signed in as bob,
  `group/bobs-crew` starts with chapel.

## Bokeh (AOTY-102, 2026-11-28)

- **`web/src/bokeh.js`** is kamp's Bokeh, ported from kamp commit d8ea676: eight soft orbs that
  drift on bounded walks, breathe, and now and then rack one or two small ones into focus.
  - It's the first Canvas 2D port, on `runCanvas`, at kamp's tuning: 0.25 scale, dpr capped at 2,
    30 fps.
  - Dropped: the pointer parallax, the art pane (`art` is null), the vignette, the `__kampGL` hooks.
- User decisions:
  - **Bokeh built the canvas base**, which AOTY-100 had been meant to.
  - **Fireflies stay**, always due, since there's no pointer to wait out.
- **Density:** kamp's bar holds with no art: over an hour, never blank, and a single orb under 2%
  of the time. It holds on 1600×1000, a 390×844 phone and a 1024×1366 tablet. Don't loosen the
  test to pass; bring the numbers.
- **The blur:**
  - Where `ctx.filter` exists (Chrome, Firefox), sprites are baked kamp's way.
  - **Safari and every iOS browser have no `ctx.filter`.** There `blurredStops` computes the same
    blur as a gradient of radius r + 3σ: a 2D Gaussian over the stops' hat functions, on
    premultiplied colour, cached per geometry.
  - Measured in headless Chrome, the fallback is within 1–3 alpha levels (of 255) of the real
    filter for heroes, mids, accents and the firefly.
  - The sharp disc has no blur there; its 1.5 px edge is only an anti-alias floor.
- **Palettes:**
  - The palette set right after mount lands, with no fade and no bloom.
  - Later ones crossfade over 1 s and bloom, at most once per `BLOOM_PACE_S` (7 s, `Pace`).
  - `onStart` drops a stale bloom, as kamp's `start()` does.
- **Light pages** draw orbs and the still gradient `multiply`. The firefly is `multiply` too, its
  core in its own colour.
  - No thicker paint was needed: one orb multiplied on white moves the page about as far as it
    screens on dark (127 against 121, summed RGB). Only yellow is fainter.
  - **Measure light against dark on the same orb**, never on two random frames. Two random frames
    once read as 81 against 148 and nearly led to a wrong fix.
- **Compositing:** screening onto `--bg` against kamp's transparent canvas over `--bg` differs by
  at most 4/255 on the dark `--bg`.
- `atRest` paints kamp's two-swatch gradient. Any other still draws the frozen field.
- `aotyBokeh.pop()` in the console brings a firefly at once.
- **How it was checked by hand:** a scratch page in headless Chrome
  (`--allow-file-access-from-files --dump-dom`).
  - It bakes each sprite with `ctx.filter`, then through a Proxy that hides `filter` (Safari), and
    compares their pixels.
  - Then it mounts the scene on dark and light pages.
  - Redo it after sprite changes.
- Preview: `tools/serve_shell.py --port 8001`, then `user/newbieN?bg=bokeh`. `group/carols-club`
  starts with bokeh.

## Halation (AOTY-99, 2026-11-28)

- **`web/src/halation.js`** is kamp's Halation, ported from kamp commit dfd8033: pixel-locked film
  grain, drifting dust glints, three breathing light leaks, gate weave, a burn and a hair.
  - It's a scene on `runShader`, at kamp's tuning: 0.5 scale, 20 fps. Grain blocks up below 0.5.
  - Dropped: the title mask, the cursor brightening glints, and the art-shown layout. The
    projection-screen wash and the stronger vignette always show.
- User decisions:
  - **The hair stays; the gate jolt is dropped.** A 0.6 s shake reads as the page stuttering.
  - With no cursor, a hair needs no idle wait. It still waits out a burn. Hairs come every 1–4
    minutes; `aotyHalation.pop()` in the console brings one now.
- **The burn** (kamp's track-change burn, fired here by a new palette):
  - **Paced at 30 s** (`BURN_PACE_S`, with `Pace`). One burn lasts 5.8 s, so a first visit's wall
    bursts (every ~400 ms) at Chapel's 7 s would keep the page amber about 83% of the time.
  - **The first palette after mount never burns, whenever it arrives**, and it starts the window.
    A chart's #1 pixels come from a CORS load after the first live frames, so "before the first
    live frame" (Chapel's rule) would burn every chart page on load.
- **Light pages** (kamp aimed glints, the wash and the burn's core at warm white, which vanishes on
  white), by `smoothstep(0.35, 0.65, lum(uBg))` as in Chapel:
  - the vignette is a quarter, so the header's solid `--bg` box doesn't sit on grey corners;
  - glints become dark specks of the palette, and the wash and burn core aim at a deeper amber;
  - the grain is half.
  - Measured with headless Chrome and SwiftShader on 400x300: on white, the corners are 234, the
    header's top centre 253, and the grain's sd about 6 (about 5–7 on the dark `--bg`).
- **Time:** leaks, weave, the dust drift and every envelope are computed in JS, in float64.
  `uGlintT` wraps at 600 s; every glint frequency is a whole multiple of 1/600, so the wrap is
  seamless. The dust drift wraps at `DUST_TILE * CELL`.
- **highp where there is one:** under mediump the grain hash bands.
- `uDim` (`setStrength`) scales the wash, the leaks, the burn, the grain, the glints and the hair,
  but not the vignette.
- **How it was checked by hand:** the same scratch page as Chapel's, run in headless Chrome with
  `--use-angle=swiftshader --enable-unsafe-swiftshader --allow-file-access-from-files --dump-dom`.
  It compiles FRAG, then draws the rest frame, a live frame, a burn and a hair on dark, white and
  gabbie-like `--bg`, and samples pixels. Redo it after shader edits.
- Preview: `tools/serve_shell.py --port 8001`, then `user/newbieN?bg=halation`. Signed in as bob,
  `group/paused-crew` starts with halation.

## Sparks (AOTY-100, 2026-11-28)

- **`web/src/sparks.js`** is kamp's Sparks, ported from kamp commit f02bbca: campfire sparks in the
  covers' colours, rising, curling and winking out over a low ember glow along the bottom.
  - It's a scene on `runCanvas`, at kamp's tuning: 0.5 scale, dpr capped at 2, 30 fps. It judders
    at 15.
  - The model is a fixed struct-of-arrays pool (`SparkField`, 260 sparks, 24 held back for the burst
    and the pop), so a frame allocates nothing.
  - Dropped: the pointer's gust, the art pane and the title's quiet.
- User decisions:
  - **No WebGL still means no background.** The page never falls back to a Canvas 2D engine.
  - **Light pages draw `multiply`** (Bokeh's rule), and the warm-white core takes the spark's own
    colour. The ember is source-over on both.
- **Bokeh's computed blur is shared now** (`backgrounds.js` `blurredStops`, `blurBasis`, `rgba`,
  `canFilter`). Engines load lazily per id, so one engine must never reach into another's file.
- **The burst** was kamp's track change. Here it's a new palette after the first one, at most once
  per `BURST_PACE_S` (7 s). A palette inside the window bursts when it ends, from the frame tick.
  `onStart` drops a waiting burst, so a hidden tab never replays one.
- **Palettes reach the field at most once per `GEN_PACE_S` (2.5 s).**
  - Each palette is a generation with its own baked sheet, and only `MAX_GENERATIONS` (3) live.
  - A first visit's wall bursts (every ~400 ms) would otherwise snap live sparks to new colours,
    and bake a sheet per burst.
  - 2.5 s × 3 generations covers a spark's 6.5 s life.
- **The first palette from the covers lands on every spark, with no burst, whenever it arrives**
  (Halation's rule): a chart's #1 comes from a CORS load after the first live frames. It starts both
  windows.
- **Prewarm:** 6 s on the first frame that knows the pane's size, so a page opens on a lit fire. It
  uses the scene's `rng`, so tests are deterministic. Under reduced motion it's skipped: the still
  composition (`stillFrame`, 48 fixed sparks) shows instead.
- Sheets re-bake when the backing pane height moves 5%, the scale changes, or the scheme flips.
- The rare pop needs no idle wait, since there's no cursor. `aotySparks.pop()` in the console
  brings one now.
- **How it was checked by hand** (headless Chrome, `--allow-file-access-from-files --dump-dom`, a
  scratch page that loads both files):
  - It bakes each size bucket with `ctx.filter`, then through a Proxy that hides `filter`
    (Safari). The fallback is within 4–6 alpha levels (of 255), and its total alpha is within 2%.
  - On a 400×300 frozen frame, the peak summed-RGB change is 452 on the dark `--bg` and 347 on
    white. The mean change per third, top / middle / bottom, is 0.1 / 2.8 / 23.3 on dark and
    0.1 / 2.2 / 26.9 on white.
  - Redo it after sprite changes.
- Preview: `tools/serve_shell.py --port 8001`, then `user/newbieN?bg=sparks`. Signed in as carol,
  `group/campfire` starts with sparks.

## Wintermute (AOTY-101, 2026-11-28)

- **`web/src/wintermute.js`** is kamp's Wintermute, ported from kamp commit f02bbca: a subdued,
  multihued snowfall.
  - It has three depth layers with their blur baked in, a faint haze from the top in the palette's
    first colour, and a rare close crystal.
  - It's a scene on `runCanvas`, at kamp's tuning: 0.5 scale, dpr capped at 2, 30 fps.
  - Dropped: the cursor's swirl and drag, the art pane and the title's quiet.
- **Flakes never die.** A flake that leaves the pane is reborn on the inflow boundary: the top, plus
  the upwind side while a gust blows. So a palette can't wait for turnover.
  - **`RecolorDips`** (kamp's `recolorDips.ts`, now in `backgrounds.js` beside `Pace`, since kamp
    shares it with Castalia) dips a flake out and back, changing its generation only near the dip's
    bottom, in a staggered wave.
  - New here: its `all` option dips every live flake.
- **The close crystal has two focus levels:** soft at full strength, sharp over it at the focus
  amount. It's never a crossfade, which dips to about 75% at its midpoint.
  - The white masks are baked once per scene, at 256 px. A palette or a scheme flip only re-tints
    them (`maskBakes` in tests).
  - There's no idle wait. `aotyWintermute.pop()` in the console brings one now.
- **The gust** was kamp's track change. Here it's a new palette after the first, at most once per
  `GUST_PACE_S` (7 s). One inside the window gusts when it ends, and `onStart` drops a waiting gust
  but keeps a waiting palette.
- **Palettes reach the field at most once per `GEN_PACE_S` (4 s), gusts included.**
  - A recolour wave takes up to 2.3 s (a 1.5 s spread plus a 0.8 s dip), so with 3 generations
    alive, each wave ends before the next forces another.
  - A gust applies the waiting palette only when that window allows (the new colours then come in
    from upwind); otherwise they follow within 4 s.
- **The first palette from the covers** lands on every flake before the first live frame. After
  live frames (a chart's #1, by a CORS load), it's one `all` dip wave.
  - Sparks lands it either way, but fallback-coloured flakes would linger until they fell off the
    pane.
  - It never gusts, and it starts both windows.
- **Light pages** (user decision 2026-11-28): kamp pulls each swatch 45% toward white ("snow, not
  confetti"), which vanishes on white. On a light page it's pulled 25% toward black instead
  (`snowTint`), still drawn source-over. The crystal and the haze are tinted the same way.
- **Safari:**
  - Flakes blur by `blurredStops`.
  - The crystal's soft level is a resample blur: the sharp mask is drawn down through 64 and 16 px
    and back up to 256, with `imageSmoothingQuality` "high" at every step, plus its faint disc as a
    `blurredStops` gradient.
  - No context gets `filter` set where it has none.
- **How it was checked by hand** (headless Chrome, a scratch page, the Proxy that hides `filter` as
  for Bokeh):
  - Mid and near flakes: within 12 alpha levels (of 255) of the filter, with mean differences of 1
    or less.
  - The far flake (radius 1.6 backing px, sigma 0.5) is the loosest: up to 44 on a pixel or two,
    mean 7, and 12% more total alpha.
  - The crystal's soft level: within 36 at most, mean 3.6, total alpha within 0.4%, with matching
    profiles along an arm.
  - A frozen 1600×1000 frame at 0.5 scale, below the haze: the peak summed-RGB change is 187 on the
    dark `--bg` and 176 on white (99.9th percentile 111 and 110), with about 2,000 pixels moved on
    each. So the 25% tone matches the dark page's visibility.
  - The haze's top band moves the page by 23 on dark and 36 on white.
  - Redo it after sprite changes.
- Preview: `tools/serve_shell.py --port 8001`, then `user/newbieN?bg=wintermute`. Signed in as bob,
  `group/snow-day` starts with wintermute.

## Sharing a year (AOTY-121, 2026-12-18)

- **Every share link carries the page's year and window**, the default year's too, so a link keeps meaning
  what it meant when shared: `aoty.kamp.fm/<Name>/<year>[/all]`, `aoty.kamp.fm/g/<slug>/<year>` on prod, the
  page's own long path elsewhere (`share.shareUrl`, fed `routeWindow()` by `linkFor`; a member's link is their
  page for the same year and window). The card Lambda passes the chart's year and `all` the same way.
- **Since release says so** (Brand Guardian): titles and captions end ", since release" ("alice's albums of the
  year 2020, since release", "alice's top 3 albums of 2020, since release"), in `captionRest`, so
  `captionFitted` still cuts only a group's name. Files: `aoty-2020-all-alice-top3.png`.
- **kamp-site PR #31** (user-approved, not merged by the factory) routes the short links and the preview bots'
  `user/<name>/<year>[/all]` rewrite to each chart's og.html. **Release order: the toy, then
  `rebuild_charts --env prod`, then kamp-site's merge**, before people share year links: until then prod's
  `aoty.kamp.fm/<Name>/<year>` lands on the intro. People already get the shell on year pages (the `<base>*`
  behaviour; kamp-site now has a test for it). The bare `user/<name>` keeps the default year's og.html: the legacy `data/users/<u>/og.html`, which
  the chart builder still writes for it after AOTY-126 dropped the legacy chart.json.

## The year picker (AOTY-120, 2026-12-18)

- **The heading's year is a button** on user and group pages (`#year-pick`, aria-label "pick a year, showing
  2020"; groups since AOTY-122). It keeps the `.year` gradient: the text is transparent, so the underline
  and caret take `--accent-2`, and the caret only changes opacity (no layout shift, no transform).
- **The picker** is `#years`, a plain `.sheet` dialog ("pick a year", the hint "albums released that year,
  ranked by your plays.", "close"): decade buttons (hidden when the range is one decade), then that decade's
  years as links. It opens on the current pick's decade; the current year has `aria-current`. The range is
  `year.pickerRange` from the page's floor (the lowest `earliest_year` any of its charts or statuses carried),
  extended down to a year opened by a link (`year.pickerYears`). A year before the account's
  `registered_year` links straight to `/all` (`year.pickPath`).
- **The window switch** `#window-switch` ("in 2020 | since 2020", aria-label "count plays", Brand Guardian's
  copy) shows only for a past year (`year.showsWindow`), driven by the URL, never localStorage. The before-signup
  `#year-note` takes its row when the window is forced. **In January** the default page is last year, a past
  year, so it shows the switch (the decided rule): the hero moves down one row then, not today.
- **A pick (or the switch) changes the page in place** (AOTY-130, below; it was a page load until then).
  Middle-click and modifier clicks open a new tab as links do.
- Analytics: `year_pick` {year (an int, its own "year" param type), all "1"/"0"}; `control_change` with
  `control: window`, value "1"/"0". No name.

## Changing year in place (AOTY-130, 2026-12-19)

- **User decision:** a year pick or the window switch must feel like changing a setting, not loading a
  page: **only the chart changes**. With "album of the year", the colours fade to the default while the
  new window loads, then to its #1.
- `switchWindow(route)` (app.js) pushes the new path, keeping `location.search` (`?user=` on groups),
  sends `setPage`, then `showWindow()`. `popstate` between a page's windows does the same; any other
  entry (another page, a slug a rename has since moved) is `location.reload()`. The rules are
  `web/src/yearswitch.js` (`inPlace`, `samePage`, `themeWhileLoading`), node-tested.
- **What a page load used to reset is reset by hand** in `showWindow`:
  - the user watcher (`watchSync` returns `{stop}`; every step after an await checks `stopped`, because
    `routeWindow()` reads the address, which already names the new window);
  - a group's poller (`groupGen`, its timer, `syncW`, `watch`), then the window's visit sync again;
  - `current`, `loadedAt`, `firstView`, the wall feed, `#year-note`, the banner, an open preview;
  - `no-anim`, so the new chart plays its entrance animation.
- **Nothing outside `#ranking` is rebuilt.** `heading()` updates `#year-pick` in place when the name is
  the same (focus stays on it through every paint), and a group's first-paint wiring (the member filter's
  listener, `group_loaded`) runs once per page (`groupWired`). The old chart dims under
  `#ranking.switching` until the new chart or panel replaces it.
- **`inPlaceMode`**, set by the first change for the page's life: `state()` and `showFirstVisit` then
  replace only the chart (no `clearTheme()`, `#controls` stays, only the ranking switch and member
  filter hide), and the background never goes back to full strength for a window with no chart.
- The before-signup move to since release is `switchWindow(…, {push: false, force: true})`.
- `test_build_shell` has the wiring guards (`test_a_year_or_window_changes_in_place`).
- Known edges: Back across a group rename reloads to the old slug ("there's no group here"); a page whose
  first window never had a chart rebuilds its heading on the first paint (focus moves to the page).

## Pages keep checking (AOTY-133, 2026-12-19)

- **A user page whose chart is still being filled in keeps watching quietly** (decided from the chart's
  `pending_top` alone: no status change). Every window's status already reports its chart's build time,
  the pending pass's included (`chart_built_at_<X>`, `all_built_at_<X>`), so the existing in-place
  repaint (`maybeRefresh`) picks up each rebuild.
- Where `watchSync` used to stop (idle, the 2-minute dating cap, the 10-minute timeout) it asks
  `firstvisit.checkingNext` first: while `pending_top > 0`, every 30 s for 30 minutes from the first
  time, with no banner. Failures meanwhile (network, a bad answer, retries used up, an error stage
  from another tab's sync) stay quiet too, but only once checking has started. A stage other than idle
  or dating starts the clock over (`checkingReset`).
- **A 30-minute poll is the usual case on a deep since-release page**: counting keys wait on cold
  track lookups or the hot backlog. About 60 status GETs per open tab, paused while hidden.
- **Past the 30 minutes it offers a finished year instead of going quiet** (AOTY-142, user decision
  2026-12-19; copy by the Brand Guardian). `checkingNext` slows to every 5 minutes for as long as the tab
  is open (paused while hidden; a count that keeps failing costs 12 status reads an hour per visible tab,
  accepted), and the sub line becomes "still checking older albums… · your 2024 is ready" (a link that
  switches the year in place; a group's reads "the group's 2024 is ready"), or, with no finished year on
  a user page, "· compare with friends while you wait" (to `#groups-cta`). Past pages only.
  - **Finished** is stored at build time: `chart_ready` (a yearfields field, listened) and
    `all_ready_<X>` (since release) on the users row, `ready` on a group's index entry. It means
    `pending_top` 0, no waiting years or members, something ranked. The status API's `complete` and
    `GET api/groups/<id>`'s `complete` list them; `fv.nudgeOffer` picks the nearest, same window first,
    never the page's own year.
  - A group page reads its `complete` at most every 5 minutes once its own 30-minute clock has run.
  - The offer is per window (reset by a switch in place or a rename), keeps focus across repaints, and
    is counted once (`checking_nudge`, `checking_nudge_click`, `offer` only). `serve_shell.py --sample
    alice --checking-ms 20000`: `user/alice/2019` offers 2020 after 20 s (a meta tag no build writes).
- A since-release window has no "dating" stage of its own, but reports its slowest year's, which can
  be a listened year's. The dating cap defers either way.
- Deliberate stops with no checking: POST sync 404 or refusal, status 404. A first session's dating
  keeps its progress banner, as before.
- Group pages already re-read every 60 s while `waiting || pending`, with no cap.
- **Covers on their way (AOTY-152):** a new chart is written before its cover lookups with
  `covers_pending`, then again with the covers. While the chart on screen has the flag, `watchSync` polls
  every 3 s (`fv.coversPollMs`), clearing the banner, and consults it before every stop (idle, the dating
  cap, the timeout), so a past year with nothing pending still sees the second write. It's keyed on the
  chart's own `generated_at` + 3 minutes, so a chart left flagged by a build that died costs nothing on
  later visits. The swap is the usual in-place repaint; "album of the year" re-reads the new #1 cover.
  `test_build_shell` has the wiring guard. Preview: `serve_shell.py`, `user/latecovers1`.
- `test_build_shell` has the wiring guard (`test_a_chart_still_being_checked_keeps_the_page_watching`).

## The page for any year (AOTY-118, 2026-12-18)

- **Routes** (`year.parseRoute` / `routePath`, node-tested): `user/<name>/<year>` (listened) and
  `user/<name>/<year>/all` (since release). A bare page, a junk or out-of-range year (not 1877..now) and
  extra segments rewrite to the default year; `<current>/all` to `<current>`. The rewrite happens at boot,
  before the one page view, so the view's template carries the real year. A year older than the picker's
  floor still loads.
  - **Groups** keep their year and window too since AOTY-122 (`?user=` kept).
  - `routeName()`/`routeGroup()` still return just the name or slug; `routeWindow()` gives `{year, all}`.
    Every path rewrite (the display-name one too) keeps the window.
- **Fetches follow the route:** chart.json at `data/users/<u>/<year>[/all]/` only: the legacy yearless
  fallback is gone (AOTY-126; `test_build_shell` guards it). `status?year=&all=1`, POST sync `{year, all}`.
- **Every chart fetch goes through `web/src/pageload.js`'s loader**, which drops an answer from an older load,
  so a stale year never paints (AOTY-52's lesson); `test_build_shell` checks app.js uses it. Years change
  in place since AOTY-130 (below).
- **Before anyone scrobbled** (AOTY-159, user decision 2026-12-22): Last.fm started in 2002, so a **listened**
  window for a year before `year.FIRST_SCROBBLE_YEAR` (2002) can only be empty, for any user or group. Its
  listened address rewrites to `<year>/all` at boot (`parseRoute`: `rewrite` true, and `<year>/all` is a fixed
  point), the picker links such years straight to `/all` (`pickPath`), the window switch is hidden, and
  `#year-note` (written by `renderWindow`, so groups get it too) says "nobody was scrobbling before 2002, so this
  counts every play since". Page-only: nothing in the api reads the constant, so there's no Python copy. A user's
  own pre-registration rule below still covers 2002 onward, and its note yields to this one.
- **Before signup:** status carries the account's `registered_year`. A listened year before it can only be
  empty, so the page reloads on `/all` (`location.replace`), and an `/all` page for a year before it shows
  "you weren't scrobbling yet in 1994, so this counts every play since" (`#year-note`, not a live region).
- **A past year or window being made** uses the first-visit panel with its own words and **no cover wall**
  (range charts carry no covers; the wall is a new user's recent plays). The queue line stays. The "none"
  end names the page's year and, for a past page, drops "play a few of this year's records".
- A window's status reports its own chart's time (`all_built_at_<X>`) as `chart_built_at`, so the page
  refetches `/all`.
- kampstats templates `user/:name/<year>[/all]` and `group/<slug>/<year>`: only four digits and a literal
  `/all` are copied; any other segment templates as the intro, so a second name can't leak.
- Preview: `serve_shell.py --sample alice` writes 2026, 2020 and 2020/all; `presignup*` registered in 2015
  (try `user/presignup1/2012`); `newbie*`/`nothing*` answer at any year's path.

## Last.fm links (AOTY-43, 2026-11-27)

- User decisions:
  - **The whole hero, card, tile or row is one link** to the album's Last.fm page, opening in a
    new tab.
  - The heading's name links to the user's own page, even when you're already on it, and a small
    "[last.fm]" beside it links their profile. A group member view (`?user=`) does the same for
    the member's name in the sub line.
  - The footer profile line stays.
  - **No skip link.** Nothing important follows the chart, and landmarks and headings already
    serve screen readers.
- **The link uses `lastfm`, not `album`.** chart.json's `album` is the root title (`base_title`).
  The root title can be another album's page: "1989 (Taylor's Version)" would link the 2014
  "1989". Each album also carries `lastfm`, the name the store kept for its key: the first one
  sync saw, which may be a "(Deluxe)" page, but always a real one.
  - A group takes the first member's name, in page order.
  - Charts built before AOTY-43 link `album`. Run `tools/rebuild_charts.py` after the deploy.
- **Encoding** (`lastfm.js`, checked against `album.getInfo`'s `url`):
  - `encodeURIComponent`, then spaces as `+`.
  - A literal `+` is encoded twice (`%252B`: "+44").
  - `'` becomes `%27`.
  - `$ & , : ; = @` stay raw.
  - Last.fm's site serves curl a bot challenge, so check new cases through the API, not the page.
- **The page:**
  - Links are `.lf` with `rel="noopener noreferrer"`, because the path names the user.
  - The `aria-label` carries the rank, names, stats (the hero's wording) and "opens in a new tab".
    It isn't `aria-describedby`, which some screen readers skip on links. Covers inside links
    have `alt=""`, and the dots are `aria-hidden`.
  - The hover is on the `<li>`, which never moves, so the card lifts without dropping out of hover
    at its bottom edge. The hero doesn't lift: its blurred backdrop would become a layer. Rows
    tint instead.
  - `.theme-fade .card` combines the theme fade's colour transitions with the lift's transform.
    `.theme-fade *` alone would cancel one of them.
  - `album_click` has no params. It's counted on `click` and middle-click `auxclick`. A
    context-menu "open in new tab" can't be seen.
- Preview: `serve_shell.py --sample alice` leads with real awkward names: "1989 (Taylor's
  Version)", AC/DC, +44, Why?, Pg.99 "Document #8".

## Short link (AOTY-69, 2026-11-27)

- User decisions:
  - **`aoty.kamp.fm`**, not `aoty.me`: it's free, it sits under the kamp endorsement, and it
    doesn't commit to a product name.
  - Redirects are **302**, so the targets can still change.
  - A bad path goes to the intro.
  - Only `?user=` on group links is passed through.
  - No `utm_source`: `kampstats` drops the query from `page_location`, and a 302 keeps the
    original referrer.
- **Owned by kamp-site** (`infra/aoty_short.tf`, `infra/functions/aoty-short.js`): its own
  distribution and certificate. **Prod only**: staging has no short host.
- **The redirect table:**
  - `/` → the intro.
  - `/<name>` → `user/<name>`, with casing kept.
  - `/g/<slug>` → `group/<slug>`, lowercased, plus a valid `?user=`.
  - Anything else → the intro.
  - The rule counts segments, so **`/g` alone is the user `g`**.
- **One-letter first segments are reserved.** Last.fm names are at least two characters, so
  short routes like `/g` never collide with a user. A future short route must be one letter too.
- The function's name rule has no `.`, because the shell function treats a dotted last segment as
  a file. If `USERNAME_RE` ever loosens, check the function too.
- **A leading `_` is fine** (AOTY-89): `aoty.kamp.fm/_korps_` works, since kamp-site's function
  and `share.js` both take it. A leading `-` or `.` never does.
- Share links use it since AOTY-84 (below). Share images (AOTY-70) move to it in their own ticket.

## Sharing (AOTY-84, 2026-11-27)

- User decisions:
  - **User pages get the share row** group pages have. It shows once a chart is painted.
  - **The system share sheet on touch devices only** (`(pointer: coarse)`, `share.useNative`).
    Desktop browsers with `navigator.share` (Chrome, Safari) still copy, which is what people expect
    there.
  - **A member's view of a group (`?user=`) offers both:** "share group" and "share <member>". The
    member's link goes to their **user page**, not the group view.
  - Link previews (per-user OG images) are their own ticket.
- **The link** (`share.shareUrl`) never has a query.
  - On prod it's `aoty.kamp.fm/<Name>` (display casing) or `aoty.kamp.fm/g/<slug>`.
  - Everywhere else it's the page's own address.
  - So is any name the short host won't take: one letter (reserved, `_` included), a `.` (which
    `USERNAME_RE` allows), or anything not a slug. A leading `_` is short since AOTY-89.
  - The first visit's queue line names the same link.
- **The short host is set at build time, never guessed in the page.**
  - `build_shell --short-host` writes `<meta name="aoty-short">`. It accepts only `aoty.kamp.fm`,
    and only with `/toys/aoty/`, because the redirects land on prod alone. Prod's deploy passes it.
  - `serve_shell --short-host` previews it. It's off by default, because its links lead to prod.
- **The click** (`app.js` `shareOrCopy`):
  - `navigator.share` is its first await, because it needs the tap's user activation.
  - A second tap while the sheet is open does nothing (`sharing`). `AbortError` (cancelled) and
    `InvalidStateError` say nothing.
  - Any other failure shows the link to copy by hand, then tries the clipboard. Safari uses up the
    activation on `share()`, so the clipboard usually refuses after it.
  - The title comes from `share.shareTitle` (name and year), never `document.title`, which reads
    "(#12) …" in the queue.
- **Visibility is one function**, `pageTools(target)`. `state()` hides the row only on user routes,
  because a group's passing error state runs before `showGroupTools` and must not lose its button.
  `#page-tools` was `#group-tools`.
- Analytics: `share_copy` (copied) and `share_native` (shared through the sheet), with no params.
  Which page was shared is never sent.

## Share images (AOTY-70, 2026-11-27)

- User decisions:
  - **Drawn in the browser on a canvas**, in the page's theme. No server, no new infra.
  - **Every visitor gets it**, on user and group pages (AOTY-71), once the ranking on screen has a
    #1. AOTY-72 to AOTY-74 add formats.
  - **Ship despite AOTY-44** (Last.fm's artwork clause): "it's fine" (user, 2026-11-27).
  - A person's caption is always 's ("chris's"), as `share.shareTitle`.
- **The split:** `sharecard.js` is pure and returns draw operations (`compose`). `app.js` plays them
  onto a canvas (`drawOp`). New formats are new `FORMATS` and layouts there, tested with a stand-in
  `measure`.
- **Colours come from `shownTokens`**: what `applyTheme` last painted, `th.complete`d. Never
  `getComputedStyle`, so `sharecard.test.mjs`'s contrast check covers what ships. Every text sits on
  plain `bg`; the tile's name on the tile tokens.
- **Text fitting** (`fitText`): the largest size that fits without breaking a word, else one that
  breaks a word (CJK, one giant word), else the smallest with an ellipsis. Graphemes via
  `Intl.Segmenter`, so emoji and accents aren't split.
- **Real-browser rules:**
  - A tainted canvas stays tainted: a cover that loads but taints makes `toBlob` throw, and the tile
    is drawn on a **fresh** canvas. `toBlob` can also give null (iOS memory pressure).
  - Fonts load with `document.fonts.load(font, text)` using the card's real text, so Google Fonts'
    unicode-range subsets for é, Cyrillic or CJK come too.
  - No canvas `letterSpacing` (uneven support), so gabbie's tracking isn't drawn.
  - The kamp mark is `arc()`s, not an SVG image.
  - **iOS refuses `share()` after slow work since the tap.** The image is made ahead: once the button
    is in view (IntersectionObserver), or on hover, focus or touch. Never on page load: it costs a
    CORS fetch of the cover. Since AOTY-98 the preview's button is live only once the image is made,
    so `share()` is always the tap's first await (there's no "tap again" any more).
  - `share({files})` with the file **alone**: iOS splits text into a separate item and Instagram drops
    the image.
  - Files use the sheet only where `canShare({files})` says yes (`share.useNative` returns false for
    files without `canShare`), so Firefox Android downloads.
  - The download's blob URL is revoked after a minute: Firefox cancels one revoked at once.
- The cache key is the chart's `generated_at`, the texts, the cover URL and the resolved tokens, so
  "album of the year" settling after its cover loads makes a new image.
- Analytics: `share_image` with `format` (`top1_square`) and `via` (`native`, `download`).
- Preview: `tools/serve_shell.py --sample alice`, then "share image" and the preview's "save image" on a
  desktop.

## Group share images (AOTY-71, 2026-11-27)

- User decisions:
  - **The everyone view shares the #1 of the ranking on screen** (By Listener, By Play or Weighted;
    older charts with no `listener` show `album`, as `group.rows`).
  - **The caption is "<group> · album of the year <year>"**, as `share.shareTitle`'s group form, not
    's. A long name is ellipsized, never the year (`sharecard.captionFitted`).
  - **"7 of 9 members"** sits right of "a kamp toy", only while no member is still loading
    (`waiting` 0), because a first build would undercount. The total counts unavailable members,
    as the page's dots do.
  - **A member's view (`?user=`) shares the member's image**: their re-ranked #1, "<member>'s"
    caption, and their user page's link, never the group's. There's no count.
- **One rule decides what's shown:** `share.imageSubject` (user, group or member), fed by
  `share.userTop` or `group.top`. An empty ranking (Weighted's listener floor, a member with no plays
  from the year) is null, which hides the button. The link buttons stay.
- Member names on group charts are the lowercase usernames (no display names there), so a member
  image's caption and link are lowercase.
- The group's file is named by its slug: a name of all emoji or CJK would leave `fileName` empty.
- Analytics: `share_image` is unchanged. `group_id` already rides every hit as a page field.
- Preview: `serve_shell.py --sample alice`, `group/full-house`, then switch rankings and members.

## Story images (AOTY-72, 2026-11-27)

- User decision: the vertical format is **9:16 (1080x1920)**, not 4:3, because Stories, Reels and
  TikTok are vertical.
- `top1_story` is the square's stack, with a bigger cover, moved inside its **safe band**.
  - Instagram and TikTok cover the top 250 px and the bottom 340 px (`FORMATS[..].safe`), so only
    the background is drawn there.
  - `sharecard.test.mjs` checks every op against the band, for each theme, long text, group and
    no-cover case. Text extents in that test are estimates (one em above the baseline, 0.3 below),
    so the layout keeps 40+ px of slack for real fonts.
- **The "square | story" switch** sits in the image's preview (AOTY-98). It's a
  `setupSwitch` (`data-shape` on `<main>`, default square), remembered per viewer as
  `aoty-card-shape` since AOTY-73. AOTY-72's `aoty-card-format` = `top1_story` is carried over
  once.
  - **Each format keeps its own made-ahead image** (`cards[format]`), so flipping back doesn't lose
    a ready one. That matters for iOS's activation rule.
  - Unknown ids read as square (`sharecard.formatOf`, `share.formatId`).
- Story files end in `-story.png`.
- Analytics: `share_image` `format` is the format at the tap. Flipping a switch is
  `control_change` with `control: content | shape`.
- Top 10 (AOTY-74) adds its own layouts beside these.

## Top 3 images (AOTY-73, 2026-11-27)

- User decisions:
  - **#1 big, #2 and #3 smaller.** They sit beside #1 on the square and below it on the story.
  - **Two switches**: "#1 | top 3" (`data-content`, `aoty-card-content`) beside "square | story".
  - **The caption is "alice's top 3 albums of 2026"**, or "Full House · top 3 albums of 2026" on a
    group.
- **The card is slots** (`layout().slots`). Each slot has its cover or tile, then its title and
  artist. A #1 card is one slot.
  - `web/test/fixtures/top1_ops.json` is the #1 cards' ops from before slots. They must still draw
    exactly that, minus the `slot` index.
  - Re-capture it only for an intended change to a #1 card.
- Titles on a top N start with `#n` and a **no-break space**, so a title that breaks (CJK, one long
  word) keeps going after the rank, never "#3…". `wrap` and `fitText` treat every space but a
  no-break one as a break.
- **"top 3" needs three on screen** (`share.cardContent`).
  - With fewer (Weighted's floor, a light member), the switch hides and the image is the #1. The
    saved choice stays for the next view.
  - The pressed button is the one that will be drawn.
- The member count is drawn on #1 cards only.
- **Covers:** each slot loads its own, all at once, each chain capped at 8 s (`COVER_WAIT_MS`).
  - Each loaded cover is checked for taint on its own (`readable`, a 1x1 `getImageData`), so a
    non-CORS cover tiles only its slot.
  - A taint the check misses still falls back to all tiles, on a fresh canvas.
- The cache key covers every album's texts and first cover URL.
- Files end in `-top3.png` or `-top3-story.png`.

## Top 10 images (AOTY-74, 2026-11-27)

- **Layout:** a 5x2 grid of 176 px covers, reading across, over a numbered list in two columns
  that reads down (1–5 left, 6–10 right).
  - Each grid cover has its rank on a **page-colour badge** in its corner, so a cover can be matched
    to its line. Badge text is `on: "badge"`: accent on `bg`, which the contrast test covers.
  - A tile's artist name keeps above the badge strip, at 4 lines at most.
  - The square's list is 1-line titles, in rows of 70 px. The story's is 2-line titles, in rows of
    120.
- **Every cover and tile is drawn before any text**, so no cover's shadow falls on a title drawn
  before it. With one slot that's the old order, so the #1 snapshot still passes.
  - Small covers carry `blur`/`drop` (their shadow scaled from the #1's 48/18). Covers of 520 px
    and up carry neither, so #1 ops are unchanged.
- **The content rule falls back to the biggest that fits**, never past the saved choice: a saved top
  10 with 5 on screen draws a top 3 (`share.cardContent`).
  - Each content button shows only with that many on screen. The switch shows from three.
  - Focus on a button that hides goes to the preview's "close" (AOTY-98).
- **Covers:** a top 10 waits at most **5 s per cover** (`coverWaitMs`), so a cold cache still gives an
  image within a few seconds. #1 and top 3 keep 8 s.
- Test fixtures: the overlap and safe-band tests use 10-album texts and 10-long cover mixes
  (`TOP10`, `LONG10`, `COVER_MIXES`). The box test checks every slot, not only #1's.
- Files end in `-top10.png` or `-top10-story.png`. Analytics adds the `top10_*` formats and content
  `top10`.

## Share layout and preview (AOTY-98, 2026-11-28)

- User decisions:
  - **One tool bar.** The page's look is on the left: theme, AOTY-96's background next, and the group
    owner's "edit group". Sharing is on the right.
  - **On phones (≤560 px) they stack**, display first, each left-aligned. The theme row opens right
    under its toggle (`order`).
  - The link buttons read **"share link"**, or "share group link" and "share <member>'s link" on a
    member view, whether a tap shares or copies (`share.shareLabels(member)`).
  - **"share image" opens a preview** (`#preview`, a `<dialog>`), and the #1 / top 3 / top 10 and
    square / story switches live there.
  - The preview's button reads "share image" where files go to the share sheet, else "save image"
    (`share.imageLabel(nativeFiles(...))`), never by screen size. Firefox Android saves.
  - While an image is made, the last one stays dimmed under "making…" and the button is off.
  - `share_preview` (no params) counts openings.
- **The button sends `shown.file`, the image on screen**, never one looked up at the tap: a restyle
  (`applyTheme` → `cardSoon`, not `renderShare`) can move the key, and `readyCard()` would be null.
  `cardSoon` refreshes an open preview; `previewGen` keeps only the newest refresh painting.
- The button uses `aria-disabled`, not `disabled`, so focus stays put. Opening the dialog focuses
  "close".
- **Backdrop clicks:** the dialog has no padding and its `.sheet-body` fills it, so
  `e.target === dialog` means the backdrop. A keyboard click targets the focused button.
  - The body scrolls, not the dialog, so its scrollbar isn't the backdrop either.
- **Everything outside a modal is inert**, so the download link is appended inside `#preview`.
- `data-shape` stays on `<main>` (setupSwitch). The dialog is outside it, so `refreshPreview` copies
  the shape onto `#preview` for the frame's CSS.
- A failed image is no longer cached (`makeCard` drops its own entry), so the next try remakes it.
- If the ranking on screen loses its #1 while the preview is open, `renderShare` closes it and
  focuses "share link".

## The status rail (2026-11-28)

- **A message never moves a button** (user, 2026-11-28). Theme's message used to push "background"
  aside, background's nudged the share buttons on phones, and share's pushed them left.
- **Every tool-bar message goes in `.tool-rail`**, between the buttons and the choice rows. It has a
  fixed height: one line, or two on phones (≤560 px), where it sits under the look's buttons and
  over the choices.
  - Theme and background share `#style-msg` on the left. Its confirmations say which was saved.
  - `#share-msg` and the copy-by-hand `#share-url` sit on the right. The link is never cut.
  - Text past the rail is ellipsized (line-clamped on phones), never wrapped into a taller box.
- **`railSay(el, text, {fade, onClear})`** (app.js) writes them.
  - Confirmations ("… saved.", "link copied.") fade after 5 s (0.6 s out; reduced motion just
    clears).
  - Errors stay until the next message, because they say why a pick was undone, or hold the link
    to copy by hand.
  - Any new message cancels a fade.
- `tests/test_build_shell.py` keeps the messages inside the rail, and out of `#page-tools`.

## A refused group visit (AOTY-158, 2026-12-22)

- A group visit the claim rules refuse (`lambdas/CLAUDE.md`, "The claim bound") answers `why` and
  `retry_after`. **The page only acts on it while something is stranded**: no chart yet, or the chart's
  `waiting` > 0. Then the sub line adds the wait after "N of M still loading": "the next sync starts in about
  12 min" (`group.waitLine`: rounds up, "about a minute" under a minute, "about an hour" at an hour, empty once
  it has passed; copy follows the voice rules: lowercase, plain, no promise past what the api said).
- **It asks again once the wait is over, at most twice** (`group.VISIT_RETRIES`), never in a loop: the wait is
  a lower bound, and a guard that keeps refusing leaves the line standing. `retryAfterMs` clamps it to 5 s..1 h,
  adds up to a tenth at random (a shared link's visitors mustn't all knock at once) and a second of slack.
- The timer is checked against `groupGen`, cleared with the window (`showWindow`), and a retry that falls due
  in a hidden tab waits for `visibilitychange`. `test_build_shell` has the wiring guard.
- Not handled here: `paused` (pause_syncs) carries no wait, so it changes nothing, as before.

## History refusals (AOTY-163, 2026-12-22)

- The api's history guardrails (`lambdas/CLAUDE.md`, "History guardrails") have their own words (user-approved
  copy): 503 `history_paused` "older years are taking a break right now. this year's chart still works.";
  429 `history_limit` "that's a lot of years for one hour. try again in about N min.", N =
  `ceil(retry_after / 60)` (60 with no usable value). `firstvisit.refusal` splits each into title and text
  for a chart page; `intro.MESSAGES` has `historyPaused` and `historyLimit` (its `{n}` filled by `outcome`).
- `kampstats` `intro_submit` outcomes gain `historyPaused` and `historyLimit`; `outcomeCode` matches a
  filled `{n}` message, so the minutes are never sent.
- **A group visit refused for history** (`{queued: 0, reason: "history_paused"}`, no wait, never retried):
  `group.visitNote` gives the line; the sub line appends it after the loading count, and a window with no
  chart shows it as the panel instead of "making this group's chart…". Cleared with the window.
- Preview: `serve_shell.py`, `user/history-paused1/1994`, `user/history-max1/1994` (this year's page works
  for both), and `group/old-years/2020` (a past window under the pause; `old-years`'s 2026 is as usual).

## One loading count, one caller number (AOTY-160, 2026-12-22)

- **The group banner and the sub line show the same "N of M still loading" on every refresh.** They used to
  read different sources and rules (the api's `total - ready` against the chart's `waiting`: "14 of 22" beside
  "10 of 18"). The backend now has one rule (`lambdas/CLAUDE.md`, "One readiness rule").
  - `group.loadingCount(chart, info)` → `{waiting, of}`: `info` is `GET api/groups/<id>`'s answer **when this
    refresh fetched it** (`groupLive` in app.js; null otherwise), else the chart's. **M = ready + waiting**, as
    `loadingLine` always had it: unavailable members (gone, hidden) are in neither. An answer with no numeric
    `waiting` (an api from before) uses the chart's.
  - `loadingLine(chart, wait, count)` and `groupedit.rebuild(watch, info, chart, now, count)` take that count.
    When the api says nobody's waiting but the chart still has `waiting` > 0, the sub line says nothing and
    the edit watch keeps going (line "") until the chart catches up.
  - `groupLive` is set in `refreshGroup` before anything paints, and cleared by `showWindow` and a rename.
    AOTY-158's `stranded = current.waiting > 0` is unchanged. `test_build_shell` has the wiring guard.
- **The caller number is one number** on the request line, the banner and the tab title, on every poll
  (`firstvisit.callerBanner`, `tabTitle` now formats `#1,234` like the request line). The banner's visible
  words are `#banner-shown` (`aria-hidden`); `#banner-msg` stays the one live region and keeps makeQueue's
  once-a-minute text, visually hidden (`.quiet`) while in line. `say(msg, detail, shown)`.
- Not changed: a year switched in place starts a new `makeQueue`, so its number can go up.
- Preview: `serve_shell.py`, `group/full-house/2020/all` while it loads; `caller*` for the queue.

## Page — design decisions

- Dark "poster" aesthetic; fonts Bricolage Grotesque (display) + Inter. Tokens on `:root` (`--bg`, `--panel`, `--accent` #ff6b4a, `--accent-2` #ffc24b).
- **Poster view**: #1 as a hero (big cover, blurred-cover backdrop, "#1" gradient crown), #2–#10 as a 3-col card grid, #11–#100 as a compact 5-col tile grid (no listener dots there — too small).
- **List view**: all 100 as horizontal cards, #1 with a gold outline. Toggle is a pill switch in the header; choice persisted in `localStorage` (`aoty-view`), wrapped in try/catch because storage can be blocked on `file://`.
- **Chart grids use `minmax(0, 1fr)`, never a bare `1fr`** (AOTY-162): `1fr` is `minmax(auto, 1fr)`, so a long word or a cover's intrinsic size widened one column. `web/test/grid_columns.test.mjs` guards `ol`, `.more-grid`, `.hero`, `.list` and `.row`; `.card`/`.tile` keep `min-width: 0` and their text `overflow-wrap: anywhere`.
- **Listener dots**: one dot per server member, filled for those who played it — the at-a-glance "how shared is this album" signal.
- **Seam fix 2 (keep it, AOTY-23, Chrome):** a darker strip at the bottom of the short intro page, whose edge moved with the window height. Pixels: content area `#100f12`, strip `#0d0c12` (exact `--bg`). Chrome draws one-flat-colour tiles by a shortcut that keeps near-black exact, while tiles with content render it slightly lighter. Fix: `body { background-image: linear-gradient(var(--bg), #0d0c13) }`, 1/255 apart, so no tile is ever flat. Three wrong fixes came first (a promoted-layer theory, overscroll-behavior); what found it was console bisecting: colour the regions (`html` red, `body` blue), hide pieces one at a time, and sample screenshots before each guess.
- **Seam fix (keep it):** a full-width grey seam appeared in list view. Pixel sampling showed flat grey vs the real `--bg` — compositor default backdrop showing through GPU layers. Fixes: `html` also paints `--bg` (with `color-scheme: dark`), and entrance animations use `animation-fill-mode: backwards`, **not `both`** (holding the end state kept every card on its own layer). Stagger delay is capped (`min(var(--i), 12)`) so row 100 doesn't wait 2 s.
- Missing cover → gradient tile with the **artist's name** centred (user decision 2026-11-20,
  replacing album initials). Text size is in `cqi` (the tile is a size container) times a
  per-name `--fs` from `nameSize` (in `<head>`, shared by the renderer and `coverFallback`):
  shorter names get bigger text, and it's capped so the longest word fits. Clamped to 5 lines.
- **Cover 404s:** Last.fm's image CDN resizes on first request and can serve a cached 404
  for one size while the rest are fine (JUNK POP 300x300, 2026-11-20). Each `<img>`
  carries `data-fallbacks` (`ar0/` original, then `174s/`); `coverFallback` in `<head>`
  walks those, then swaps in the initials tile. A 200 from curl here doesn't mean the
  user's browser or CDN edge gets one.

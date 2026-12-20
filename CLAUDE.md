# aoty-chart

A one-off-turned-small-project: rank the albums **released in a target year** that a
Discord server's members listened to most, using their Last.fm scrobbles, and render
the result as a shareable web page.

## Milestones

Milestones are Jira epics in project **AOTY** (eightyeighteyes.atlassian.net); the epics hold the
detail, so read them rather than restating it here.

| Epic | Milestone |
|------|-----------|
| AOTY-1 | M0: Discord server AOTY page (this repo's scraper + page) |
| AOTY-2 | M1: Single-user web app |
| AOTY-3 | M2: Group charts with per-person filter (owned groups, Last.fm sign-in) <-- WE ARE HERE |
| AOTY-4 | M3: Sharing, personalization and visual delight |
| AOTY-5 | M4: Albums of any year |
| AOTY-6 | M5: Monetization (Supporter tier) |
| AOTY-7 | M6: Persistence (chart over time; saved groups moved to M2) |

Remote: GitHub `eightyeighteyes/aoty-chart-toy`. Commits use Conventional Commits (releases will be cut from history).

## Layout

| Path | What |
|------|------|
| `aoty.py` | Data step. Fetches each member's Last.fm top albums (last 12 months), looks up each album's original release year on MusicBrainz, writes the ranked CSV. Holds all shared config: `TARGET_YEAR`; from `.env`: `LASTFM_API_KEY`, `LASTFM_USERS` (comma-separated), `MB_CONTACT`. |
| `build_page.py` | Page step. Reads the CSV, fetches cover art from Last.fm `album.getInfo`, writes `site/index.html`. Imports `aoty` for config so the two can't drift. Knobs: `TOP_N` (100), `FEATURED_N` (10), `TITLE`. |
| `data/server_top_albums_<year>.csv` | Generated ranking (all matching albums, not just the top 50). `Listener Plays` column is JSON `{username: plays}`, which the member filter needs. |
| `data/lastfm_art_cache.json` | Cover URL per album (`""` = no cover). Member views can show any of the ~570 albums, so covers are cached; failed lookups aren't stored. |
| `data/mb_release_year_cache.json` | Persistent MusicBrainz cache. Precious: rebuilding it from empty takes ~13 min. |
| `data/mb_track_count_cache.json` | Track count per album (MusicBrainz release search, Last.fm tracklist fallback), filled by `build_page.py`. ~2 min to rebuild for ~570 albums. |
| `site/index.html` | Generated, self-contained page (only external deps: Google Fonts, Last.fm cover CDN). |
| `tools/mb_cold_run.py` | MusicBrainz benchmark (AOTY-10). Cold lookups of a frozen, shuffled candidate list (`data/mb_bench/candidates.json`, no usernames) into `data/mb_bench/run-<ts>/`, rotating batch-size / interval arms. Never touches the real caches (path assert + checksum). `--limit 40 --chunk 10` is a 30 s dry run. Don't run anything else that hits MusicBrainz at the same time. |
| `tools/mb_lambda.py` | AOTY-12 harness: deploys a throwaway us-east-1 Lambda (`tools/mb_lambda/handler.py`), runs `mb_cold_run` arm L there in 250-album slices (`sweep`), and unpacks each slice into `data/mb_bench/run-<ts>-lambda/`. `teardown` removes the function, role and log group. `mb_cold_run.py --offset/--limit` takes the same slices locally. |
| `tools/mb_index_dump.py` | AOTY-13: downloads the MusicBrainz JSON dump's `release-group.tar.xz` (resumable, SHA256-checked) into `data/mb_index/dump-<name>/`. Writes `index_2026.json` and the all-years `keymap.json`. `release-probe` times the first 1 GB of `release.tar.xz`. Doesn't use the rate-limited API. |
| `tools/mb_index_crawl.py` | AOTY-13: crawls every 2026 release group through search, split into id ranges of one page each (`crawl`, about 85 min), into `data/mb_index/crawl-<ts>/`. `offset-probe` records the 500-result cap. Run it on its own. |
| `tools/mb_index_eval.py` | AOTY-13: `report` scores the indexes against every album M0 looked up, explains misses, compares crawl and dump, and writes `report.md`. `track-probe` prices live track-count lookups. AOTY-20: `shards` builds the real shards locally (~10 min) and fails on any trusted answer that disagrees with M0. |
| `jobs/index/` | AOTY-20 release index build: `build.py` (Fargate Spot task: download, spill, shard, publish, re-check) and `dump.py` (dump download/streaming, shared with `tools/mb_index_dump.py`). AOTY-125's `tracks.py`: track counts from `release.tar.xz` (its own task, see "Track counts from the dump"). Packaged into `dist/index.zip`. |
| `lambdas/common/releaseindex.py` | The index format: `shard_of`, `record`, the manifest and its `norm` fingerprint, `lookup` with the trust rule. Pure. `common/dynamo.py` holds DynamoDB value conversion. |
| `tools/mb_analyze.py` | Per-arm markdown tables for one or more `run-*` folders: 503 rate, server p50/p95, sleep vs server, retry cost, albums/s, rate-limit headers, years diff vs the real cache. |
| `data/mb_requests.csv` | Per-attempt MusicBrainz stats appended by `mb_report` after normal runs (git-ignored). |
| `tools/lastfm_spike.py` | Last.fm data-cost spike (AOTY-11): year-to-date distribution, `getRecentTracks` backfill, storage sizes, weekly/range album charts vs counted scrobbles, `extended=1` coverage. Writes `data/lastfm_spike/run-<ts>/report.md`, using member labels (`m01`, light/medium/heavy), never usernames. About 6 min; `--limit-pages 3` for a dry run, `--backfill-only` for a repeat timing run. |
| `tools/history_spike.py` | Albums-of-any-year cost spike (AOTY-115): every member's whole history as range charts, every album against the local index shards, the mb lane's work modelled in requests, a tag pre-warm sized per year. Two controls (chart total vs counted scrobbles on a split year; the index's AOTY-20 answer on M0's candidates). Writes `data/lastfm_spike/history-<ts>/report.md` with member labels. About 30 min; `--members 2 --limit-years 2` for a dry run. Results: "Albums of any year: cost". |
| `.env` | `LASTFM_API_KEY`, `LASTFM_USERS`, `MB_CONTACT` — git-ignored. `.env.example` documents it. |
| `infra/` | Terraform for M1 (AOTY-14): `global/` (GitHub OIDC provider, CI roles, admin-only), `envs/{staging,prod,sandbox}/` (thin roots), `modules/stack/` (one environment). `infra/README.md` has the layout, ownership rules and bootstrap. `envs/sandbox/` (AOTY-33) is where an unmerged branch is tested: not on kamp.fm, its own data and Last.fm key; see "Testing a branch in sandbox". |
| `tests/` | pytest (AOTY-16): matching rules against recorded MusicBrainz searches in `tests/fixtures/mb/`, track counts and singles, ranking orders. `conftest.py` blanks the `.env` keys before `aoty` is imported. |
| `tools/record_mb_fixtures.py` | Re-records the MusicBrainz fixtures with the scripts' own query builders (one request per case; name fixtures to record only those). Only to refresh them; never during a benchmark. |
| `.github/workflows/ci.yml` | CI (AOTY-16): `lint`, `test`, `terraform` (fmt + validate), `terraform-plan` (staging + prod via the OIDC plan role, one PR comment edited in place). All four are required on `main`. |
| `.github/workflows/cd.yml`, `deploy.yml` | CD (AOTY-17): after CI passes on `main`, deploy staging, then release-please; a `v*` tag deploys prod; `workflow_dispatch` for rollback, or to deploy any branch to sandbox (`-f environment=sandbox -f skip_terraform=false`, needs a reviewer). The smoke test also invokes the card Lambda with `web/test/fixtures/card_smoke.json` and expects `reason: "empty"` (AOTY-105: proves the zip loads, not that it draws). Flow, rollback and the release App setup are in `infra/README.md`, "Deploys and releases". |
| `scripts/sandbox_reset.py` | AOTY-33: wipes sandbox data (queues, bucket versions, table items; `--keep-albums`), keeping its infrastructure. Dry run unless `--yes`; refuses anything that isn't a `kamp-aoty-sandbox-*` name in the expected account. Admin credentials. |
| `lambdas/{api,sync,mb,chart,uptime}/handler.py` | Lambda code CD deploys (Terraform only creates functions). Shared code goes in `lambdas/common/` (imported as `common.*`; `albumkey` holds `norm`/`base_title`, which `aoty.py` re-exports), runtime deps in `lambdas/requirements.txt` (standard library only so far). `scripts/package_lambdas.py` builds reproducible arm64 zips into `dist/`, each stamped with a `build.json` `{"sha"}` (`-dirty` for uncommitted or untracked packaged files) that `/api/health` reports and CD's smoke test checks (AOTY-35). Don't add a `build.json` to the source: packaging rejects it. |
| `lambdas/sync/` | Sync worker (AOTY-18). `sync_core.py` is pure (week ranges, settle rule, merging, mb selection, covers); `handler.py` does the S3/DynamoDB/SQS I/O behind an injectable `Deps`. Contract and store format are in the module docstrings. |
| `lambdas/mb/` | MusicBrainz lane (AOTY-19). `mb_core.py` is pure (year then track lookups in M0's order, items); `handler.py` drains the queues and writes the `albums` table behind an injectable `Deps`. Contract in the module docstrings and "MusicBrainz lane" below. |
| `lambdas/common/mbmatch.py`, `musicbrainz.py` | The matching rules (`pick_release_group`/`pick_year`, `pick_release`, `title_tier`, `is_single`, query clauses), shared by M0 (`aoty.py`/`build_page.py` re-export them) and the mb Lambda; and the standard-library MusicBrainz client with a per-call deadline. |
| `tools/mb_parity.py` | AOTY-19 acceptance: runs `mb_core` on the laptop over `data/mb_bench/candidates.json` and diffs against M0's year and track caches into `data/mb_parity/run-<ts>/report.md`. A MusicBrainz client: run it alone. |
| `docs/architecture.md` | M1 infrastructure and per-actor sequence diagrams (Mermaid): built vs planned, who reads and writes what. Keep it current when a story adds a component. |
| `lambdas/api/` | API (AOTY-22). `api_core.py` is pure (routing, `decide_sync`, status stages, the users-row field list in its docstring); `handler.py` serves health, `POST api/users/<name>/sync`, `GET .../status` and sign-in (AOTY-47) behind an injectable `Deps`. JSON-only POSTs, `no-store` on everything. |
| `lambdas/chart/` | Chart builder (AOTY-21). `chart_core.py` is pure (year filter, By Play, covers, pending; the chart.json format in its docstring); `handler.py` handles the sync and mb events, the `requested_at` skip and the pending pass behind an injectable `Deps`. Reads the year from the `albums` table at build time, never the index. |
| `web/src/` | The page shell: `index.html` template, `app.css`, `app.js` (the chart page, AOTY-21/22, ported from `build_page.py`; on group pages also Weighted, listener dots and the member filter), `intro.js` (the intro page's pure rules, AOTY-23), `lastfm.js` (Last.fm album URLs, AOTY-43: see "Last.fm links"), `share.js` (share links and the share button's rules, AOTY-84: see "Sharing"), `sharecard.js` (the share image's layout, text fitting and colours as draw operations, AOTY-70: see "Share images"), `firstvisit.js` (the banner's and first visit's rules, AOTY-24), `group.js` (the group page's member re-rank, AOTY-51), `groupedit.js` (group editing's answers-to-messages map, name check, owner rule and rebuild-watch rule, AOTY-52), `theme.js` (page themes, AOTY-65: see "User themes"), `stylepick.js` (the theme and background pickers' shared state, AOTY-128), `yearswitch.js` (changing year in place, AOTY-130), `year.js` (the UTC year rules, AOTY-116: see "Years come from the clock"), `consent.js` (the shared analytics choice, AOTY-28: see "Consent"), `backgrounds.js` (the first visit's background registry and what the backgrounds share, AOTY-77:
see "Background registry"), `borealis.js` (the first aurora, ported from kamp, AOTY-67: see
"Borealis"; loaded only when picked), `chapel.js` (kamp's colour fields, AOTY-103: see "Chapel"),
`bokeh.js` (kamp's drifting orbs on Canvas 2D, AOTY-102: see "Bokeh"),
`halation.js` (kamp's film grain, dust and light leaks, AOTY-99: see "Halation"),
`sparks.js` (kamp's campfire sparks on Canvas 2D, AOTY-100: see "Sparks"),
`wintermute.js` (kamp's multihued snowfall on Canvas 2D, AOTY-101: see "Wintermute")
and `kampstats.js` (analytics, AOTY-38: see "Analytics"), all tested by `node --test web/test/*.test.mjs` in CI. Routes client-side: `<base>user/<name>` is a chart, `<base>group/<id>` a group chart (`?user=` picks a member), anything else the intro. kamp.fm's CSP allows no inline script or handlers: keep code in the JS files, use `addEventListener`. `scripts/build_shell.py --base <base> [--ga-id G-…] [--short-host aoty.kamp.fm]` fills `{{NAME}}`/`{{TITLE}}`/`{{YEAR}}`/`{{GA}}`/`{{SHORT}}` and hashes the assets (and fails on inline script); `tools/serve_shell.py` previews it with kamp.fm's routing and CSP (`--sample alice`, or `--proxy sandbox|staging|prod`; fake sign-in and groups from `tools/preview_groups.py`, or `--proxy sandbox --sign-in-as <name>`). |
| `lambdas/common/guardrails.py` | AOTY-26 runtime knobs from SSM (`pause_new_users`, `pause_syncs`, `sync_cooldown_seconds`, `new_users_per_ip_hour`, `max_queue_for_new`; AOTY-53's `pause_groups`, `max_groups_per_owner`, `max_group_member_adds_per_hour`), cached ~30 s, and the kamp.fm origin-secret check. Runbook: `infra/README.md`, "Guardrails". |
| `lambdas/common/session.py` | AOTY-47 sign-in, pure: signed session (`v1`) and state (`s1`) tokens, cookie parsing and `Set-Cookie` values. The api's `auth/start`, `auth/callback/<nonce>`, `me`, `auth/signout` are in `api/handler.py`; `handler.session_user` is what AOTY-48's writes call. Runbook: `infra/README.md`, "Sign-in". |
| `lambdas/common/yearfields.py` | AOTY-117 per-year fields on the users row, pure: 2026 under the names every row had, any other year as `<field>_<year>`; `view(row, year)` reads one year, `fields(values, year)` names a write. See "Sync any listening year". |
| `lambdas/common/fakelastfm.py`, `tools/load_test.py` | AOTY-26 load test: a stand-in Last.fm `urlopen` (only when `LASTFM_FAKE=1` and `AOTY_ENV=sandbox`) and the driver that switches it on in sandbox, POSTs `loadtest-*` users and writes `data/load_test/run-<ts>/report.md`. Admin credentials; restores everything after. |
| `lambdas/uptime/` | Hourly uptime check (AOTY-27). `uptime_core.py` is pure (URLs, what counts as up); `handler.py` fetches `kamp.fm<base>`, `api/health` and the SSM `uptime_user`'s chart.json, and emits `UptimeChecks`/`UptimeFailures` even on a crash. |
| `infra/modules/stack/dashboard.tf`, `lambdas/common/emf.py` | AOTY-41: the per-env CloudWatch dashboard (at most 50 metrics, checked by a precondition) and the shared EMF line builder. |
| `infra/modules/stack/alarms.tf`, `infra/global/alerts.tf` | AOTY-27: the alarms (one table, `alarms` = full/basic/none per env), and the global `kamp-aoty-alerts` topic and $40 budget. Runbook: `infra/README.md`, "Alarms". |
| `lambdas/chart/group_core.py`, `tools/beta_group.py` | AOTY-50: a group's members' stores → `data/groups/<slug>/chart.json` with M0's rules (`tests/test_ranking.py` checks parity with `score_rankings`). Groups are addressed by a readable slug, not a random id (user decision 2026-11-23: guessable is fine, it's public Last.fm data). The tool creates a group in the groups table by hand (members from `.env`), queues its syncs, rebuilds, shows and deletes it, and `migrate`s the pre-AOTY-48 S3 beta files. |
| `lambdas/common/groups.py`, `lambdas/api/groups_store.py` | AOTY-48 owned groups: the table layout and pure rules (slugs, names, `member_state`), and the api's transactional writes (cap of 25, owner checks), plus a visit's sync claim (AOTY-55). Routes in `api/handler.py` ("groups"); tests in `tests/test_api_groups.py`. |
| `tools/prewarm.py` | AOTY-42: pre-warms the shared `albums` table. Candidates under Last.fm's names: `tag.getTopAlbums` for the year's tag (listeners tag albums by release year) and the top artists' `artist.getTopAlbums`. The undated ones go to **mb-cold** in sync's message format, so the lane stays the only writer and hot work is never delayed. No local index check: the lane does it, and old albums with a trusted index hit cost no MusicBrainz request. `--dry-run` sizes it. First prod run (2026-11-23): 2,315 candidates, 411 already dated, 1,904 queued, 214 Last.fm calls. Re-run weekly as the year fills. |
| `tools/chart_check.py` | AOTY-21 acceptance: a deployed chart.json vs M0's rules (`score_rankings` plus the page script's member re-rank, transcribed) on the same store; `--env`, `--user`, prints `--label`. aws CLI, admin credentials. |
| `tools/rebuild_charts.py` | AOTY-82: force-rebuilds every chart in an env (users with a chart, then each group, since a forced member build skips its groups), one synchronous chart invoke at a time; `--dry-run` counts. Users printed by hash. Run after a ranking-rule deploy; it writes, so ask before prod. Admin credentials. |
| `tools/sync_check.py` | AOTY-18 acceptance check: chart year total vs counted scrobbles for one member (default the heaviest; labels `m01`.., never usernames). `--dotenv` points a worktree at the main `.env`. |
| `release-please-config.json`, `.release-please-manifest.json`, `version.txt`, `CHANGELOG.md` | release-please state. Don't edit the version or changelog by hand. |
| `pyproject.toml`, `requirements-dev.txt` | ruff (2-space indent, 110 columns, `tools/` excluded until AOTY-12 merges) and pytest config; pinned dev tools. |

## Running

Always use the project venv. The shell's `python3` is a pyenv 3.13 **without** `requests`;
it's a moving target (it changed between sessions once already), so never rely on it.

```sh
.venv/bin/python -m pip install -r requirements.txt   # if .venv is missing: python3 -m venv .venv first
.venv/bin/python aoty.py          # ~13 min cold, seconds with a warm cache
.venv/bin/python build_page.py    # ~10–20 s (100 parallel cover lookups)
open site/index.html

.venv/bin/python -m pip install -r requirements-dev.txt   # once, for the checks below
.venv/bin/ruff check .
.venv/bin/ruff format --check .   # `ruff format .` to fix
.venv/bin/python -m pytest
node --test web/test/*.test.mjs      # the page's pure JS (any recent Node)
```

The pure ranking cores are `aoty.aggregate_plays`, `aoty.rank_albums` and
`build_page.score_rankings`. Keep I/O out of them; the tests and the M1 Lambdas both use them.

`build_page.py` does `import aoty`, which works because the script's own directory is on
`sys.path` — run it by path, not as a module from elsewhere.

Ranking: unique listeners first, then total plays. A single play counts as a listener
(user decision, 2026-11-19 — no minimum-plays threshold, same as fmbot).

**The live app's rankings (user decision 2026-11-25, AOTY-63; M0 is frozen and keeps its own,
below).** By Track is gone everywhere, and with it singles: every ranking divides by track count.
- **User pages: one ranking, By Play** (`album` in chart.json): plays ÷ tracks. There is no
  ranking switch.
- **Group pages** have a switch, By Listener | By Play | Weighted. By Listener is the default; a
  saved `aoty-rank` that isn't one of these (such as the old `track`) falls back to it.
  - **By Listener** (`listener`): unique listeners, then album plays. Without it, one member
    looping a short record beat an album the whole group shared.
  - **By Play** (`album`): album plays, then listeners. This is M0's By Album.
  - **Weighted**: unchanged.
- **A member's view of a group** hides the switch. With one listener, all three are their album
  plays.
- **Charts built before this** keep their old shape until they rebuild. User charts have
  `album`, so they're fine. Group charts have no `listener`, so `group.js` shows `album` for
  By Listener until the next build. No version bump.
- **What counts as a single (`mbmatch.is_single`, AOTY-82, 2026-11-26).**
  - Typed `Album`: in at any length (Dopesmoker, The Necks).
  - Typed `Single`: out.
  - **Anything else** (`EP`, `Other`, `Broadcast`, or untyped): out under `MIN_ALBUM_TRACKS` (4).
  - This replaced "the type decides, whatever the length", which let a 1-track remix EP
    (New Order "Blue Monday (Hawtin Mix…)") and a 1-track "(acoustic)" typed `Other` score a whole
    album's plays from one play.
  - Not covered: secondary types (Remix, Live) aren't stored, so a 1-track remix typed `Album`
    still ranks.
- **A ranking-rule change reaches a chart only when it rebuilds.** Run
  `tools/rebuild_charts.py --env <env>` after the deploy (it writes; ask before prod).

M0's page (frozen) has three rankings (pill switch next to Poster | List, persisted as
`aoty-rank`), all computed in `build_page.py` from the CSV:
- **By Track**: the CSV order above.
- **By Album**: plays ÷ track count ("album plays").
- **Weighted**: plays ÷ tracks ÷ listeners (mean album plays per listener).

User decisions (2026-11-20): singles are left out of By Album and Weighted only, because
dividing by 1 track put them on top. MusicBrainz's release-group type decides,
whatever the length: gladie "I Want That For You" is a 4-track `Single` (out); a 1-track
`Album` like Dopesmoker or The Necks is in (user's call). `MIN_ALBUM_TRACKS` (4) applied
only to untyped releases (Last.fm fallback counts) until AOTY-82, which extended it to every
type except Album and Single; M0 shares `is_single`, so it follows. The track cache stores
`{"tracks", "type"}` per album.
**Member filter** (added 2026-11-20): a `<select>` right-aligned after the switches. It lists
"Everyone" (the default), then members by Last.fm username (the public name people will type
once published), sorted alphabetically ignoring case. Picking a member **re-ranks** by that
member's own plays: By Track = their plays; By Album = their plays ÷ tracks (singles still out);
Weighted = By Album, because listeners = 1 (no `WEIGHTED_MIN_LISTENERS` floor). Ties go to
server listeners, then CSV order. Persisted as `?user=<username>` (matched case-insensitively,
unknown name = Everyone, written with `replaceState`), not in localStorage. A member's
rankings are computed **client-side** from embedded JSON (`#aoty-data`, built by `page_data`;
the JS is `PAGE_SCRIPT`). Python picks the albums it needs: each member's top 100 under both
scores, plus every tie at the cutoff. Those 1-play ties pull in all ~570 albums (page ≈285 KB).

Weighted requires `WEIGHTED_MIN_LISTENERS` (3); without that floor, one-listener albums
took 15 of the top 25. Track counts come from the earliest Official matching MusicBrainz
release (the user considers MB the definitive source), with Last.fm `album.getInfo` as
the fallback.

**Discovery vs counting (fixed 2026-11-19):** the script used to count only each member's
top 100 albums, so anyone who played an album a little (rank 100–2,300) wasn't counted as a
listener: "you seem pretty sad…" showed 8 listeners instead of 13. Now `ALBUMS_PER_USER` (100)
only picks which albums are *candidates* (the ones that get MB lookups). Plays and listeners
come from each member's **full** paginated 12-month list (500–5,500 albums, 1000/page). A
failed page aborts the run rather than silently truncating. fmbot's per-album breakdown
(`.scratch/fmbot-album-plays.txt`) is a useful cross-check, but its member set differs from
`LASTFM_USERS`.

## Years come from the clock (AOTY-116, 2026-12-18)

There's no `TARGET_YEAR` any more (M0's `aoty.py`/`build_page.py` keep their own). The rules are in
`common/config.py` and `web/src/year.js`, both UTC; `tests/test_year.py` keeps their constants equal.
- **Current year:** the UTC calendar year. **Default year** (what a page, sync or build means when
  nothing names one): last year until Feb 1 00:00 UTC, then this year. In January people share
  their year-end chart.
- **Earliest year:** `FIRST_YEAR` (1877), or the user's `earliest_year`: the earliest release year
  among their dated albums, which the chart builder keeps on the users row (a conditional write,
  only ever lowered; years outside 1877..now ignored). chart.json and the status API carry it; a
  group's chart carries its members' minimum. `year.pickerRange` is the picker's range.
- **Sync pins its year into continuations**, so a sync across the Feb 1 cutoff finishes its year.
- **Every chart builder path takes the year explicitly** (event, else the default); a member's
  build rebuilds their groups for the same year.
- **The mb lane counts tracks for the default and current years** (`track_years`), so a new year's
  albums get counts in January. AOTY-36 replaces this with every year.
- **Nothing static names a year:** the shell's description and og tags are year-free (bots read
  them, and nothing deploys on Jan 1), the intro headline's year is filled from `year.introYear`,
  and `og-default.png` is year-free. `tools/serve_shell.py --now YYYY-MM-DD` previews another day.
- **Until AOTY-119, there's one chart per user or group, at a path with no year.** Released alone,
  the first sync after 2027-02-01 would replace each 2026 chart with an empty 2027 one. Don't ship
  this to prod without AOTY-119 before then.

## MusicBrainz — hard-won lessons

- **The search URL must name the entity**: `https://musicbrainz.org/ws/2/release-group/`. Bare `/ws/2/` returns a 301 and the original script silently treated every album as "no year".
- **Rate limit is 1 req/s per client and is the bottleneck.** The only real speedup is fewer requests: lookups are batched as one Lucene query `(artist:"A" AND releasegroup:"B") OR ...` of `MB_BATCH_SIZE` (20) albums, `limit=100`. Misses get one individual retry each.
- **A search hit is not a match.** The phrase `"1989"` also returns `1989 [nightcore]`, `1989 (Taylor's Version)`, live bootlegs. `pick_year` compares normalized title *and* artist credit itself, prefers primary type Album > EP > other, then earliest date.
- **A leading "The" doesn't stop a match** (`mbmatch.artist_tier`, AOTY-107, 2026-11-30). MusicBrainz
  credits "The Pictish Trail" where Last.fm says "Pictish Trail", and "Goo Goo Dolls" where Last.fm says
  "The Goo Goo Dolls"; both were stored as misses.
  - The pick sorts on the artist tier first (exact credit 0, "The" either side 1), then the title tier, so
    an exact credit always wins, even over an exact title: another band is a worse error than an edition.
  - A name that is only "the" never matches loosely.
  - **Aliases aren't matched** (くるり for Quruli): search results carry no aliases, and `artist:"Quruli"`
    doesn't find the release group. That's its own ticket, with release-group title aliases.
  - Live, only Last.fm's shorter name finds the hit (the phrase "Pictish Trail" is inside "The Pictish
    Trail"); the reverse ("The X" vs a credit of "X") is answered by the index.
- **An exact title beats an edition-stripped one** (`title_tier`, fixed 2026-11-21). `base_title` strips any bracket mentioning "version", so `1989 (Taylor's Version)` used to take the 2014 `1989` release group's year. Both `pick_year` and `pick_release` sort on the tier first. Deluxe editions still resolve to the original, because MusicBrainz keeps them in the original release group.
- **No big "albums being checked" numbers** (user decision 2026-11-23). Charts carry `pending_top`, the undated albums in the top 150 by plays (`chart_core.HOT_N` = sync's, the ones sent to mb-hot); a group counts any member's top 150. While it's > 0 the page says "still checking…" (a user page: "still checking your top albums…"). After that, a user page says nothing, because the cold tail can't move it. A group page says **"still counting deep cuts…"**, because a lightly played album many members share can still surface, since listeners rank first. The cold work still fills the shared `albums` table. `chart_pending` on the users row (the status API, first visit) is unchanged.
- **Charts show the root title** (user decision 2026-11-23): `chart_core` and `group_core` display `base_title(album)`, so "(Deluxe)", "(Remastered)", "(Expanded)" and the like never show. Editions already share the root's store key (`albumkey.album_key`). Side effect: "1989 (Taylor's Version)" also displays as "1989", because `base_title` strips any bracket mentioning "version".
- **Normalization (`norm`)**: NFKC + casefold, curly→straight quotes, punctuation collapsed. `base_title` strips Last.fm edition suffixes (`(Deluxe Edition)`, `[Remastered 2011]`) because MB release-group titles don't carry them — query with the base title, match against either.
- **503 = throttled.** `mb_search` waits the 503's `Retry-After` (at least `MB_MIN_INTERVAL`, plus up to `MB_JITTER` 0.5 s), up to `MB_MAX_ATTEMPTS` (8) tries. It never caches a failure, so the next run retries it. Confirmed misses (a 200 with no match) *are* cached as `null`. `MB_BACKOFF = "exponential"` restores the old `MB_MIN_INTERVAL * 2**attempt` x4.
- **Throughput is set by MusicBrainz's 503s, not by our pacing or the queries** (AOTY-10,
  two cold runs of 1,536 albums, 2026-11-21 ~10:00 and ~12:00 ET, `tools/mb_cold_run.py`):
  - ~45–55% of *all* attempts got a 503, steady minute to minute (not bursts), whatever the
    batch size or interval. A slower 2.0 s interval made it worse (61%), not better.
  - Every 503 carried `Retry-After: 1`. `X-RateLimit-Limit` is 400 and `-Remaining` had
    15–399 (median ~230) left on the 200 before each 503, so we aren't draining it. It's
    shared load on MusicBrainz's side.
  - Server time is small: p50 ~0.6 s, p95 ~1.4 s, for batches of 10–40.
  - With the old exponential x4 back-off, ~80% of a run was spent asleep, and 1–2% of albums
    gave up after four straight 503s (dropped, then retried next run).
  - Albums answered per second (run 1 / run 2): batch 20 1.53 / 1.14, batch 40 1.07 / 1.10,
    batch 10 0.79 / 0.62, batch 20 at 2.0 s 0.20 / -, and **Retry-After x8: - / 2.34, with
    no albums lost**. That's why the defaults are now Retry-After x8, batch 20, 1.1 s.
  - Retry-After was only in run 2. Re-run the benchmark if MusicBrainz's behaviour seems
    to change.
  - Expect a full cold `aoty.py` (~1,540 candidates) to take ~11 min at 2.3 albums/s, and up to
    ~20 min on a bad day.
  - For M1 (AOTY-2): one client warms ~2 albums/s at best, and half its requests are refused,
    so a shared, persistent release-year cache is mandatory. A cold user with ~100 new albums
    is ~45 s of lookups.
  - `mb_report` prints a per-run summary and appends per-attempt rows (status, timing, rate-limit
    headers) to `data/mb_requests.csv`.
- `MB_HEADERS` User-Agent falls back to a placeholder contact (`contact@example.com`) unless `MB_CONTACT` is set in `.env`; MB asks for a real one.
- **AWS Lambda is no worse than the laptop** (AOTY-12, 2026-11-21, `tools/mb_lambda.py`).
  - Method: a no-VPC Lambda in us-east-1 ran arm L, which uses arm E's settings. At the same
    time, the laptop ran the same 1,536 albums in the same order.
  - Window 1, 17:22 ET: Lambda 1.64 vs laptop 1.68 albums/s (0.98x), with 48% vs 49% 503s.
  - Window 2, 20:12 ET: Lambda 1.86 vs laptop 1.83 albums/s (1.02x), with 51% vs 51% 503s.
  - Neither side lost an album, and both found the same years.
  - Each window got a different outbound IP (one warm container per sweep). Neither shows any
    sign of other AWS tenants sharing our allowance: the first `X-RateLimit-Remaining` per slice
    was 0–383 of 400, about the same spread as the laptop's.
  - MusicBrainz answers faster from Lambda: p50 ~0.37 s vs ~0.6 s.
  - **Decision: the M1 `mb` lane stays a Lambda.** No Fargate and no NAT.
  - **This AWS account's Lambda concurrency quota is 1,000** (raised from 10 on 2026-11-22). At
    10, `put-function-concurrency` refused even 1, because AWS keeps 10 unreserved. A single
    MusicBrainz client (AOTY-19) can now use reserved concurrency.
  - `mb_lambda.py deploy | run | sweep | teardown` uses the `aws` CLI. Invokes use no CLI
    retries and a 910 s read timeout. The handler resets warm-container state
    (`aoty.reset_run_state`) and stops 150 s before the 15-min cap.

## 2026 release index (AOTY-13 spike, 2026-11-21)

Tools: `tools/mb_index_dump.py`, `tools/mb_index_crawl.py`, `tools/mb_index_eval.py`.
Output goes to `data/mb_index/`.

- **Search can't page past 500 results.** If `offset + limit > 500`, MusicBrainz returns
  HTTP 400 "Must retrieve at most 500 search results".
- **Paging is unreliable even below 500.** Results with equal scores move between pages: a
  3-page partition came back 4% short.
- **Day ranges overlap.** A partial date `2026-01` matches every day in January, and `"2026"`
  matches the whole year.
- **What does work: split by release-group id range.** Take the whole-year query
  `firstreleasedate:[2026 TO 2026-12-31]` and add `rgid:[lo TO hi]`; UUIDs compare as
  strings. Halve each range until it fits on one page of 100. The ranges don't overlap, so
  the per-range counts must add up to the total, and they did exactly. `aoty.mb_get`
  returns `count`/`offset` for this.
- **Counts:** 2026 has about 159.7k release groups:

  | Type | Count |
  |---|---|
  | Single | 82k |
  | Album | 51k |
  | EP | 21k |
  | No type | 2.7k |
  | Broadcast | 1.1k |
  | Other | 1.2k |

  About 2.1k have only a partial date (`2026` or `2026-MM`).
- **Full search crawl:** 79–84 min and 3,600–3,700 attempts, 42–44% of them 503s. The index is
  41 MB of JSON (9.6 MB gzipped).
  - Two back-to-back crawls (21:15 and 22:40 ET) both returned exactly their range counts, with
    no failed pages.
  - The second crawl contains all of the first, plus 25 new release groups, which is exactly how
    much the count grew. No record changed between the two, so the crawl is repeatable.
- **JSON dump:** `release-group.tar.xz` is 1.24 GB. A new dump comes out twice a week.
  - Download: 14.5 min at 1.4 MB/s from the laptop.
  - Parse: 4.66M records take 8 min of CPU, with a peak RSS of 5.4 GB. This builder holds
    every dated title in memory.
  - Records have type, date, credits and aliases, but **no releases or track counts**.
- **Hit rate, scored against all 1,530 albums M0 looked up:**
  - The dump keymap plus `pick_year` found **568/568** of M0's 2026 albums, with **0**
    false positives.
  - It also found Marmozets "CO.WAR.DICE.", which M0's live search had missed (a null
    there).
  - **A 2026-only index isn't enough.** The crawl and the 2026 subset of the dump both call
    Weezer "Weezer" a 2026 album, because a 2026 release group of that name exists. The
    1994 album only wins when release groups from all years are candidates.
  - That's why `keymap.json` holds every release group, of any year, whose `norm(title)`
    matches a 2026 one: 137k titles, 809k candidates, 173 MB (39 MB gzipped).
- **The dump goes stale quickly.** The crawl found 687 release groups from 2026 that weren't
  in a dump made about 22 h earlier. Only 57% of those are dated within the last 30 days or
  later; the rest are older releases being backfilled. So an index miss doesn't prove an
  album isn't from 2026.
- **Track counts:**
  - The release-group dump doesn't have them.
  - `release.tar.xz` (23 GB, about 5M releases) has per-medium `track-count`, `status` and
    the release group's type and date. A full pass is about 3.5 h, mostly download time at
    1.8 MB/s, plus about 2 h of CPU.
  - A live lookup costs 1.8 s per release group (one `release` search on `rgid:`). That's
    about 36 h for all 72k 2026 Albums and EPs.
- The AOTY-20 index that came out of this is in "Release index (AOTY-20)" below. Track counts stay
  live; if the `mb` lane can't keep up, a weekly `release.tar.xz` pass filtered to the target
  year is the fallback.

## Release index (AOTY-20, 2026-11-22)

- **Every dated release group of any year** (user decision), so years are data and the same
  index serves 2027+ and M4. Not the AOTY-13 2026-titles keymap, which would need a per-year build.
- **Format** (`common/releaseindex.py`):
  - 4,096 gzipped shards by `sha1(norm(title))[:3]` under `index/<dump>/` in the store bucket.
  - `index/current.json` is written last, so a build is live only once every shard is uploaded.
  - The manifest carries a fingerprint of `norm`. If `norm` changes, the mb lane turns the index
    off (`IndexErrors`) rather than silently missing everything and sending every album to live
    searches. **Changing `norm` means rebuilding the index.**
- **Trust rule:** an index answer is used only for an exact title (`title_tier` 0) of type Album.
  The dump lags days behind, so last year's single "X" would otherwise stand in for this year's
  album "X" that the dump doesn't have yet. EPs are untrusted too: a new same-named album would
  beat them. Everything else goes to the live search, and an index miss means "unknown".
  - **A "The" credit match is trusted too** (user decision, AOTY-107), though a newer exact-credit album
    with the same title could beat it. It needs two bands, X and The X, with same-titled albums. Trusting
    it is what lets each build's re-check (a) fix existing nulls: on the 2026-11-21 dump it newly answers 5
    of M0's nulls (Pictish Trail, Goo Goo Dolls, The Cursed, Downtown Boys, The Buggles), all correct, with
    0 trusted disagreements.
- **Accuracy** (`tools/mb_index_eval.py shards`, dump 2026-11-21, all 1,530 albums M0 looked up):
  - No trusted answer disagrees with M0.
  - 519/568 of M0's 2026 albums (91%) and 1,183/1,530 overall (77%) need no live year search.
  - The 142 untrusted hits all agree with M0 too: the rule costs lookups, never answers.
  - 6 albums M0 had as null are answered (Marmozets "CO.WAR.DICE." among them).
  - 199 are unknown to both.
- **Build** (`jobs/index/build.py`, Fargate Spot, daily 06:15 UTC):
  - It spills records to 16 files on disk by shard prefix. Peak RSS is 522 MB, against 5.4 GB with
    everything in memory. 10 min wall time on the laptop, plus the download.
  - 4.46M records, 3.1M titles, 280 MB of shards, the largest 195 KB.
  - First sandbox build (2026-11-22): 18.6 min in all, on 1 vCPU. The download ran at 7.6 MB/s
    from AWS (2.7 min, against 15 min on the laptop), and the parse took about 13 min.
  - EMF works from the ECS `awslogs` stream: CloudWatch extracted the build's metrics with no
    agent and no `PutMetricData`.
  - Daily, because Scheduler doesn't retry a task that started and died. The run exits early
    when the manifest already names the latest dump.
  - It keeps the build it replaced and deletes older ones, rather than using an age-based
    lifecycle rule, which would expire a live index if builds kept failing.
  - x86_64, because Fargate Spot has no ARM64. No ECR: AWS's public Lambda Python image, pinned by
    digest, fetches `code/index.zip`.
- **Past listening years are dated from the index alone** (AOTY-138, user decision 2026-12-19: "option A",
  after one member's 1944/all queued 51k cold messages, about 12 h of lane time, on staging).
  - A key is *past* when every year its messages name (sync's store years) had ended 30 days
    (`INDEX_FINAL_DAYS`) before **the dump was made** (its manifest name), so a stale index never makes
    a miss final. A key with a re-check message in the batch, or naming no year (prewarm, re-checks), is
    never past.
  - For a past key with the index readable: a miss is final (`year: null`, `year_source: "index_miss"`,
    no live search); an untrusted hit no newer than the newest year played and at least 2 years old
    (`OLD_YEARS`) is used (`"index_old"`). Anything else goes live as before.
  - Why: of 1,416 year lookups on staging, the index answered 859; of its 408 misses, live search missed
    403 too. What's given up is the live search's fuzzier reach on past years (about 1%).
  - Track counts are unchanged (AOTY-124's live counts for albums dated a year their messages name).
  - EMF plain fields `index_final_misses`, `index_old_trusted`; an `index_old` answer is also counted
    in `IndexUntrusted`.
- **Re-checks**, at the end of each build, to mb-cold with `"recheck": true`:
  - (a) A trusted answer that differs from the stored one, when the stored `rg_mbid` is one the
    dump has. Otherwise a newer live answer would be undone by every build.
  - (b) A null year looked up more than 30 days ago, for a live retry. The rewrite resets
    `looked_up_at`, so it's monthly per item. Capped at 5,000 per build. Not for an `index_miss`
    (AOTY-138, below): those come back through (a) or (c) when a dump gains the album, at the cost of
    one live request then. Live nulls from before AOTY-138 keep their monthly retry.
  - (c) `dump_match` (AOTY-108, 2026-11-30): a null year the index now has an *untrusted* hit for
    (an EP, a single, an edition-stripped title MusicBrainz gained after the lookup). A null with a
    *trusted* hit was already (a), so an exact-title Album like R.AGGS "Tape 2" resolves at the
    first build after it reaches a dump. The lane's fallback (below) ends the loop: an item comes
    back only if the lane couldn't use the index.
  - **Queued in priority order under the cap:** (a), then (c), then (b). The prewarm's ~11k nulls
    (2026-11-23/24) all reach 30 days together and would otherwise crowd the targeted ones out,
    build after build. `RechecksQueued` counts all three.
  - Measured in prod (2026-11-30): 11,772 nulls, ~120 new a day after the prewarm. Against the
    2026-11-21 dump, 65 had a trusted hit (AOTY-107's "The" cases) and 68 an untrusted one the
    live search can't reach ("Rosé, Bruno Mars — APT.": the phrase misses joined credits).
- **mb lane:**
  - **Fallback to an untrusted index hit** (AOTY-108, user decision): when the live search confirms
    a miss, the index's untrusted answer is stored instead of null, with `year_source:
    "index_fallback"` (only on those items), so they can be found or undone. Untrusted only means "a
    newer same-named release could beat it", and the live search just found nothing newer.
    Target-year fallbacks get the usual track lookup, so `is_single` still decides. Counted in the
    lane's EMF line as the plain field `index_fallbacks`, not a metric.
  - A re-check overwrites the item, decided per key: any message for an album that's a re-check
    counts.
  - It keeps the stored track count when `rg_mbid` is unchanged.
  - The manifest is re-read at most hourly, and shards are kept in a 128-entry LRU, so the mb
    Lambda has 512 MB.
- **Covers** (the Cover Art Archive fallback from the story) moved to AOTY-21. The stale-index
  alarm is AOTY-37.

## Last.fm data cost (AOTY-11 spike, 2026-11-21, 19 members)

- Year to date, members have 3.4k–34k scrobbles (mean 11.3k), which is 17–170 `getRecentTracks` pages
  at 200 per page. Each page takes about 1 s, so a heavy backfill is 3 min single-threaded. There were
  no error-29 rate limits at 4 req/s.
- **`user.getWeeklyAlbumChart` takes arbitrary `from`/`to`**, not only `getWeeklyChartList` boundaries
  (Sunday 12:00 UTC). Shifted weeks, a calendar month and the current partial week match counted
  scrobbles exactly. It is live, with no lag. **Each response is capped at about 1,000 album rows**
  (`limit` doesn't lift it), so the year-to-date range comes back short. Split any range whose result
  is near the cap.
- **Charts group by album artist; scrobbles carry only the track artist.** Compilations ("Various
  Artists") and featured-artist tracks split into many keys when you count scrobbles. Weekly play totals
  are still identical. Charts match `getTopAlbums`/M0's grouping; counting scrobbles doesn't.
- Charts have album MBIDs (69–83% of rows) but **no images**. Recent tracks have covers for about 94%
  of albums and MBIDs for about 84%. `extended=1` adds nothing for either and makes pages 61% bigger,
  so don't use it.
- The now-playing track is returned even for a pinned window in the past, so drop rows with no `date`.
  A nonexistent user returns error 6. The private-account error (17?) wasn't tested, because no member
  hides their listening.

## Albums of any year: cost (AOTY-115 spike, 2026-12-18, 19 members)

`tools/history_spike.py`, run against all 19 `.env` members from registration (2004–2026) to now.
Both of its controls passed:
- Last.fm: a split 2008 year's chart total equalled its counted scrobbles, 2,120 = 2,120.
- Index: the shards reproduced AOTY-20 on M0's candidates, 1,183 agreeing and 0 disagreeing.

**Last.fm: a whole history is cheap as year ranges.**
- One range chart per year, split on the cap, takes 3 to 371 calls per member; the median is 36. The
  heaviest member, with 520k plays over 22 years, took 371 calls in 8 min.
- Calls take about 1.3 s each, mostly server time. So 0.5 s pacing isn't the limit, and the minutes
  are roughly calls × 1.3 s.
- In sync's weekly store format the same histories would be 51–1,221 calls, up to about 25 min:
  3–10× more. **Settled past years want range buckets** (AOTY-117).
- Back-dated plays before the registration year were negligible: 47 plays, one member.

**Albums: the table grows by about 135k.**
- The 19 histories hold 135,449 distinct albums. Only 19% are in two or more histories.
- Each heavy member still adds 5.6k–26k albums nobody else has. Sharing the table doesn't save much
  across histories, unlike a single year.
- Light members (by plays) add 0.7k–5k albums each.

**Index.** Trusted answers cover 34% of history albums, untrusted 18%, and 48% have no hit. Of the
untrusted, 16.5k are typed Single, 5.7k EP, and 1.6k matched only on an edition-stripped title.

**Lane hours: the per-miss retries dominate.** The model counts MusicBrainz requests at 1.27 s each.
Year searches take a batch of 20 plus one request per miss; track lookups are batched (low) up to
1.8 s per album (high).

| work, on a cold table | year h | track h (low–high) | lane days (high) |
|---|---|---|---|
| every history album (135k) | 24.5 | 2.5–35.3 | 2.5 |
| top 150 per member and listening year (14k) | 1.2 | 0.4–5.5 | 0.3 |

- One heavy member alone is 2–6 year hours plus up to 9 track hours.
- The 64.9k index misses cost one request each: about 23 h of the year searches.

**Track counts: from the dump.** One `release.tar.xz` pass on AWS takes about 3 h (23 GB at 7.6 MB/s,
plus parsing 5.0M records). It costs no MusicBrainz requests, whatever the album count. Doing the same
live is up to 35 lane hours for 70k dated albums. The recommendation is on AOTY-36: live track lookups
only for mb-hot, and the dump for the rest.

**Trusting old years more saves almost nothing.**
- 18.7k untrusted hits are dated 2024 or earlier. Trusting them skips about 0.3 lane hours, because a
  found album shares its batch.
- Where M0's cache had them (a sample leaning recent), 39 agree and 0 disagree.
- The cost is in misses, not in trust.

**Tag pre-warm per past year: cheap, and covers the plays that matter.**
- `tag.getTopAlbums` for one year takes 20 calls and about 1k albums.
- It covered 24% of the members' 2015 albums but 53% of their 2015 plays.
- For 2020 the figures are 13% of albums and 38% of plays.

"Already known" here is M0's local year cache, a weak proxy. The spike didn't read a real `albums`
table, because that needs admin credentials.

## Sync any listening year (AOTY-117, 2026-12-18)

- **POST sync takes `{"year", "all"}`** (no body: the default year). `api_core.listening_years`:
  `[year]`, or for since-release `year..current`, never before the user's `registered_year`. **One
  message per year, the default year first, then newest first**, each `{"username", "year"}` (the year
  always rides along, so a message queued Jan 31 still syncs its year on Feb 1). Several years answer
  `{"queued", "years": {year: "queued" | reason}, "status"}`; one year answers as before.
- **Per-year fields are flat on the users row** (`common/yearfields`): 2026 keeps the names every row
  had; any other year is `<field>_<year>` (`state_2027`, `progress_2020`, `chart_built_at_2027`).
  - Not a nested map: `dynamo.from_item` drops maps, nested SETs fail without the parent, and a
    map would need a hand-off at the Feb 1 turnover. Not `alice#2020` rows: Scans would need filters.
  - Per year: state, the sync timestamps, progress, error_code, `last_full_sync_at`, `chart_*`. The
    account's: display name, `registered_year`, `earliest_year`, theme, background, `preview`,
    `queue_ticket`. Read a year with `yf.view(row, year)`; write with `yf.fields`.
  - `yf.is_new(row)` = no year ever synced: a new user meets the new-user guards and gets a ticket
    and a random background **whatever year they ask for**.
- **Cooldown and status are per year.** `GET status?year=&all=`: one year's view, or the window's
  slowest year plus `years: {done, total}`. A year whose sync isn't followed by a chart build (any
  but the default year, until AOTY-119) is never "building".
- **Ranges.** A past year never fetched is **one whole-year range**, split on the cap
  (`sync_core.ranges_for`, `store["ranges"] = "year"`). A year already in weeks (every year synced
  before, and the year that just ended) stays weekly. `fetch_range` checks the time before each
  call (`OutOfTime`): a heavy year is never half kept; the message continues.
- **Settled past years are free** (`sync_core.settled`): no Last.fm call, the year's fields marked
  done. The monthly full pass is the current year's only; back-dated imports into a settled year are
  ignored. A year before `registered_year` is an empty, settled store.
- `registered_year` comes from `user.getInfo` (`lastfm.Client.user_profile`): the api's new-user
  check, and sync whenever the row lacks it (with the 30-day display-name refresh).
- **Only the default year's sync starts a chart build, writes the first-visit wall, or counts as a
  first-sync timing**: there's one chart.json per user until AOTY-119. The cover harvest is bounded to
  the year (`to=`), and skipped for range stores (their covers come from the chart builder).
- **Not solved here (AOTY-123):** each past year sends its top 150 to mb-hot. A heavy history is
  hours of lane time (AOTY-115) and can delay other users' hot work until priority lands.
- `tools/sync_check.py --year 2019 --year-range` checks the new path: the heaviest member's 2019 was
  16 calls, 25,635 plays = 25,635 counted scrobbles (2026-12-18). The tool now counts scrobbles to the
  year's end, not to now.

## Sync worker (AOTY-18, 2026-11-21)

Following the AOTY-11 spike, it stores **per-(album, chart week) totals from `getWeeklyAlbumChart`**,
not daily totals from paging scrobbles (the story text was revised to match).

- **Weeks:** the first range is `[Jan 1 00:00 UTC, first Sunday 12:00)`, then Last.fm's Sunday-12:00
  weeks, clipped to the year end. A bucket's id is its `from`.
- **Settle rule, not a high-water mark:** a week is refetched and **overwritten** until it has
  been fetched at least 3 weeks after it closed. With regular syncs, that's the current week plus
  the last 3 closed ones (4 calls). A monthly full pass (`full_started_at` in the store) catches
  older back-dated imports and resumes after a kill.
- **Checkpoint** = the store object, written every 8 weeks. There are no continuation messages:
  the sync queue is FIFO with content-based dedup, so an identical body sent within 5 minutes is
  dropped. When time runs short, the worker sets the message's visibility to 0 instead.
- **mb queueing:** albums with no `albums` item go to mb-hot (the user's top 150) or mb-cold, at
  most once a week per album (`queued_at`). Albums found in the table are marked `resolved` in the
  store and never re-checked. A crash can still send duplicates, so AOTY-19 must be idempotent.
- **Errors:** 6, confirmed by `user.getInfo`, and 17 end as `not_found` / `private` without an SQS
  retry; a new message always tries again.
  - Any other failure sets `state=retrying` and the message's visibility to 60/120/240/480 s.
    Otherwise it waits out the queue's 90-min visibility timeout, blocking the user's FIFO group,
    which is how the first staging sync looked "stuck".
  - The last of 5 receives writes `state=error`.
- **Keys never go blank:** `norm` strips punctuation, so `album_key` falls back to the casefolded
  name for all-punctuation titles and artists (`( )`, `!!!`). DynamoDB rejects an empty key
  string, and that crashed the first real staging sync after all 47 weeks.
- **Covers:** recent tracks give covers, matched by album MBID, then by key. Compilations rarely
  match, because scrobbles carry the track artist, so AOTY-21 needs an `album.getInfo` fallback.
- **Rate:** 0.5 s per call per worker, with `maximum_concurrency` 2 on the event source mapping
  (the AWS minimum). The quota is 1,000 now, so reserved concurrency is possible if it's needed.
- Logs carry a 10-character hash of the username, never the name.
- **Charts leave out scrobbles that have no album name** (`tools/sync_check.py`, 2026-11-21). For the
  lightest member, the chart total was 3,254 against 3,373 scrobbles: exactly the 119 with no album.
  Compare chart totals with scrobbles *that have an album*. Album-less plays can't rank as albums anyway.

## MusicBrainz lane (AOTY-19, 2026-11-22)

- **One client per environment**, not globally: the mb Lambda has reserved concurrency 1.
  Staging, prod and sandbox each have one, and a laptop tool (`tools/mb_parity.py`,
  `aoty.py`) is another. Run laptop tools while the deployed lanes are idle.
- **The mb Lambda is the only writer of the `albums` table.** The sync worker reads it; any item,
  a confirmed miss (`year` null) included, counts as resolved until the index build asks for a
  re-check (AOTY-20). The index only skips the year search: the lane still writes the item and
  looks up tracks itself.
- **Items are keyed by the message's `artist_key`/`title_key`**, never recomputed: sync's
  `album_key` has a fallback for all-punctuation names that `norm` alone would miss.
- Item fields: `year` (int or null), `rg_mbid`, `primary_type` (the year's release group),
  `lastfm_mbid` (stored, not used for lookup), `looked_up_at`, and, for albums a chart can rank,
  `tracks`, `tracks_type` (the matched release's group type, which `is_single` reads) and
  `tracks_source` (`musicbrainz`, `lastfm` or null).
- **Track counts for any year (AOTY-36, 2026-12-18).** Following AOTY-115: live lookups for what
  waiting users need, a release dump for the long tail (AOTY-125, below).
  - Counted: the default and current years (any queue), and an album dated a year one of its
    messages names, **hot or cold** (sync puts the store's year on every message; the lane collects
    a set of years per key). A 1994 album in a 2026 store isn't counted: it can't rank on the 2026
    chart.
  - **AOTY-124 (2026-12-18) overrode "mb-cold past-year albums wait for the dump"** for albums dated
    the store's year, as its ticket recommends. Without it, a past year's album dated X past rank
    150 never got a count, read as a single, and silently fell off X's chart (staging 2025: 129
    dated, 24 charted). The cost is bounded by the albums dated that year (~100–130 per user-year).
    A heavy since-release history is AOTY-123's; the dump (AOTY-125) is still the long-term route.
  - **AOTY-141 (2026-12-19, user decision) narrowed it: live counts for each past year's top 150 only**
    (what sync sends to mb-hot; the lane knows a batch's queue). A past year's cold album is dated but its
    count waits for the release dump (twice a week, AOTY-125, fixed by AOTY-135). Staging: 1,315 of
    3,025 lane messages in one window were live count-only lookups of one history's cold tail.
    - **The bound:** once a cold item's `looked_up_at` is `COLD_LIVE_AFTER_S` (3 days) old, sync's
      weekly re-send gets the live lookup (Last.fm fallback, a null settles it), so names the dump
      can't match never wait forever. The dump task isn't re-run between dumps: something is always
      uncounted, so it would stream 23 GB a day.
    - A dump answer in the same batch as the album's own message is used, for the release group the
      lane matched (`tracks_source: "dump"`). EMF plain field `tracks_deferred`.
    - **`pending_top` counts uncounted albums in the top only** (users: `top_keys`/`hot`; groups:
      each member's top, ∩ the union of their per-year tops for since release), so a past-year page
      stops saying "still checking" once its top is counted. `pending` still counts them all. The
      pending file's `top` matches (AOTY-139's "every counting key" narrowed).
  - **"Needs tracks"** (`mbmatch.needs_tracks`) = a year and **no `tracks` attribute**. A lookup that
    found nothing stores `tracks: null`, which counts as done, so nothing loops.
  - **Track-only path:** a message (either queue) whose item is dated one of its years and needs
    tracks keeps the stored year, `rg_mbid`, type, `year_source` and `looked_up_at`, and only adds
    the count (no index, no year search; release searches are by name). A failure writes nothing.
  - **A stored count is never dropped:** a re-check (the index build's, on mb-cold) always wants
    tracks for an item that has them, reusing the count when `rg_mbid` is unchanged.
  - **Every sync, settled or not, checks for albums that need a count** (`sync_core.tracks_candidates`,
    BatchGetItems projecting `#y, tracks`) and re-sends those dated the years it looks for (the
    store's, plus a since-release request's X) as `{"tracks_only": true, "year"}`: the top 150 to
    mb-hot, the rest to mb-cold, at most once per `REQUEUE_AFTER` (`tracks_queued_at`). It ignores
    `resolved` marks, so stores synced before AOTY-36 need no migration.
    - When every year looked for is the default or current year, only the top 150 is read: the lane
      counts those years' albums from any queue anyway.
    - Otherwise **the whole store** is read (AOTY-124). Each key remembers its last check
      (`mark_tracks_checked`: `tracks_seen`, `tracks_checked_at`, a permanent `counted`), so a store
      isn't re-read in full every sync, yet a since-release request still reads keys seen dated its
      year. Keys with no item aren't marked.
  - **Charts wait on counts** (AOTY-124): `chart_core.counting_keys` (dated the chart's year, needs
    tracks) add to a user chart's `pending`, `pending_top` and `chart_pending`, so the page says
    "still checking…" instead of showing a short chart as final. The pending file is
    `{"keys": undated, "tracks": counting}`, and the pending pass rebuilds only once an undated key
    has an item or a counting key a `tracks` attribute (an item alone would rebuild on every poke).
    Group charts count them in `pending_top` too since AOTY-132 (below), which gave groups a
    pending pass of their own. Before this, a chart with nothing undated had `pending` 0 and the pass
    never rebuilt it, so even a top-150 count waited for the next sync.
  - **Group charts wait on albums too (AOTY-132, 2026-12-19).** A group visit's sync makes no user
    chart (AOTY-122), so a past year's or since-release group chart often has no member chart whose
    rebuild would reach it (the pass's `_groups_with(*rebuilt)`).
    - Each `build_group` writes `groups/<slug>/<window>chart_pending.json` in the store bucket
      (`{"keys", "tracks", "top"}`: undated, counting, and those in some member's top 150), and the
      entry's `pending` in the meta's `charts`.
    - `_save_group_index` sets `pending_gsi = "1"` on the meta while any entry is pending or stale,
      REMOVEs it at 0. The groups table has its own sparse KEYS_ONLY GSI `pending`.
    - The pass Queries it after the users (skipping groups `_groups_with` just rebuilt) and runs
      `_rebuild_pending_group`: entries `stale`, or whose keys got an item or count. A landed key in
      `top` rebuilds at once; one only in the cold tail waits until the chart's `read_at` is
      `GROUP_PENDING_MIN_S` (300 s) old, since a 25-member since-release build is the costliest build
      and the cold tail moves on nearly every mb poke.
    - **It never saves its own copy of the index** (`build_group` reads and saves its own; saving the
      pass's older copy would undo each build's stamps and loop). It only unmarks a group with
      nothing waiting.
    - Counting keys in a member's top count toward the group's `pending_top`, so group pages say
      "still checking…" while top counts land (as user pages since AOTY-124).
    - Rename doesn't copy `pending_gsi`. No migration: existing groups are marked at their next build.
    - EMF: the plain field `groups_pending_built`.
  - **The pending pass's rate (AOTY-139, 2026-12-19).** Staging: one member's `1944/all` (15,784 undated)
    was rebuilt 33 times in 2 hours, with every chart of their groups each time; pending passes took 71% of
    the concurrency-1 chart Lambda and async requests queued about 35 minutes.
    - Users and groups share one rule, `_should_rebuild`: stale, or a file with nothing in it, rebuilds; a
      landed key in the file's `top` rebuilds at once; a cold-tail landing waits until the chart's
      `read_at` is old: `PENDING_COLD_S` (600 s) listened, `PENDING_COLD_ALL_S` (1800 s) since release
      (its page never says "still checking" for cold albums), `GROUP_PENDING_MIN_S` (300 s) groups. Until
      then only the top keys are read. User files gained `top`: undated keys among the top 150 (`hot` for
      since release) plus every counting key. A file without `top` counts every key as top.
    - A deferral keeps the mark, and an EventBridge Scheduler `{"pending": true}` every 10 minutes
      (`schedule.tf` `chart_pending`, the mb schedule's role) comes back for it: the lane pokes only after
      writing something.
    - The member loop (`_groups_with(*rebuilt)`) now rebuilds only legacy groups (an empty index, or
      entries with no `pending`): a marked group is the group pass's; a settled one waits on nothing. So
      an index re-check that changes an already-dated album reaches a group at the next sync, as for users.
    - EMF plain field `pending_deferred`.
  - `tests/test_track_counts_e2e.py` runs sync → mb → chart through one in-memory AWS, with a
    control that passes on the pre-AOTY-124 code.
- **Track counts from the dump (AOTY-125, 2026-12-18).** `jobs/index/tracks.py`, a daily Fargate
  Spot task (`kamp-aoty-<env>-index-tracks`, 07:30 UTC), runs once per new dump (`tracks/state.json`,
  written last). Runbook: `infra/README.md`, "Track counts from the release dump".
  - **The lane stays the only writer.** The job sends mb-cold messages with
    `"dump_tracks": {"rg_mbid", "tracks", "type"}` and **no `year`**. The lane writes them
    (`_write_dump_counts`, `tracks_source: "dump"`, no MusicBrainz request) only onto an item that
    still `needs_tracks` with the same `rg_mbid`; anything else drops the message. A key that also
    has a sync or re-check message in the batch takes the usual path. The free path's time is kept out
    of `RunSeconds`, which `mb-slow` divides live answers by.
  - **The pick is `mbmatch.pick_release` itself** over the group's dump releases, shaped like search
    results (the media's `track-count`s summed), so the title and artist tiers, Official, date and
    count tiebreak match the live lane. A release with no counted medium is never picked: a stored 0
    would read as no count yet count as done, dropping the album from every chart for good.
  - **Parity fails closed:** live-counted items in groups the dump has are compared, leaving out pairs
    whose type differs (the live search, by name, chose another group). Under 90% over ≥200
    compared, nothing is sent. Wrong dump counts would never be replaced: a count is never dropped.
  - **Streaming:** `release.tar.xz` is never saved. `ResumingReader` sits under tarfile's one xz
    decompressor and resumes a dropped connection with a Range request, requiring a 206 from exactly
    the offset (5 resumes). Only each line's `release-group` object is decoded (`raw_decode`) until
    its id is wanted, because every line has one and a full `json.loads` per line was the AOTY-13
    probe's whole CPU cost (~330 s per GB compressed). With nothing uncounted, nothing is streamed.
  - Not run against a real dump in the PR (23 GB). The first staging run's parity line is the check.
  - **Its first staging runs died on the first S3 read** (AOTY-135, 2026-12-19): the task role's
    `s3:ListBucket` was limited to `index/*`, so the missing `tracks/state.json` answered 403, not 404.
    Until fixed, every track count went live (1,315 of the lane's 3,025 messages in one window). The
    grant is unconditional now. `read_state` still re-raises AccessDenied: a refusal is never "missing".
- **An album is written whole or not at all.** If the year is found but the track lookup fails,
  nothing is written and the year is looked up again next time (`YearWasted` in EMF). Unlike M0,
  a failed Last.fm fallback is a failure, not a cached `None`.
- **Time:** the client takes a deadline and never starts an attempt that might not finish by it
  (one `mb_get` can take minutes over 8 tries). A run stops starting batches 30 s before its
  deadline and releases that batch's failures (visibility 0). If work is left, it logs
  `work_left`; the next run comes from the schedule.
- **It never invokes itself (AOTY-58, 2026-11-27).** Each self-invoke was one more hop in the same
  request chain, and Lambda's recursive loop detection stops a chain after about 16 hops. Prod's
  1,904-album prewarm backlog hit that, and AWS Health sent runaway-termination notices.
  - An EventBridge Scheduler start every 5 minutes (`schedule.tf`) is outside any chain.
  - Don't set `RecursiveLoop: Allow`: it removes the guard.
  - The `*-recursion-dropped` prod alarms watch `RecursiveInvocationsDropped`.
  - sync's continuations (sync → SQS → sync, up to 20) are a chain too, and the pokes they send to
    mb and chart carry it.
- While a run goes, every other start is throttled and retried by Lambda until the 1 h max event
  age. Harmless: each one exits fast on empty queues. The empty check long-polls both queues. So a
  backlog's runs follow each other within about 5 minutes (retry backoff or the next tick).
- An empty run (most scheduled starts) leaves `RunSeconds` and `AlbumsPerSecond` out of its EMF.
  Otherwise its ~2 s of polling would drag down `mb-slow`'s albums per second in a light hour.
- **Parity (`tools/mb_parity.py`, 2026-11-22 12:15 ET, laptop):** all 1,536 M0 cold-run candidates
  resolved with none failed. Years were the same for all 1,530 that M0's cache had. The other 6 were
  never looked up by M0; the new answers look right. Track counts and types were the same for all
  568 that M0 had. There were 812 requests, 433 of them 503s (53%), taking 17.2 min at 1.48
  albums/s, including track lookups.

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
  it fine. Now idle with no album totals and a sync finished within 6 hours (`fv.LATE_MAX_MS`, the chart
  request's lifetime since AOTY-140), or a watch timeout while `building`, says "making your chart… this
  page will catch up on its own" and watches quietly (every 30 s for 30 minutes, then every 5 until 6 h
  past the sync). Past 6 h, or with no finished sync, `gaveUp` is honest. No server change: a 6 h
  `building` would hide "ready to see your chart?" for members synced only by group visits.
  Preview: `serve_shell.py`, `user/late1`.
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

## Sync on visit (AOTY-22, 2026-11-23)

- User decisions: status is a **GET API** (`<base>api/users/<name>/status`, reading the users
  row), not a `status.json`; a user with **no chart yet also gets the sync** (minimal "No chart
  yet" panel; AOTY-24 replaces it).
- POST sync order: the **conditional update first** (state=queued, `sync_requested_at`), then
  SendMessage, undone if the send fails. Sending first loses a race: the sync worker can set
  `syncing` before a late update, the condition fails, and the cooldown is never recorded.
  A crash between the two is bounded by `STUCK_AFTER` (30 min), after which a POST queues again.
- The sync worker writes `sync_finished_at` (and `done`) **before** starting the chart build,
  so `chart_built_at` is never earlier and the status can't sit in `building`.
- `last_synced_at` is the sync's *start* time; use `sync_finished_at` for "when it ended".
- Abuse guards: JSON content-type only (no cross-site form POSTs), per-user cooldown, new users
  refused while the sync queue is over `max_queue_for_new`, `not_found` rows expire after a day
  (TTL). AOTY-26 added the rest (below).
- `tools/serve_shell.py` fakes the API (a 12 s pretend sync) so the banner and the in-place
  repaint can be previewed locally.

## Guardrails (AOTY-26, 2026-11-23)

Runbook and knobs: `infra/README.md`, "Guardrails". User decisions: the load test runs in
**sandbox**, not staging (a fake Last.fm must never be switchable where real users are); syncs
stop through `pause_syncs` at the api, plus disabling the sync mapping as the hard stop.

- **A long queue used to read as a dead sync.** `STUCK_AFTER` (30 min) made a `queued` row
  `idle`, so the page said "couldn't build a chart" and the next POST queued the user again. A
  queued row now stays live while the sync queue holds messages (`api_core._running`).
- **Fail closed for new users:** an api container that has never read SSM treats new users as
  paused; a malformed value keeps the last good one. `enforce_origin` is Terraform, not SSM, so an
  SSM outage can't open the lock.
- **The origin secret is kamp-site's** (SSM SecureString it creates; AOTY's state stays secret
  free). Only a request carrying it has its forwarded IP headers believed; otherwise `sourceIp`.
  Confirm on staging which IP header arrives (the api logs the header shape, no addresses)
  before relying on it.
- **Queue position** = tickets handed out minus tickets used up or burnt, clamped to the queue
  depth; the page shows only the minimum it has seen (FIFO doesn't order across users).
- **Sync reserves `sync_concurrency` + 1**, one more than the mapping's `maximum_concurrency`:
  equal values let a stray direct invoke throttle the mapping into the DLQ.
- Last.fm is also called by the chart builder (covers) and the mb lane (track counts), so
  `sync_concurrency` caps the sync worker's rate only. The fake is wired into all four functions.

## Group guardrails (AOTY-53, 2026-11-27)

Runbook: `infra/README.md`, "Guardrails" and "Alarms". User decisions:
- **New metric names only where an alarm needs one.** `AuthFailures` is the only new metric. Group
  creates and adds are the api line's `outcome` (`created`, `added`), and group builds are plain
  fields on the chart line (`groups_built`, `groups_coalesced`, `group_seconds_max`,
  `group_members_max`), shown by two free Logs Insights tables on the dashboard.
- **`max_groups_per_owner` (10) is soft:** `by_owner` is counted before a create, so two racing
  creates can make an 11th.
- **`pause_groups` stops creates and member adds only** (503 `groups_paused`). Renames, deletes,
  themes, removals, leaving and visit syncs carry on. A container that never read SSM counts as
  paused (`Settings.groups_paused`), as for new users.
- One PR.

Notes:
- **`max_group_member_adds_per_hour` (50) counts distinct names per owner**, across their groups,
  in guard items `adds#<name_tag(owner)>#<hour>`: the per-IP limit's set pattern
  (`_allow_in_window`), so a retry of the same name is free. It's checked after the cheap refusals
  (missing, forbidden, member, full) and before any Last.fm call or IP slot.
- **`AuthFailures` counts only failures of ours** (`api_core.auth_failure`): `unavailable`,
  `bad_name`, and `lastfm_failed` unless the code is a token error (`lastfm.TOKEN_CODES`, 4/14/15).
  A forged callback, a missing state or token, or a made-up token never counts, so a stranger can't
  trip `auth-failures`. Every auth line carries it, 0 or 1, `api/me` included.
- **`chart-failures` alarms on `ChartFailures`**: `_guarded` catches each user or group build's
  exception, so the `chart-errors` Lambda alarm never sees one.
- **GetParameters takes at most 10 names**, and `guardrails.NAMES` has 9 (a test checks). The next
  knob means splitting the read.
- **The load test's owners are signed in with cookies minted locally** from sandbox's
  `session_key` (admin credentials, after `sb.guard`). No deployed code gained a fake sign-in.
  `--users 0 --groups 10 --members 25`; the report's coalescing comes from the chart line's fields.
- New members from a group already went through the new-user checks (`check_new_user`,
  `max_queue_for_new`), and coalescing was AOTY-55's: this story only measures it.
- Preview: create a group named `too many…` or `paused group…`; add `adds-max1` or `paused-adds1`.

## Usernames (AOTY-80, 2026-11-27)

- **One rule**, `lambdas/common/username.py` `USERNAME_RE`: lowercase letters, digits, `_`, `.`
  and `-`, up to 64, starting with a letter, digit or `_`.
  - The api, sync and chart builder import it.
  - The page has a copy, `web/src/intro.js`, which `tests/test_username.py` keeps the same.
  - It's also the path-safety rule: a leading `.` or `-` stays refused, so a name is never a `.`
    or `..` segment.
- **Older Last.fm accounts start with `_`** (`_korps_`), even though signup now wants a letter
  first. They were refused before any lookup until AOTY-80.
- **CD's smoke test needs a name the rule refuses**: `-smoke-` (POST sync → 400, no Last.fm call).
  It was `__smoke__` until the rule took a leading `_`. Valid, it would have called Last.fm and
  written a `not_found` row on every deploy. `test_username.py` checks `deploy.yml`'s smoke name,
  so loosen the rule and that test fails first.

## Sign-in (AOTY-47, 2026-11-23)

- **Nothing stored.** The session is an HMAC-signed cookie `{u, iat, exp}` (30 days); Last.fm's
  session key is dropped in `lastfm.auth_get_session`. Secrets (`session_key`,
  `session_key_previous`, `lastfm_api_secret`) are the api's alone: `auth_param_arns`, never
  `ssm_params`, which `function_params` grants to every function.
- **Payload v2 cookies** arrive in `event["cookies"]` (a list), not `headers["cookie"]`, and go
  out in the response's `cookies` list. Tests build events that way.
- **Last.fm returns the name in its casing:** lowercase before signing, or `USERNAME_RE` refuses it.
- **The nonce is in the callback path** (`api/auth/callback/<nonce>`), since Last.fm appends
  `?token=` to `cb` itself. No nonce match, no `auth.getSession` call (login CSRF).
- **Keys unreadable = 503, never 401**, so an SSM outage doesn't read as "signed out". A key
  under 32 bytes counts as missing.
- **Signatures are compared as encoded text:** base64's spare trailing bits let several
  spellings of one signature decode to the same bytes (a test caught it).
- `cb` overrides the registered callback, so each env keeps its own API key. No kamp-site change
  was needed: the `api/*` behaviours already forward cookies (`AllViewerExceptHostHeader`).
- Sign-out clears one browser's cookie; `signout?everywhere=1` revokes the rest (AOTY-57, below).

## Sign out everywhere (AOTY-57, 2026-11-24)

- **A cutoff, not a counter** (user-approved deviation from the ticket's `{u,iat,exp,e}`). The
  stored `revoked_at` (epoch seconds) revokes any session with `iat <= revoked_at`
  (`session.is_revoked`). The cookie format is unchanged, so pre-existing cookies are covered.
  - A sign-in in the same second as the revoke is revoked too. That fails safe; it's documented,
    not fixed with `iat_ms`.
- **Stored in the groups table** (`pk session#<name>`, `sk meta`, `revoked_at` N), not guard, which
  is "not precious": losing a cutoff revives revoked sessions.
  - Never give these items `owner` or `username`, which would put them in the GSIs.
  - `sandbox_reset.py` wipes them; that's accepted.
- **`session_user` always checks**, so a new route can't forget the check. It returns
  `(user, "ok" | "signed_out" | "revoked")`, with a consistent read by default; `api/me` alone
  passes `consistent=False`.
  - An unreadable cutoff raises `SessionUnavailable`, which callers answer with 503, never 401.
  - A cutoff that isn't a number revokes everything.
- **`everywhere` needs a valid, unrevoked session**, so a revoked copy can't keep pushing the cutoff
  forward. Its write only moves the cutoff forward (`groups_store.REVOKE`). On failure it answers
  503 and keeps the cookie.
- Prod's `group_writes` flip was its own PR (AOTY-62), after the release carrying this was live in
  prod, so writes couldn't turn on before the revocation code was deployed.
- Runbook (revoking one user by hand): `infra/README.md`, "Revoking sessions".

## Groups (AOTY-48, 2026-11-24)

- **Membership items, not a list:** `pk group#<slug>` with `sk meta` or `member#<username>`, so the
  `by_member` GSI answers "which groups is X in?" (DynamoDB can't index into a list). The GSI key is
  `username`, because `user` is a reserved word. `by_owner` is sparse, on meta items only, because
  an owner may remove themselves and still owns the group.
- **The cap holds under concurrency:** every membership change is one `TransactWriteItems` with the
  meta (`member_count < 25`, owner check). Cancellation reasons (with `ALL_OLD`) say which condition
  failed; `TransactionConflict` is retried.
- **Renaming moves the slug** (user decision 2026-11-24): one transaction moves the meta and members
  to the new pk (at most 52 items, under the 100 limit); the old URL then 404s, and its chart is
  deleted. The meta's theme moves with it, guarded by `theme_set_at` (AOTY-76, "User themes").
- **Chart deletes go through the chart Lambda** (`{"group", "deleted": true}`), not the api, so the
  Lambda's single concurrency orders them after any build in flight; a delete on a slug that's a
  group again by then rebuilds it instead.
- **`chart_built_at` is the `chart_requested_at` read before the build**, not its end time;
  otherwise a member change made during a 25-member build would be skipped.
- **Member adds reuse POST sync**, split into `check_new_user` (the new-user pause, the per-IP
  limit, `user.getInfo`) and `request_sync` (cooldown, `pause_syncs`, busy, queue). A new member is
  refused before anything is written while new users are paused or the queue is busy. A failed SQS
  send keeps the member (`sync: not_queued`): undoing it would be a second write that can fail too.
- `block_group_adds` on the users row is read here (409 `cannot_add`, neutral); AOTY-49 sets it.
- **`group_writes`** (Terraform) is the writes kill switch: on in every env since AOTY-62.
- **Migration:** the beta's S3 groups move with `tools/beta_group.py migrate` right after each
  env's deploy; until then their charts serve but don't rebuild.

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
  (`ready`/`total`) and the chart's `waiting`, not only `generated_at` (`groupedit.rebuild`).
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

## Group visit sync (AOTY-55, also AOTY-60, 2026-11-24)

- **A group page's visit syncs its members:** `POST api/groups/<id>/sync`, once per window shown (a page load, or a year
  or window changed in place, AOTY-130). It's
  **public and on in prod** (it's syncs, not edits), so it branches out in `_group_dispatch` before the
  session check. Each member goes through `request_sync` (`lean=True`: no status re-read, so 25
  members fit the api's 30 s). This is also how members who never visit stay fresh (AOTY-60).
- **Group cooldown** `group_sync_cooldown_seconds` (SSM, 1 h): the meta's `sync_requested_at`,
  claimed with a conditional update. It's given back only when nobody was queued because every send
  failed, and only if it's still this visit's claim. A partial failure keeps it.
- `pause_syncs`: 200 `paused`, nothing written. Skipped members: `not_found`, `private`,
  `block_group_adds`.
- **The per-user cooldown is the real abuse guard:** anyone can POST any (guessable) slug.
- **Coalescing:** a group build stamps `chart_read_at` (ms) when it starts reading stores. A member's
  build skips the group when `chart_read_at >= (sync_finished_at + 1) * 1000`. `sync_finished_at` is
  whole seconds, so a read in the same second rebuilds. Sync saves the store before
  `sync_finished_at`. `rename` doesn't copy `chart_read_at`.
- The page re-reads quietly while `GET api/groups/<id>`'s `syncing` > 0 (`group.syncWatch`: 90 s
  grace, 15 min cap). No banner: `member_state` keeps re-syncing members ready.
- Preview: any seeded group's first load re-syncs it for 45 s; a reload is the cooldown;
  `paused-crew` is `pause_syncs`.

## Opting out (AOTY-49, 2026-11-27)

- User decisions:
  - **Blocking stops future adds only.** The person stays in their current groups; "your groups"
    has a separate **"leave all"**.
  - **"leave" shows only for groups someone else owns.** Owned groups stay in the owned list; an
    owner can still take themselves out on the group page.
- **Leaving is `DELETE api/groups/<id>/members/<own name>`**, not the ticket's `members/me`: `me` is
  a valid Last.fm name, so `members/me` would collide with an owner removing the user "me".
  `groups_store.remove_member` drops the owner check only when the caller removes themselves; same
  transaction, so the count and `chart_requested_at` stay in one place and the chart rebuilds.
- **`GET api/me/memberships`** = `{groups: [{id, name, owner}], block_group_adds}`. `by_member` is
  keys only, so the metas come from a BatchGetItem (the api's one on the groups table). Groups the
  caller owns are left out. The GSI is eventually consistent: a meta that's gone is dropped, and
  the page keeps its own list after a leave rather than re-fetching at once.
- **`PUT api/me/settings {block_group_adds: bool}`**, behind `group_writes` like every write. On, it
  **creates the users row** if there's none (unlike the theme write): a signed-in name is a real
  Last.fm user, and with no `last_synced_at` its first sync still counts as new. Off is a
  conditional REMOVE, so it never makes a bare row.
- **The refusal stays `member_add`'s neutral 409 `cannot_add`**, checked before `check_new_user`. A
  blocked person always has a row, so there's no `user.getInfo` either way. Accepted residual: only
  an opt-out produces `cannot_add`, so a persistent owner could infer the person signed in once.
- A member who blocks but stays in a group is still skipped by its visit syncs (AOTY-55's
  `blocked`), so their plays there wait for their own page visit.
- Analytics: `group_leave`, `group_leave_all`, `block_adds` (`on` "1"/"0"), never which group.
- Preview: sign in as alice; "your groups" lists bobs-crew and carols-club. After she blocks, sign
  in as bob (`api/auth/start?as=bob`) and add alice.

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
  behaviour; kamp-site now has a test for it). The bare `user/<name>` keeps the default year's og.html.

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
- **Fetches follow the route:** chart.json at `data/users/<u>/<year>[/all]/`; the default listened chart
  falls back to the legacy path on a 404 (charts built before AOTY-119). `status?year=&all=1`, POST sync
  `{year, all}`.
- **Every chart fetch goes through `web/src/pageload.js`'s loader**, which drops an answer from an older load,
  so a stale year never paints (AOTY-52's lesson); `test_build_shell` checks app.js uses it. Years change
  in place since AOTY-130 (below).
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

## Group charts for any year and window (AOTY-122, 2026-12-18)

- **A group chart is (release year X, window)**, built by `group_core` unchanged from each ready member's
  store for X, or (since release) their stores from `max(X, registered_year)` to now merged per member
  (`chart_core.merge_stores`, then dropped). A member is ready for a window once every listening year of it
  has synced once (`_window_state`); a gone or hidden account is unavailable whatever the year.
- **Paths:** `data/groups/<slug>/<X>[/all]/chart.json` + og.html/og.png (`og.group_page(per_year=True)`
  for the canonical URL; card `validKey` takes group years). The default listened chart is also written at
  the legacy `data/groups/<slug>/chart.json` (+og), one card for both, and keeps the meta's own
  `chart_built_at`/`chart_read_at`.
- **The index is on the meta**, `charts`: a JSON string of `{year, all, built_at, read_at, stale?}` (the
  chart role updates the meta already and can't write the store bucket's `groups/`). `built_at` is the
  `chart_requested_at` read before the build, as AOTY-48's.
- **Events:** `{"group", "chart": {year, all}}` builds one; `{"group", "rebuild": "all"}` (rename, member
  add/remove/leave, `rebuild_charts`, a member's pending rebuild) builds the default chart and every indexed
  one; a member's sync of Y rebuilds the default chart if it reads Y, every indexed chart that reads Y, and
  stale ones, while 60 s remain (the rest marked `stale`). Delete takes the api's chart list and removes
  every candidate year from the earliest listed (or the default) to now, both windows, three files each,
  plus the legacy path. Restyle reaches the legacy path and every indexed chart in one run.
- **Group visits per window:** `POST api/groups/<id>/sync {year, all}` syncs each member's listening years
  for the window with `chart: {year, all, origin: "group"}`: sync's track check covers a since-release year,
  and the chart builder rebuilds only the member's existing charts, **never making a user chart they didn't
  ask for**. Dedup tag `g<year>[a]`. A visit stops starting members after `GROUP_VISIT_BUDGET_S` (20 s,
  `deferred`): a 25-member visit to 2004/all is 575 messages, about 11-23 s of DynamoDB and SQS calls.
- **The claim bound** (user decision 2026-12-18): a group claims at most **3 windows an hour, at least 20
  minutes apart** (`common/groups.WINDOWS_PER_HOUR`, `CLAIM_SPACING_S`), each window with its own
  cooldown (`sync_requested_at[_<X>][a]`, 2026 listened keeping the old name). On the meta: `claims` (a
  comma-separated string of the last hour's times) and `last_claim_at`; a claim is one write conditioned
  on `last_claim_at` as read, so a racing visit reads as a cooldown. A release (every send failed) restores
  all three. AOTY-123 may turn the constants into SSM knobs.
- `GET api/groups/<id>?year=&all=` answers ready/syncing for that window. It reads each member's fields for every year
  the window can read, plus `registered_year` (AOTY-137: it read only the default year's, so any other
  window counted nobody ready). Past `PROJECT_MAX_YEARS` (8) it reads whole rows. The api tests' fake
  honours projections now, and rejects a path named twice.
- **A visit creates a window the group hasn't got** (AOTY-136, 2026-12-19). Members' syncs only rebuild
  windows already in the meta's `charts`, so before this a new window was never built (staging: a group's
  2025 page said "making" for good).
  - `group_sync` reads `charts` (`common/groups.chart_windows`, shared with the builder). For an unindexed
    window it sends `{"group", "chart": {year, all}, "create": true}`, whatever the claim says: the
    claim's 20-minute spacing refuses the second window a visitor picks.
  - Never for the default listened window (every member's sync builds it). The current year's `all` is
    normalised to listened before the claim and the create. At most one create a minute per group
    (`window_create_at`, `groups_store.CLAIM_CREATE`). Nothing under `pause_syncs`.
  - The builder skips a create for an indexed window, and the event has no `requested_at`: a create's
    `built_at` is the meta's `chart_requested_at`, as for any build.
  - The visit answers `creating`; the page re-reads while there's no chart (`group.createWatch`: 5 s
    backing off to 60 s, 15 minutes). Rename copies `charts` with only
  `(year, all)` kept, then rebuilds every year on the new slug.
- **Page:** group routes keep `<year>[/all]`; the chart is fetched per window, the default listened chart
  falling back to the legacy path; the year button, picker ("ranked by the group's plays") and window
  switch show on group pages; a rename keeps the year in the address. kampstats templates `group/<slug>/<year>/all`.
- **Positive control:** `tests/test_chart_handler.py` builds a group's 2020/all chart and a member's own
  2020/all chart from the same stores and keeps `web/test/fixtures/group_since_release.json` equal
  (`AOTY_REGEN=1` rewrites it); `web/test/group.test.mjs` checks `group.js`'s member re-rank of it equals
  the member's own order.
- Preview: `serve_shell.py`, `group/full-house/2020[/all]`; visits follow the claim rule.

## Charts for any year and window (AOTY-119, 2026-12-18)

- **A user chart is (release year X, window).** Listened: the store for X. Since release (`all`):
  the stores from `max(X, registered_year)` to now, summed (`chart_core.merge_stores`). Candidates
  are albums dated X either way; the ranking rules are unchanged.
- **Paths:** `data/users/<u>/<X>[/all]/chart.json`, with og.html and og.png beside each.
  - The default year's listened chart is **also** written at the legacy `data/users/<u>/chart.json`
    (+og), and its one card serves both og pages. Remove that once the page (AOTY-118) and kamp-site
    (AOTY-121) read the per-year paths; uptime still reads the legacy path until then.
  - chart.json gains `all`; a since-release chart carries `years` and, until each has synced once,
    `waiting_years` (with an empty ranking).
- **The index** `users/<u>/charts.json` (store bucket): `{year, all, built_at, read_at, pending,
  stale?, card_stale?}` per built chart. A pre-M4 row with no index counts as having 2026's listened
  chart. IAM: the chart role may write `users/*/charts.json` (`*` spans `/`).
- **Events.** Sync pokes after **every** year `{"username", "year": Y, "requested_at", "chart"}`
  (`chart` = the request's `{year, all}`, carried api → sync messages → poke). The builder builds the
  requested chart, then every indexed chart that reads Y (listened X == Y; all X ≤ Y). It never creates
  one nobody asked for. A POST that queues nothing (all in cooldown) sends
  `{"username", "chart", "create": true}`, which makes the chart only if it isn't indexed.
- **Skip rule per chart is read-time** (AOTY-55's): skip when the chart's `read_at >= (sync_finished_at
  of Y + 1) * 1000`. Groups follow the same rules since AOTY-122 (below).
- **Time (concurrency 1, 300 s):** the requested chart builds first with cover lookups; dependents use
  cached covers and build while 60 s remain; the rest are marked `stale`. A restyle reaches every chart
  and the legacy path and redraws cards while time remains (the rest `card_stale`). The pending pass
  finds users through the sparse GSI (AOTY-127, below) and rebuilds stale charts and ones whose pending
  keys now have items. A 22-year, 5,000-albums-a-year since-release build is ~1.6 s of CPU (fakes).
- **The pending GSI (AOTY-127, 2026-12-18).** The pass used to Scan the whole users table on every mb
  poke. Now `_save_index`, the only writer of `pending_charts`, also sets `pending_gsi = "1"` while
  it's > 0 and REMOVEs it at 0. The pass Queries the KEYS_ONLY GSI `pending`.
  - **The key must always be the string `"1"`:** a GSI key of another type fails the whole write.
  - `tests/test_chart_handler.py` reads `tables.tf` so the names can't drift from the handler's
    `PENDING_INDEX` / `PENDING_KEY`.
  - **The transition migrates itself** (`_migrate_pending`): the first pass in an env with no
    `meta/pending_gsi.json` Scans once with the old filter, marks each row with a conditional SET
    (still pending only), then writes the marker. Prod had only legacy `chart_pending` rows, because
    AOTY-119 wasn't released yet, so a manual backfill would have been a release step to forget.
  - A row the migration marks that has nothing waiting heals at once: the same pass's `_save_index`
    removes the mark.
  - The chart role keeps `dynamodb:Scan` for the migration and for rollbacks; removing it is a
    follow-up.
- **Covers are cached per user** (`users/<u>/chart_covers.json`), seeded once from the per-year file.
- **Track counts for since-release charts:** sync's track check also counts albums dated the request's
  release year (`tracks_only`, year = the album's), so later stores' hot albums get counted.
- **Status:** a single year's sync counts as charted; a window is `building` once every year is synced
  and the chart's `all_built_at_<X>` (row) is older than the last finish. Only the default listened
  chart removes the first-visit `preview`.
- `tools/chart_check.py --year X --all` sums the stores and compares with M0; `tools/rebuild_charts.py`
  rebuilds every indexed chart per user (`{"rebuild": "all"}`). Run it after deploy (ask before prod).

## Chart builder and user page (AOTY-21, 2026-11-22)

- User decisions: the route is **`<base>user/<name>`**, so bare `<base><x>` stays free for other
  pages. Since AOTY-63 a user page has **one ranking and no switch** (see "The live app's
  rankings").
- Ranking: By Play (`album`) = plays ÷ tracks, singles out by `is_single`, ties by plays then
  key. A strict top 100 (ties at the cutoff dropped).
  `tools/chart_check.py` checks a deployed chart against M0's code.
- Covers: the scrobbles' Last.fm image, else `album.getInfo`'s → its other sizes → Cover Art
  Archive `front-250` by `rg_mbid` → the artist-name tile (`common/covers.py`). Sync's harvest
  reads only the newest ~4,000 scrobbles on a first sync, so the builder looks up getInfo covers
  for shown albums with none (user decision 2026-11-22), at most 120 per build within 90 s,
  cached per user in `chart_covers.json` ("none" retried monthly, failures not cached). CAA has
  no art for many small Bandcamp-only releases, which Last.fm has.
- **Cover hosts vs the CSP** (found in sandbox, 2026-11-22: every cover showed as a tile):
  getRecentTracks serves covers from `lastfm-img.freetls.fastly.net`, but kamp.fm's CSP allows
  only `lastfm.freetls.fastly.net` (same paths), so `cover()` rewrites the host. CAA redirects
  `coverartarchive.org` → `archive.org` → `iaNNN.us.archive.org`, and browsers check `img-src`
  on every hop, so the CSP lists the bare `archive.org` as well as `*.archive.org` (kamp-site
  PR #22). A new image source means checking every redirect hop against the CSP.
- `display_name` (Last.fm's casing) is fetched by sync with `user.getInfo` at most every 30
  days and used only if it lowercases to the username. The page rewrites the URL to it.
- Pending rebuilds: mb pokes `{"pending": true}`. The builder rebuilds a user only when one of
  the keys in their `chart_pending.json` now has an item, so an album the lane never answers
  doesn't loop. Index re-checks that change an album already on a chart show up at the next sync.
- Sandbox has no kamp.fm path: test the Lambda half there (chart.json lands in its site bucket),
  and the page with `tools/serve_shell.py`.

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

## Link previews (AOTY-85, 2026-11-27)

- User decisions: a **bot-only tag page**, not pre-rendered shells or Lambda@Edge. **og:image is
  the #1's cover**, not a rendered card.
- **The chart builder writes `og.html` beside every chart.json** (`lambdas/chart/og.py`, pure).
  - It's on every build, the empty first one included, so a known user's link never meets a 403.
  - It's `text/html; charset=utf-8` with `max-age=300`.
  - A failed write is logged and counted (`og_failed`), never the build's failure.
  - A group's delete removes it. Restyles don't touch it: it carries no theme.
- **kamp-site's shell function routes it.** A request whose user-agent matches its preview-bot
  list (Discord, iMessage's `facebookexternalhit … Twitterbot`, Slack, …), on `<base>user/<name>`
  or `<base>group/<slug>`, is rewritten to that og.html, the name lowercased and validated first.
  - People get the SPA as before.
  - The cache key is the rewritten URI, so bots and people never share a cached object.
- **What the page says:**
  - The title is `share.shareTitle`'s: "alice's albums of the year 2026", or "Full House ·
    albums of the year 2026". The product name is `common/config.NAME`, which
    `test_build_shell` keeps equal to the shell's.
  - The description is "#1 so far: <album> by <artist>". Before anything ranks, it says what the
    chart is. **Never a progress word:** platforms cache an embed for days.
  - `og:url` is always canonical (`PUBLIC_ORIGIN` + `BASE_PATH` + the display name).
  - `og:image` appears only for an https cover. Every value is HTML-escaped: group names are
    user-written.
- **The shell carries generic tags**: the intro's preview, and the fallback for a bot the list
  misses. There's no default image yet, so a cover-less #1 gets a text-only card.
- Rollout: the toy first (harmless alone), then `tools/rebuild_charts.py` per env (ask before
  prod), then kamp-site. Sandbox has no kamp.fm path: check on staging with real Discord and
  iMessage clients.
- **Discord caches an embed, or the lack of one, per exact URL (case-sensitive).** A link pasted
  before its og.html existed (a 403) stays preview-less until that cache expires. Test a fix with a
  throwaway query (`?x=1`): kamp.fm ignores it, Discord treats it as new (found on staging,
  2026-11-27).

## Default preview image (AOTY-90, 2026-11-30)

- **`web/src/og-default.png`**, 1200x630, from the Brand Guardian's layout. It's drawn by
  `tools/make_og_default.mjs` with the card Lambda's `@napi-rs/canvas` and fonts.
  - The generator is manual only, never CI: canvas output varies by version and platform.
  - The layout:
    - kamp's mark and "a kamp toy", share-card size, top-left: an endorsement.
    - "albums of the year" (the product name; year-free since AOTY-116, so no January redraw).
    - "your year / in records" (AOTY-113), the second line coral→gold.
    - A poster-coloured record off the right edge, never kamp's rim or label colours. Its label is
      bare (it printed the year until AOTY-116).
- **Where it shows:**
  - The shell's generic tags (the intro, and bots kamp-site's list misses), as `summary_large_image`.
  - og.html, when there's no card and no https #1 cover. That's nothing ranked yet, or a cover-less #1
    the card Lambda didn't draw. **The order is card, then cover, then default.**
- **The name is content-hashed**, as every asset is: `common/config.OG_DEFAULT`
  (`og-default.<sha256[:12]>.png`). The chart builder can't see the shell build's hashes, so it's a
  constant, and `test_build_shell` fails until it matches the committed file. A changed image always
  gets a new URL (assets are immutable for a year). After re-running the generator, update the constant.
- **Only on kamp.fm** (`OG_DEFAULT_ORIGIN`): sandbox's `PUBLIC_ORIGIN` is its API endpoint, which
  serves no `assets/`, so sandbox's og.html stays text-only. `build_shell --origin` (default kamp.fm)
  makes the shell's URL absolute, which crawlers need.
- **deploy.yml uploads the shell's assets before the Lambda code** (`shell assets`), and `index.html`
  still last. An og.html written in between would name a missing image, and Discord caches the miss.
- Existing og.html files pick it up when they rebuild: run `tools/rebuild_charts.py` per env.

## Preview cards (AOTY-91, 2026-11-27)

- User decisions:
  - **A Node Lambda + @napi-rs/canvas** (`lambdas/card`), running the page's own `share.js`,
    `group.js`, `theme.js`, `sharecard.js` and `carddraw.js` unchanged, so a preview card is the
    share image a visitor would save and the two can't drift.
  - **The #1, landscape** (`top1_landscape`, 1200x630, AOTY-95) as `summary_large_image`. It was
    AOTY-91's 1080 square until X, Facebook and LinkedIn's crop to 1.91:1 cut its caption and link.
    - Discord and iMessage show 1.91:1 whole too, so it replaced the square rather than being drawn
      beside it: og:image carries one image.
    - The page never offers it as a share format (a "wide" shape is its own ticket).
    - The cover is on the left. The text sits in a column on the right (`col`), left-aligned.
    - The caption prefers one line and wraps to two (`prefer: 1`).
    - The names are anchored above the link (a slot's `bottom`), so a one-line title doesn't leave
      a hole.
    - The column options default to the old single column, so every other format's ops are
      unchanged (`top1_ops.json`).
    - Existing charts keep the square until they rebuild: run `tools/rebuild_charts.py` after the
      deploy.
  - **Latin fonts only**: a card whose text needs other glyphs isn't drawn, and og.html keeps
    AOTY-85's bare cover.
- **The chart builder calls card synchronously** after each build and restyle, passing the chart,
  then writes og.html once: with `og.png?v=<generated_at>` when the answer is `{ok, key}` for the
  key it asked for, else the bare cover.
  - One build at a time, so og.html and og.png never race.
  - "empty" (nothing ranks) and "glyphs" are by design. Anything else (an error, a timeout, a
    chart over the 5 MB payload, the placeholder's `{"ok": true}` with no key) counts in
    `card_failed` and never fails the build.
  - A restyle redraws the card in the new theme. A group's delete removes its og.png.
- **The page and the card share their inputs:** `share.previewSubject` (Everyone's view: a user's
  #1, a group's By Listener #1) and `share.cardTexts`, which the page's `cardInput` uses too.
  `drawOp` moved to `web/src/carddraw.js`. The printed link uses `SHORT_HOST`, set on prod's base
  alone, as `build_shell`'s rule.
- **Fonts** (`lambdas/card/fonts`, built by `tools/make_card_fonts.py` from Google Fonts and
  Liberation 2.1.5; OFL):
  - Static instances, because canvas may draw a variable font's default whatever the weight:
    Bricolage Grotesque 800 (opsz 56), Inter 500/600/700 (opsz 28), DM Sans 500 (opsz 28).
  - Liberation Sans Bold stands in for gabbie's Arial. **@napi-rs/canvas ignores a register alias**
    and files a font under its own name, so sharecard's Arial stack names "Liberation Sans" after
    Arial and Helvetica. Lambda has no system fonts at all.
  - `coverage.json` is the code points every text font has (514: Latin, Latin-1, Latin
    Extended-A, the usual punctuation). `tests/test_card_fonts.py` checks the names, weights,
    coverage and licences.
- **Packaging:** `card_zip` packs an `npm ci --os=linux --cpu=arm64 --libc=glibc` install
  (13.9 MB) and fails unless the canvas binary is exactly `canvas-linux-arm64-gnu`.
  - A source tree's `node_modules` (the card's test install) is never packed and never makes a
    build dirty.
  - CI and the deploy run Node 22. CI's node tests draw a real card (`web/test/card.test.mjs`)
    after `npm ci --prefix lambdas/card`.
- `@napi-rs/canvas` is pinned to 1.1.1 (released 2026-11-12). Bump it deliberately, with a
  sandbox render.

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

## Monitoring (AOTY-27, 2026-11-23)

- **One SNS topic for everything**, `kamp-aoty-alerts` in `infra/global/`: every env's alarms,
  the budget, and AOTY-37's stale-index alarms when they come. The email subscription is made by
  hand (`infra/README.md`, "Alerts"): the repo is public, so the address must never be in it.
- **Tiers:** prod `full` (about 18 alarms), staging `basic` (DLQs and uptime), sandbox `none`.
  The sandbox deploy role gets **no** alarm writes: any branch can use it.
- Free tier is 10 alarms for the whole account, so the rest is about $0.10/month each. A new
  alarm goes in prod only unless staging really needs it.
- **Thresholds come from measurements, not "any wait":**
  - The sync queue age limit is 4 h, because `max_queue_for_new` 500 at the load test's ~2.3
    syncs/min is a ~3.6 h line by design.
  - mb throughput counts misses as well as resolved albums, or the daily re-check pass would fire it.
  - The 503 threshold is 85%, because 45–61% is normal.
- **The DLQ alarms keep their state on missing data.** SQS stops publishing for an untouched queue
  after about 6 h, even with messages in it, and that would otherwise send a false "OK".
- **API 5xx is counted from the access log**, not API Gateway's 5xx metric. The api's own 503s
  (busy, paused) are deliberate. `status` is a string in the jsonencoded log, so the filter
  compares strings. The env is in the metric name (`ApiServerErrors-prod`), because a filter with a
  default value can't have dimensions.
- `LastfmErrors` is one EMF line per failed `Client.call`, after retries, leaving out 6 and 17
  (and, for `auth.getSession`, the token answers 4, 14 and 15: anyone can send the callback a
  made-up token, which would otherwise trip the alarm at will; 13, a bad signature, counts). It is
  printed only inside a Lambda (`AWS_LAMBDA_FUNCTION_NAME`).
- **Chart requests go through a FIFO queue** (AOTY-144, 2026-12-19), `kamp-aoty-<env>-chart.fifo`, all in one
  message group `charts`, via `common/chartq.send_chart` (sync, mb, api) or the aws CLI (the schedule,
  `rebuild_charts`, `beta_group`). FIFO delivers one at a time, so builds stay serial; reserved
  concurrency stays 1, so a straggling async invoke is throttled, never run alongside. Why: with async
  invokes every request arriving mid-run was throttled into growing back-off (staging: ~22-minute waits,
  966 throttles an hour, while the builder was a third busy).
  - **Every send has its own `MessageDeduplicationId`:** identical bodies are real requests (two restyles,
    a delete after a recreate, a pending poke after a processed one). The queue's content dedup exists for
    the Scheduler alone, which can't set an id.
  - Mapping: batch 1, no `scaling_config` (AWS refuses a `maximum_concurrency` above the function's
    reserved concurrency, and its floor is 2: the first staging deploy failed on it), `ReportBatchItemFailures`;
    visibility = the
    300 s timeout + 30; `maxReceiveCount` 2, then `chart-fifo-dlq.fifo` (`dlq-chart`). The handler takes
    `{"Records"}` (each body a request, returning exactly `{"batchItemFailures"}`) or a direct event.
  - Alarms: `chart-backlog` is the queue's `ApproximateAgeOfOldestMessage` > 30 min (replacing
    `chart-event-age` and `chart-events-dropped`). Nothing invokes the chart function directly
    (`tests/test_chartq.py`). Runbook: `infra/README.md`, "Chart queue".
- **Chart requests are never dropped silently** (AOTY-140, 2026-12-19). The chart invoke config's max
  event age is 6 hours (the maximum, was 1), with an `on_failure` destination, the SQS queue
  `kamp-aoty-<env>-chart-dlq`. The chart builder drains it at the end of each run (not restyle or delete
  runs), while time allows, up to `FAILED_PER_RUN` (5):
  - `EventAgeExceeded` records are replayed through the same dispatch, deduped by target, each deleted
    just before its replay (at most once);
  - `RetriesExhausted` records (a run that timed out or ran out of memory) are logged and dropped, never
    replayed: they'd kill the next run too;
  - pending passes aren't replayed (the 10-minute schedule runs one).
  - No new alarm: prod's `chart-events-dropped` (`AsyncEventsDropped`) fires on an expiry anyway. EMF plain
    fields `failed_replayed`, `failed_crashed`, `failed_skipped`. The invoke config `depends_on` the role
    policy: Lambda checks the role's SendMessage when the destination is written.
- **Lambda's `AsyncEventAge` is in milliseconds**, unlike SQS ages (seconds). The `chart-event-age`
  threshold was first written as 1800, meaning 1.8 s; it's 1,800,000 now (fixed in AOTY-41).

## Dashboard and metrics (AOTY-41, 2026-11-23)

- **One dashboard per env**, `kamp-aoty-<env>-dashboard` (`infra/modules/stack/dashboard.tf`). A
  precondition keeps it at **50 metrics or fewer**: the free tier is 3 dashboards of 50 metrics
  each. Hidden metrics that feed an expression count; expressions and Logs Insights widgets don't.
- **Every metric name costs about $0.30/month per env.** So the sync and api *outcomes* are plain
  EMF fields, not metrics, and the dashboard's Logs Insights tables break them down. New code
  emits through `common/emf.py`.
- **`LastfmCalls` is one metric that every function adds its own run's calls to.** `Client.calls`
  is a running total for the warm container, so always take a difference (snapshot before, subtract
  after, in a `finally`). The load-test fake emits `FakeLastfmCalls` per call, so the two never
  count the same call.
- The api counts a POST sync's outcome once, in the dispatcher, from the response
  (`api_core.sync_outcome`), so every return path is covered. Status polls aren't counted.
- API Gateway graphs are per stage. Per-route metrics would need detailed metrics, which are billed.
- **Visits (AOTY-64, 2026-11-27)** are counted from the API access log, because ad blockers drop
  gtag. Every page load, and every year or window changed in place (AOTY-130), POSTs its sync.
  - The user query only sums: never `stats by` the path, which would put usernames on the
    dashboard.
  - Group slugs show only for 2xx answers, so a made-up slug (a 404) never appears.
  - The query leaves out CD's smoke-test name, so keep the two in step.
  - Queries in HCL strings need `\\/` for a regex slash; HCL refuses `\/`. Check a new one by
    rendering it (a scratch config with the same `join`) and running it with
    `aws logs start-query`.
- `IndexDumpAgeHours` is left out, not 0, when the dump's age is unknown (0 read as "fresh").
- **The budget is account-wide**, because kamp-site shares the account and a cost allocation tag
  only counts from the day it was activated.
- **A sync that runs out of time continues in a fresh message** (AOTY-46, `sync/handler._continue`):
  same FIFO group, a unique dedup id, `continuation` counted in the body. Re-receiving the same
  message counted every continuation toward `maxReceiveCount` 5, so a long first sync reached the
  DLQ without failing. It still re-receives (and the DLQ bounds it) when a run made no progress,
  after 20 continuations, or when the send fails.

## Page — design decisions

- Dark "poster" aesthetic; fonts Bricolage Grotesque (display) + Inter. Tokens on `:root` (`--bg`, `--panel`, `--accent` #ff6b4a, `--accent-2` #ffc24b).
- **Poster view**: #1 as a hero (big cover, blurred-cover backdrop, "#1" gradient crown), #2–#10 as a 3-col card grid, #11–#100 as a compact 5-col tile grid (no listener dots there — too small).
- **List view**: all 100 as horizontal cards, #1 with a gold outline. Toggle is a pill switch in the header; choice persisted in `localStorage` (`aoty-view`), wrapped in try/catch because storage can be blocked on `file://`.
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

## Infrastructure (AOTY-14, 2026-11-21)

Details are in `infra/README.md`. Things to keep in mind when changing it:

- **Never give the PR plan role broad reads.** The repo is public, any same-repo PR can use the
  role, and kamp-site's state (`site/` in the same bucket) holds the kamp deploy user's secret key.
- **A blanket `kms:Decrypt` deny hides Lambda environment variables** from `GetFunction` and makes
  a permanent diff. Deny decryption through SSM only.
- **Assumed-role sessions outlive a trust change.** The CLI caches them for up to 1 h, so to test
  that a trust was removed, use a fresh `aws sts assume-role`.
- **The Lambda concurrency quota is 1,000** (raised from 10 on 2026-11-22), so reserved
  concurrency works now.
- **Sandbox (AOTY-33) is the one deploy role any branch can get.** Its denies (nothing public,
  no account-wide log policies, no CloudFront) are the real guard; the workflow isn't, because a
  branch can edit it. Its first apply is the admin's, because only the admin can create bucket
  policies and public access blocks. HTTP APIs are scoped by `Environment` tag in every env, and
  tag writes check both `aws:RequestTag` and `aws:ResourceTag`.
- The deploy roles only allow what's in use. New resource types mean editing
  `global/ci_roles.tf` and having the admin apply `global` first.
- **Creating a tagged resource also needs its tag permission.** The provider's `default_tags`
  are sent with the create call, and AWS authorizes them as a separate `TagResource` (for
  Lambda, `lambda:TagResource` on the new ARN). The sync event source mapping failed its first
  deploy on this (AOTY-18). Grant the tag actions with any new resource type.
- Testing role policies from the laptop uses `admin_assume_principal`. Turn it off afterwards.
- **Service-linked roles live in `global/`** (`service_linked_roles.tf`). A deploy role can't
  create them, and AWS doesn't say so plainly. The first sandbox deploy of the ECS index cluster
  (AOTY-20) failed with "Unable to assume the service linked role", because the account had never
  used ECS. A new AWS service may need one too.
- **This repo uses GitHub's immutable OIDC subject claims:**
  `repo:eightyeighteyes@6600722/aoty-chart-toy@1466126436:...`, not
  `repo:eightyeighteyes/aoty-chart-toy:...`. A trust policy with the bare names gives "Not
  authorized to perform sts:AssumeRoleWithWebIdentity" (AOTY-16). The prefix is
  `github_sub_prefix` in `infra/global/variables.tf`.
- **Required checks need a job that always reports.** Don't add `paths:` filters to `ci.yml`;
  skip inside a job with `if:` instead, because a skipped job counts as passed.
- **GitHub runs no workflows for PRs, tags or releases made with `GITHUB_TOKEN`.** That's why
  release-please uses the GitHub App token (`RELEASE_APP_CLIENT_ID` / `RELEASE_APP_PRIVATE_KEY`).
  `workflow_dispatch` is the one event `GITHUB_TOKEN` can trigger.
- **`workflow_run`, tag-push and `workflow_dispatch` workflows only run from files on `main`.** A
  change to `cd.yml` or `deploy.yml` is really tested only after merge. actionlint in CI catches
  typos first.
- **The `production` environment only accepts `v*` tags**, so a prod deploy must run on the tag
  ref (`deploy.yml` on tag push), never from a job on `main`.
- **Infra changes that AWS validates only at apply time get a sandbox deploy before merging**: event
  source mappings, reserved or maximum concurrency, invoke configs and destinations, new resource
  types.
  - CI's `terraform validate` and the PR's plan can't catch them. AOTY-144's first merge (#136) failed
    staging's CD with `MaximumConcurrency: 2 is greater than Function Reserved Concurrency: 1`, and
    staging's chart queue had no consumer for about 20 minutes until #137.
  - The command is `gh workflow run deploy.yml --ref <branch> -f environment=sandbox -f
    skip_terraform=false`. It needs a reviewer, so it's the user's step: a factory PR lists it in its
    Manual Test Plan and isn't merged until it's done.
  - An AWS rule a review asserts or denies isn't proof; sandbox is.

## Open items

- **Hosting:** the prototype page is on Netlify (shared with the server). The real app will
  live at **kamp.fm/toys/aoty/** (the user's domain), so build for that base path.
- **Privacy (done 2026-11-20):** `LASTFM_USERS` and `MB_CONTACT` live in `.env`. The generated
  CSV and `site/` contain usernames + per-member play counts, and `.scratch/` has Discord names,
  so all three are git-ignored. All of `data/` (caches included) is ignored too: it's build-level
  state, and production will likely cache differently (user decision 2026-11-20). Keep
  usernames out of code comments and docs (use `alice`/`bob`).
- Release years verified: Star Moles "Highway to Hell" is a genuine 2026 Star Moles release, not
  the AC/DC album (user, 2026-11-21). Don't re-flag it.
- AOTY-1 (M0) is prototype work only; AOTY-10 (full cold MusicBrainz run) is its last open task.
  M1 (AOTY-2) is the first production milestone: all deployment / architecture stories go there.

## Working with this user

- The user does all visual verification of the page — don't launch a browser to check it; regenerate and tell them what to look at.
- Their shell hook blocks compound Bash (`&&`, `;`, `cd X && …`, heredocs): issue single commands, use absolute paths, use Read/Edit tools for files.
- When a visual bug is reported with a screenshot, sample the pixels (PIL) before theorizing — it took one command to tell a compositor seam from a CSS colour bug.
- Commit only when asked.

# aoty-chart

A one-off-turned-small-project: rank the albums **released in a target year** that a
Discord server's members listened to most, using their Last.fm scrobbles, and render
the result as a shareable web page.

Work is tracked in Jira project **AOTY** (eightyeighteyes.atlassian.net).

Remote: GitHub `eightyeighteyes/aoty-chart-toy`. Commits use Conventional Commits (releases will be cut from history).

## Layout

The code tells you what each file is; these are the things it doesn't:

- **Module docstrings are the contracts.** Each Lambda's `*_core.py` is pure and `handler.py` does the I/O
  behind an injectable `Deps`. The store, chart.json and users-row formats live in their docstrings.
  Shared Lambda code is `lambdas/common/` (imported as `common.*`); runtime deps are standard library only.
- **`data/` is git-ignored build state.** `data/mb_release_year_cache.json` is precious: ~13 min to rebuild
  from empty (`mb_track_count_cache.json` ~2 min).
- **One MusicBrainz client at a time.** `tools/mb_cold_run.py`, `mb_index_crawl.py`, `mb_parity.py`,
  `record_mb_fixtures.py` and `aoty.py` each run alone, never beside another or a busy deployed lane.
  `mb_cold_run` never touches the real caches (path assert + checksum).
- **Spike and check tools label members `m01`…, never usernames** (`lastfm_spike`, `history_spike`,
  `sync_check`; `rebuild_charts` prints hashes). `sync_check --dotenv` points a worktree at the main `.env`.
- **Tools that write to an env ask before prod**: `tools/rebuild_charts.py` (run after any ranking-rule
  deploy), `tools/prewarm.py` (weekly as the year fills), `scripts/sandbox_reset.py` (dry run unless `--yes`,
  sandbox names only). These and `chart_check`, `load_test` need admin credentials.
- **Never add a `build.json` to the source**: `scripts/package_lambdas.py` stamps one into each zip
  (`-dirty` for uncommitted files) and rejects a source copy. `/api/health` and CD's smoke test read it.
- **`docs/architecture.md`** (Mermaid, built vs planned) is kept current when a story adds a component.
- **release-please owns** `version.txt`, `CHANGELOG.md` and its manifest: never edit them by hand.
- CI (`ci.yml`): `lint`, `test`, `terraform`, `terraform-plan`, all required on `main`. CD and sandbox deploys:
  `infra/README.md`, "Deploys and releases". The smoke test invokes the card Lambda with
  `web/test/fixtures/card_smoke.json` and expects `reason: "empty"` (proves the zip loads, not that it draws).
- `tests/conftest.py` blanks the `.env` keys before `aoty` is imported. ruff: 2-space indent, 110 columns.
- kamp.fm's CSP allows no inline script or handlers: keep page code in `web/src/*.js` with
  `addEventListener`. `scripts/build_shell.py` fails on inline script; `tools/serve_shell.py` previews the
  shell with kamp.fm's routing and CSP (`--sample alice`, `--proxy sandbox|staging|prod`).
- Groups are addressed by a readable slug, not a random id (user decision 2026-11-23: guessable is fine,
  it's public Last.fm data).

## Where the rest of the notes live

Story notes are split by folder and load when you work with files there:

| File | Covers |
|------|--------|
| `web/CLAUDE.md` | the page: intro, first visit, themes, backgrounds, year picker, sharing and share images, analytics, design |
| `lambdas/CLAUDE.md` | the Lambdas: release index, sync, MusicBrainz lane, guardrails, sign-in, groups, charts, link previews, preview cards (also `jobs/index/`) |
| `infra/CLAUDE.md` | monitoring, alarms, dashboard and metrics |
| `tools/CLAUDE.md` | spike results (AOTY-11, AOTY-13, AOTY-115) |

**Put a new story's notes in the file for the folder it changes**, not here. This file keeps only what
applies everywhere.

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
- **Every chart has a year in its path** (`<id>/<year>[/all]/chart.json`, AOTY-119/122). The yearless
  chart.json is gone (AOTY-126) and so are the yearless og.html and og.png (AOTY-173): kamp-site's
  bare-path bot rewrite reads the default year's og.html. `tools/delete_legacy_charts.py [--og]` tidies
  the old files.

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

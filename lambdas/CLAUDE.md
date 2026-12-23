# lambdas/: the backend

Notes for the Lambdas, `lambdas/common/` and the `jobs/index/` tasks. Cross-cutting rules (years, rankings, usernames, MusicBrainz) are in the root `CLAUDE.md`.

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
- **Past years' syncs have their own queue since AOTY-164** ("History sync queue", below).
- `tools/sync_check.py --year 2019 --year-range` checks the new path: the heaviest member's 2019 was
  16 calls, 25,635 plays = 25,635 counted scrobbles (2026-12-18). The tool now counts scrobbles to the
  year's end, not to now.

## History sync queue (AOTY-164, 2026-12-22)

AOTY-123 part B (part A, AOTY-163, is the history knobs). SQS FIFO has no priority, so a 25-member
since-release visit (575 messages, ~15-30 min with 2 workers) held up every new current-year user.
- **Routing (`common/syncq`):** the default and current years go to `sync.fifo`, every other year to
  `sync-history.fifo` (`SYNC_HISTORY_QUEUE_URL`). It's part A's `history_years` rule without its
  registration clip. Kept out of `config.py` so it couldn't conflict with part A's additions there.
  **Unset URL = everything to the main queue**, so code deployed before the apply works as before.
- **api:** `_request_year` sends to the year's queue. **History takes no ticket**: `queue_ticket` and the
  guard's `queue` counters are the main queue's place in line, and a past year's status shows no
  position. `_queue_depth(deps, url)` is cached per queue. A past year's `_running` (a long wait vs a
  dead mark) and a new user's `max_queue_for_new` read the history queue's depth. The member-add busy
  check stays on the main queue (it queues the default year).
- **sync:** a record's queue comes from its `eventSourceARN`. Its continuation (AOTY-46) and its
  visibility changes go back there: a receipt handle is only good on its own queue. History records pace
  Last.fm at `HISTORY_MIN_INTERVAL` 1.0 s, which is put back after the record (warm containers serve both
  mappings). EMF plain fields `queue` (`sync` | `history`) and `queue_wait_s` (from `SentTimestamp`).
- **Two syncs per user at once** (FIFO groups are per queue). They write different years' fields;
  `display_name` and `registered_year` are written with the same values; `preview` and first-sync
  timing are the default year's only. **A history sync never uses `queue_ticket`.** Before this, it
  removed the ticket and added `started` while the user's main-queue sync was still waiting, moving the
  line early. Test: `test_a_history_sync_running_beside_the_users_first_sync_leaves_the_shared_fields_alone`
  (the 2026 sync runs inside the 2010 sync's Last.fm call; it fails on the code before).
- **Infra:** `history_concurrency` (2, valid 2-4); sync reserves `sync_concurrency + history_concurrency +
  1` (5). No new resource types and no `ci_roles.tf` change: the queue names match the deploy roles'
  `kamp-aoty-<env>-*`, and mapping creates are scoped by function ARN. The mapping's
  `maximum_concurrency` vs reserved is checked only at apply, so it needs a sandbox deploy before merge.
- **Load test:** `tools/load_test.py --baseline`, then `--history 20 --since 2004 --history-groups 1
  --probe 5` (infra/README.md, "Guardrails"). The fake registers `loadtest-h<YYYY>-…` in YYYY, and
  `loadtest-hx…` hits the row cap above 60 days (15 calls a year).
- **Harness** (the PR's scratchpad, not in the repo): the real api and sync handlers on an in-memory
  SQS (FIFO groups, oldest first, 2 workers a mapping, 1.3 s a Last.fm call), with 25 members asking for
  2004 since release (550 history messages). With two queues the probe's first sync finished at 88 s,
  backlog or not. Control, one queue: 118 s behind a 5-member backlog and 1,558 s behind 25.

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

- **Several clients per environment** (AOTY-154): the mb Lambda's reserved concurrency is `mb_concurrency` (prod 4).
  Each run is its own container with its own outbound IP and paces 1 req/s itself. A laptop tool (`tools/mb_parity.py`,
  `aoty.py`) is another client. Run laptop tools while the deployed lanes are idle.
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
      `GROUP_PENDING_MIN_S` (300 s) old, since a full group's since-release build is the costliest build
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
      Since AOTY-151 a settled year's unchanged sync rebuilds only the requested chart: re-dates reach it at
      every visit, and dependents and groups at their own next visit or the year's next changed sync.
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
    of `RunSeconds`, which the dashboard's albums/s divides live answers by (`mb-slow` until AOTY-171).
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
  - Its role has no `lambda:InvokeFunction` and its `Deps` no Lambda client (AOTY-167).
  - Don't set `RecursiveLoop: Allow`: it removes the guard.
  - The `*-recursion-dropped` alarms went with AOTY-171 (F1); AWS Health still notifies a drop.
  - sync's continuations (sync → SQS → sync, up to 20) are a chain too, and the pokes they send to
    mb and chart carry it.
- While a run goes, every other start is throttled and retried by Lambda until the 1 h max event
  age. Harmless: each one exits fast on empty queues. The empty check long-polls both queues. So a
  backlog's runs follow each other within about 5 minutes (retry backoff or the next tick).
- An empty run (most scheduled starts) leaves `RunSeconds` and `AlbumsPerSecond` out of its EMF.
  Otherwise its ~2 s of polling would drag down the dashboard's albums per second in a light hour.
- **The lane declares no metric** (AOTY-171; AOTY-170 had kept the six `mb-slow` and `mb-throttled` read,
  and those alarms went with F1). Every value (`MbRequests`, `RunSeconds`, `YearWasted`, `IndexErrors`,
  `MbDeadlineStops`, queue depths, ...) is a plain field under the same name. The chart line's one metric
  is `ChartFailures` (prod's `full` tier only); sync's, the api's lines and the index build's declare none
  (see `infra/CLAUDE.md`, "Monitoring" and "Dashboard and metrics").
- **Parity (`tools/mb_parity.py`, 2026-11-22 12:15 ET, laptop):** all 1,536 M0 cold-run candidates
  resolved with none failed. Years were the same for all 1,530 that M0's cache had. The other 6 were
  never looked up by M0; the new answers look right. Track counts and types were the same for all
  568 that M0 had. There were 812 requests, 433 of them 503s (53%), taking 17.2 min at 1.48
  albums/s, including track lookups.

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
  equal values let a stray direct invoke throttle the mapping into the DLQ. Since AOTY-164 it's
  `sync_concurrency + history_concurrency + 1`, one more than both mappings.
- Last.fm is also called by the chart builder (covers) and the mb lane (track counts), so
  `sync_concurrency` caps the sync worker's rate only. The fake is wired into all four functions.

## Group guardrails (AOTY-53, 2026-11-27)

Runbook: `infra/README.md`, "Guardrails" and "Alarms". User decisions:
- **New metric names only where an alarm needs one.** `AuthFailures` was the only new metric (a plain
  field since AOTY-171, when `auth-failures` went). Group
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
  inflate it. Every auth line carries it, 0 or 1, `api/me` included.
- **`chart-failures` alarms on `ChartFailures`**: `_guarded` catches each user or group build's
  exception, so the Lambda's own `Errors` never sees one.
- **The load test's owners are signed in with cookies minted locally** from sandbox's
  `session_key` (admin credentials, after `sb.guard`). No deployed code gained a fake sign-in.
  `--users 0 --groups 10 --members 50` (25 before AOTY-161); the report's coalescing comes from the
  chart line's fields. A Logs Insights alias must not equal the field it sums: Insights drops the
  column (AOTY-175 read 0 / 0 for builds and coalesced).
- New members from a group already went through the new-user checks (`check_new_user`,
  `max_queue_for_new`), and coalescing was AOTY-55's: this story only measures it.
- Preview: create a group named `too many…` or `paused group…`; add `adds-max1` or `paused-adds1`.

## History guardrails (AOTY-163, 2026-12-22)

Part A of AOTY-123. Runbook and knobs: `infra/README.md`, "Guardrails". User decisions: per IP 3 new
names an hour asking for a past year, per user 30 history years an hour, `pause_history` refuses a whole
window, no history-queue age alarm (its DLQ has `dlq-sync-history`, AOTY-164), the windows are constants (an hour), not knobs.
- **History** = any listening year but the default and current ones, not before the user's registration
  (`config.history_years`: those years are empty and free). **Hot years** = the default and current years
  plus the chart's own year (`config.hot_years`).
- **`pause_history`** (and a cold container, `Settings.history_paused`) is checked in `post_sync` after
  `parse_window`, before `check_new_user` (503 `history_paused`, no Last.fm call), and in `group_sync`
  after `pause_syncs`, before `_create_window` (200 `{reason: "history_paused"}`: no claim, no members, no
  window created).
- **Per IP:** a new name with a history request first counts against `new_history_per_ip_hour` (guard
  item `iphist#<hash>#<hour>`, 429 `too_many_new`), then the usual per-IP limit. A new user's
  registration is unknown then, so a pre-registration year counts here (rare: Last.fm started in 2002).
- **Per user:** `request_sync` → `_spend_history` before any year queues. The years that cost
  (`api_core.history_cost`: no `sync_finished_at`, not running) join this hour's string set
  `hist#<name tag>#<hour>`, read consistently; nothing new is free; a request that doesn't fit is refused
  whole (429 `history_limit`, `retry_after` to the hour's end). The ADD is conditioned on the size just
  read (`attribute_not_exists` when empty), retried 3 times on a race, then refused. Years are spent
  even if a later guard (`pause_syncs`, busy) stops the queueing: a retry of them is free.
  - Group visits hit it per member (word `history_limit`); the claim is kept, as for any refusal.
  - **An unknown registration counts from 2002** (`config.FIRST_SCROBBLE_YEAR`, user decision "option A"):
    a row without `registered_year` (older members) used to count back to the window's year, so 1989/all
    was 37 years and refused every hour until a sync filled it. Now it's 24 at most (2002 to last year),
    inside 30, as with `registered_year` known. Only `history_cost` uses it; `pause_history` and the per-IP
    check still treat any past year as history. The AOTY-158 replay runs at the default 30.
- **Routing:** sync's `_queue_for_mb(…, chart)` sends a store outside the hot years (a since-release
  window's in-between years) all to mb-cold, top included. `_queue_tracks` is unchanged: its tracks_only
  re-sends of those stores' top 150 still go hot, at most once per `REQUEUE_AFTER` (follow-up).
  `chart_core.hot_keys(…, years=)` skips the same stores, so `pending_top` (users and groups) doesn't wait
  on tops that went cold.
- **mb:** the plain EMF field `index_only` (answers no live year search made); `mb-slow` unchanged (it
  went with AOTY-171).
- EMF: the api's sync line gains `history` (0/1) and, on a limit, `wait_s`; outcomes `history_paused`,
  `history_limit`. A group visit's line has outcome `history_paused`.
- `guardrails.NAMES` is 12, read in chunks of 10; a failed chunk keeps all the last good settings.
  `tests/test_guardrails.py` checks `ssm.tf`'s `guardrail_names` equals `NAMES` (it's the IAM grant).
- Replay: `tests/test_history_routing_e2e.py` (control: the pre-change sync handler sends the in-between
  year's top to mb-hot). Preview: `serve_shell.py`, `user/history-paused1/1994`, `user/history-max1/1994`,
  `group/old-years/2020`.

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
  meta (`member_count < MAX_MEMBERS`, 50 since AOTY-161, owner check). Cancellation reasons (with
  `ALL_OLD`) say which condition failed; `TransactionConflict` is retried.
- **Renaming moves the slug** (user decision 2026-11-24): the old URL then 404s, and its chart is
  deleted. The meta's theme moves with it, guarded by `theme_set_at` (AOTY-76, "User themes"). Two
  transactions since AOTY-161 (below, "Group cap 50"): the move, then the old member items' deletes.
- **Chart deletes go through the chart Lambda** (`{"group", "deleted": true}`), not the api, so the
  Lambda's single concurrency orders them after any build in flight; a delete on a slug that's a
  group again by then rebuilds it instead.
- **`chart_built_at` is the `chart_requested_at` read before the build**, not its end time;
  otherwise a member change made during a 50-member build would be skipped.
- **Member adds reuse POST sync**, split into `check_new_user` (the new-user pause, the per-IP
  limit, `user.getInfo`) and `request_sync` (cooldown, `pause_syncs`, busy, queue). A new member is
  refused before anything is written while new users are paused or the queue is busy. A failed SQS
  send keeps the member (`sync: not_queued`): undoing it would be a second write that can fail too.
- `block_group_adds` on the users row is read here (409 `cannot_add`, neutral); AOTY-49 sets it.
- **`group_writes`** (Terraform) is the writes kill switch: on in every env since AOTY-62.
- **Migration:** the beta's S3 groups move with `tools/beta_group.py migrate` right after each
  env's deploy; until then their charts serve but don't rebuild.

## Group cap 50 (AOTY-161, 2026-12-23)

- **`common/groups.MAX_MEMBERS` is 50** (was 25), a constant like `NAME_MAX`, no SSM knob. The page's copy
  (`web/src/groupedit.js`) is kept equal by `tests/test_group_limits.py`. Sync, the chart builder and the mb
  lane hold no cap: they only have to cope with 50. `WINDOWS_PER_HOUR` stays 3 for every size.
- **Rename at 50 broke DynamoDB's 100-item transaction limit** (2 + 2n = 102). `groups_store.rename` is now
  two TransactWriteItems: (1) the new meta, the old meta's guarded delete and the members under the new
  key (2 + n), which is the move; (2) the old member items' deletes (n). Both authorize as PutItem and
  DeleteItem, which the api role already had: **no BatchWriteItem, no Terraform change**.
  - A failed step 2 is logged, not raised (the move stands). The leftovers have no meta: `load` 404s,
    `member_of` drops them, `is_member` now checks the meta too, and the chart builder's `_member_groups`
    lists the old slug but `_group_charts` stops at the missing meta (one wasted Query per member sync).
  - `create` Queries the slug first and deletes leftovers in its own transaction (at most 2 + 50 items: one
    Query per create), and a rename onto a slug with leftovers sweeps them first, under a ConditionCheck
    that the slug still has no meta. Otherwise the new group would inherit them.
  - The tests' fake (`FakeGroupsDDB`) now refuses a transaction over 100 items or touching an item twice,
    and any groups-table call outside the api role's grant, read from `functions.tf`. Positive control: the
    rename test fails on the one-transaction code with "TransactWriteItems of 102 items (max 100)".
- **Load test:** `--members 50` (its 50th add is the deployed cap's 409); `--history-members` (default 25,
  owner included, AOTY-164's group) for the history run, whose yardstick is `--baseline --users 70` at 50.
  The history report adds the visit's `deferred` count, the group builds and the chart Lambda's peak memory;
  since AOTY-174 also the visit's seconds, a verdict (queued == the group's size, <= 20 s) and the visited
  window's ready/waiting at the end. A client timeout is recorded (`timeout`), not fatal.
- Criterion 3's thresholds and results: the PR (slowest group build extrapolated from staging's real logs,
  peak chart memory under 80%, the visit's `deferred`, the probe verdict, the history queue drain). The
  sandbox run's visit deferred 25 of 50: AOTY-174, below.

## Group visits side by side (AOTY-174, 2026-12-23)

- **A visit syncs `GROUP_VISIT_WORKERS` (4) members at once** (`_visit_members` in `api/handler.py`): a
  `ThreadPoolExecutor`, submitted lazily in member order (the cover lookups' pattern, AOTY-153), with
  `GROUP_VISIT_BUDGET_S` (20 s) checked before each submit. Members in flight finish; the rest are
  `deferred`. Skipped members (`_skip_word`) are decided first, in the main thread, and take no slot.
  Leaving the pool joins every thread before the response.
- **Unchanged:** `request_sync`, `_request_year`, `_spend_history`, the guardrails, the claim and its
  release (only when nothing queued and a send failed). Each member's years run in order on one thread,
  so each FIFO group (`MessageGroupId` = the name, per queue) keeps its order; dedup ids are as before.
- **Why 4:** a FIFO queue without high throughput takes 300 SendMessage calls a second (`queues.tf` sets
  no `fifo_throughput_limit`); one worker sends ~30 a second (a conditional UpdateItem and a send per
  year), so 4 stay near 120. Don't raise it without rechecking that.
- **Not done:** SendMessageBatch (it removes ~20 of a member's ~48 calls, but the 23 conditional marks
  can't batch, and it would rework `_request_year`'s mark → send → restore: a follow-up ticket only if a
  measured run still defers); giving the claim back after a deferral (it would loosen AOTY-122's 3 windows
  an hour).
- **Is a visit short of CPU?** The visit's EMF line has plain fields `deferred`, `cpu_s`
  (`time.process_time()` over the request, every thread) and `memory_mb` (the context's, else
  `AWS_LAMBDA_FUNCTION_MEMORY_SIZE`). Lambda's CPU is in proportion to memory (1769 MB = 1 vCPU; 256 MB
  ~0.145, 512 MB ~0.29, 1024 MB ~0.58), so a process can't use more than `memory_mb / 1769` CPU-s a second.
  **CPU-bound when `cpu_s / seconds >= 0.8 x memory_mb / 1769`** (~0.46 at 1024 MB); below it the visit
  is waiting on DynamoDB and SQS, and more memory won't help.
- **The api has 1024 MB** (was 256; user decision 2026-12-23, a cost change on every api route): at
  256 MB's ~0.145 vCPU, botocore's own per-call work (serialize, sign, parse) may have been most of the
  serial visit's ~16 ms a call, and threads only overlap network waits. If a measured visit still defers
  and isn't CPU-bound by the rule above, the follow-up is SendMessageBatch, not more memory.
- Tests: `tests/test_api_groups.py` (a barrier two members' sends must meet; 50 members x 2 years at 20 ms
  a send within a 1.2 s budget; exactly 4 in flight; years in queue order). The fakes lock only their data
  (`FakeDDB.lock`, `FakeSQS.lock`): a test's delay hook goes outside, or it serializes the threads.

## Group visit sync (AOTY-55, also AOTY-60, 2026-11-24)

- **A group page's visit syncs its members:** `POST api/groups/<id>/sync`, once per window shown (a page load, or a year
  or window changed in place, AOTY-130). It's
  **public and on in prod** (it's syncs, not edits), so it branches out in `_group_dispatch` before the
  session check. Each member goes through `request_sync` (`lean=True`: no status re-read), four members at
  a time since AOTY-174, inside a 20 s budget of the api's 30 s. This is also how members who never visit
  stay fresh (AOTY-60).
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
  grace, 15 min cap). No banner: `groups.window_state` keeps re-syncing members ready (AOTY-160).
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

## Group charts for any year and window (AOTY-122, 2026-12-18)

- **A group chart is (release year X, window)**, built by `group_core` unchanged from each ready member's
  store for X, or (since release) their stores from `max(X, registered_year)` to now merged per member
  (`chart_core.merge_stores`, then dropped). A member is ready for a window once every listening year of it
  has finished a sync once (`groups.window_state`, AOTY-160, below); a gone or hidden account is unavailable.
- **Paths:** `data/groups/<slug>/<X>[/all]/chart.json` + og.html/og.png (`og.group_page(per_year=True)`
  for the canonical URL; card `validKey` takes group years). The default listened chart keeps the meta's
  own `chart_built_at`/`chart_read_at`. Nothing yearless is written (AOTY-126, AOTY-173, below).
- **The index is on the meta**, `charts`: a JSON string of `{year, all, built_at, read_at, stale?}` (the
  chart role updates the meta already and can't write the store bucket's `groups/`). `built_at` is the
  `chart_requested_at` read before the build, as AOTY-48's.
- **Events:** `{"group", "chart": {year, all}}` builds one; `{"group", "rebuild": "all"}` (rename, member
  add/remove/leave, `rebuild_charts`, a member's pending rebuild) builds the default chart and every indexed
  one; a member's sync of Y rebuilds the default chart if it reads Y, every indexed chart that reads Y, and
  stale ones, while 60 s remain (the rest marked `stale`). Delete takes the api's chart list and removes
  every candidate year from the earliest listed (or the default) to now, both windows, three files each,
  plus the legacy path's files. Restyle reaches every indexed chart (and the default one) in one run.
- **Group visits per window:** `POST api/groups/<id>/sync {year, all}` syncs each member's listening years
  for the window with `chart: {year, all, origin: "group"}`: sync's track check covers a since-release year,
  and the chart builder rebuilds only the member's existing charts, **never making a user chart they didn't
  ask for**. Dedup tag `g<year>[a]`. A visit stops starting members after `GROUP_VISIT_BUDGET_S` (20 s,
  `deferred`): a 25-member visit to 2004/all is 575 messages, about 11-23 s of DynamoDB and SQS calls; a
  50-member one (AOTY-161) is 1,150, and one at a time it deferred 25 in sandbox. Since AOTY-174 members run
  four at a time ("Group visits side by side", below), so all 50 should fit; the rest still wait for the
  window's next claim.
- **The claim bound** (user decision 2026-12-18): a group claims at most **3 windows an hour, at least 20
  minutes apart** (`common/groups.WINDOWS_PER_HOUR`, `CLAIM_SPACING_S`), each window with its own
  cooldown (`sync_requested_at[_<X>][a]`, 2026 listened keeping the old name). On the meta: `claims` (a
  comma-separated string of the last hour's times) and `last_claim_at`; a claim is one write conditioned
  on `last_claim_at` as read, so a racing visit reads as a cooldown. A release (every send failed) restores
  all three. AOTY-123 may turn the constants into SSM knobs.
  - **The spacing yields to a window with members to sync** (AOTY-158, 2026-12-22). Prod: a group claimed
    `1989` and five minutes later its visitor picked `1989/all`; the spacing refused the visit, nobody was
    queued, `syncing` stayed 0 and the page sat on "14 of 22 still loading" for good (the create path built
    the chart from the 8 members already in).
  - When the plain refusal is `spacing`, `group_sync` reads the rows (`_get_users`, whole rows, reused by
    the visit if it goes ahead) and waives the spacing if `_needs_sync`: a member the visit doesn't skip
    (`_skip_word`: not_found, private in the window's years, blocked) has a listening year of the window that hasn't synced
    (`groups.window_state` "waiting", the readiness `GET api/groups/<id>` counts). The **hourly cap and the
    window's own cooldown still hold**, so the bound is 3 windows an hour, no longer 3 spread 20 minutes
    apart; a window with everything in still waits out the spacing.
  - **A refusal says why and for how long:** `{"queued": 0, "reason": "cooldown", "why": "cooldown" |
    "spacing" | "hourly", "retry_after": <s>}`. `reason` is unchanged. `common/groups.claim_wait` is the
    pure rule: the seconds until *every* rule refusing now has passed (the hourly one when the first of
    the cap's claims leaves the hour), at least 1. A claim lost to a race has no rule to name: 60 s
    (`REFUSAL_RETRY_S`). `retry_after` is a lower bound, since another visit can take the slot first.
  - Replay: `tests/test_api_groups.py::test_the_stranded_window_of_2026_12_22_queues_its_members`
    (positive control: with the waive forced off it fails).
- `GET api/groups/<id>?year=&all=` answers ready/waiting/unavailable/syncing for that window. It reads each member's
  fields for every year the window can read, plus `registered_year` (AOTY-137: it read only the default year's, so any
  other window counted nobody ready). Past `PROJECT_MAX_YEARS` (8) it reads whole rows. The api tests' fake
  honours projections now, and rejects a path named twice.
- **One readiness rule (AOTY-160, 2026-12-22).** The page's banner said "14 of 22 still loading" (the api's
  `total - ready`) while its sub line said "10 of 18" (the chart's `waiting`): the api and the builder judged
  members differently. Now `common/groups.window_state(row, year, all, now)` is the only rule: `group_get`'s
  counts, `_needs_sync` (AOTY-158) and `build_group` call it.
  - It reads only what the api's projection has: each window listening year's `state` and `sync_finished_at`
    (`config.listening_years`, moved from `api_core`, which re-exports it). Unavailable: any of those years
    `not_found`/`private`. Ready: every one has finished a sync once. Waiting: otherwise. `last_synced_at` is
    never read (sync writes it with `sync_finished_at`; serve_shell's mid-sync rows have it alone).
  - **Behaviour change (decision 1): a member re-syncing a year with no chart of their own stays ready.** The
    api counted them as loading (`member_state`'s re-sync clause) where a since-release build ranked them.
  - **A hidden year outside the window no longer makes a member unavailable** there: the builder read every
    synced year's state, the api only the window's, and both now read the window's (the AOTY-122 "whatever
    the year" rule narrowed to what both sides can see).
  - **The visit's skip reads the same years (AOTY-166).** `_skip_word(row, year, all, now)` judges
    not_found/private by the window's listening years, the rule `window_state` calls unavailable, so a visit
    skips exactly the members the page counts unavailable; `blocked` (opted out of group adds) is its only
    extra. It used to read every synced year plus the default's, so a member hidden only outside the window
    was ready to the count yet skipped. Now that member is synced for this window (a lean sync that re-finds
    their state). Test: `test_a_visit_skips_the_members_the_status_calls_unavailable_for_the_window`.
  - **A ready member with no store for the window ranks with no plays (AOTY-168).** A sync that ended hidden
    (`not_found`/`private`) writes `sync_finished_at` and saves no store. Re-syncing, that year is ready to
    `window_state`, so `build_group` gives the member an empty store (`merge_stores([], year)`) rather
    than counting them waiting. The re-sync's build adds their plays. The api's projection has no "store
    present" signal, and `error_code` isn't one: a member hidden after a good sync keeps their store.
  - `GET api/groups/<id>` also answers `waiting` and `unavailable`; the page's "N of M" is waiting of
    ready + waiting (web/CLAUDE.md, "One loading count").
  - Replay: `tests/test_group_readiness.py` runs a 21-member load (queued, default year in, history in, a
    visit re-syncing the current year, settled) through both handlers for 2026, 2023/all and 2024; its
    positive control patches the old rules back and diverges (history and resync on 2023/all). A second
    case re-syncs finished, storeless years (one year, and every since-release year) and checks both agree.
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
- **Page:** group routes keep `<year>[/all]`; the chart is fetched per window (no legacy fallback since
  AOTY-126); the year button, picker ("ranked by the group's plays") and window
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
  - Nothing yearless: no legacy chart.json (AOTY-126), og.html or og.png (AOTY-173), below.
  - chart.json gains `all`; a since-release chart carries `years` and, until each has synced once,
    `waiting_years` (with an empty ranking).
- **The index** `users/<u>/charts.json` (store bucket): `{year, all, built_at, read_at, pending,
  stale?, card_stale?}` per built chart. A pre-M4 row with no index counts as having 2026's listened
  chart. IAM: the chart role may write `users/*/charts.json` (`*` spans `/`).
- **Events.** Sync pokes after **every** year `{"username", "year": Y, "requested_at", "chart"}`
  (`chart` = the request's `{year, all}`, carried api → sync messages → poke). The builder builds the
  requested chart, then every indexed chart that reads Y (listened X == Y; all X ≤ Y; not on an
  unchanged settled poke, AOTY-151). It never creates
  one nobody asked for. A POST that queues nothing (all in cooldown) sends
  `{"username", "chart", "create": true}`, which makes the chart only if it isn't indexed.
- **Skip rule per chart is read-time** (AOTY-55's): skip when the chart's `read_at >= (sync_finished_at
  of Y + 1) * 1000`. Groups follow the same rules since AOTY-122 (below).
- **An unchanged settled year builds only the requested chart (AOTY-151, 2026-12-20).** Staging: an
  all-settled 2002/all visit spent ~100 s of 163 s rebuilding every indexed chart and group chart that read
  each year, though no store had changed.
  - Sync's settled branch computes `changed`: a new store, an `error_code` before, no `sync_finished_at`
    yet, a `display_name` or `registered_year` this sync changed, or a track count newly seen by the
    track check (`_queue_tracks`'s `counted`). Sends and re-check marks don't count: they change the
    store's bookkeeping, not what a chart ranks. Unchanged, the poke carries `"unchanged": true`;
    `sync_finished_at` is written as always.
  - The builder then builds the requested chart by the usual rules (`lookups=True`, the read-time skip),
    and skips the other indexed charts and the group pass. No touch, no stale marking. A group visit's
    poke (`origin: "group"`) builds only the visited window, in each of the member's groups that has it;
    the members' pokes coalesce as before (AOTY-55), and a new window is the visit's create (AOTY-136).
  - Status: only the requested window is polled, and it's built. A dependent's window can read
    `building` for up to `BUILDING_MAX` if opened then; opening it syncs it as the requested chart.
  - The current year is never settled, so its poke still rebuilds everything (follow-up).
  - EMF plain fields: sync's `unchanged`, the chart line's `unchanged_pokes` and `dependents_skipped`.
- **Time (concurrency 1, 300 s):** the requested chart builds first with cover lookups (published once
  before them, AOTY-152; the pass is capped to the time left past 60 s); dependents use cached covers and
  build while 60 s remain; the rest are marked `stale`. A restyle reaches every chart and redraws cards
  while time remains (the rest `card_stale`; the default chart's card, whose page kamp-site's bare-path
  bots read, is always drawn). The pending pass
  finds users through the sparse GSI (AOTY-127, below) and rebuilds stale charts and ones whose pending
  keys now have items. A 22-year, 5,000-albums-a-year since-release build is ~1.6 s of CPU (fakes).
- **The pending GSI (AOTY-127, 2026-12-18).** The pass used to Scan the whole users table on every mb
  poke. Now `_save_index`, the only writer of `pending_charts`, also sets `pending_gsi = "1"` while
  it's > 0 and REMOVEs it at 0. The pass Queries the KEYS_ONLY GSI `pending`.
  - **The key must always be the string `"1"`:** a GSI key of another type fails the whole write.
  - `tests/test_chart_handler.py` reads `tables.tf` so the names can't drift from the handler's
    `PENDING_INDEX` / `PENDING_KEY`.
  - **The migration and the chart role's Scan are gone** (AOTY-131, 2026-12-22). `_migrate_pending` marked
    the rows pending before the GSI (one Scan, then `meta/pending_gsi.json`) in every env that had them;
    the role's `dynamodb:Scan` on the users table and its `meta/*` S3 grant went with it. A fresh env
    starts empty and needs no backfill; a row pending before the GSI and not rebuilt heals at its owner's
    next sync or build. The marker objects stay in the buckets, harmless. Rolling back to code from before
    AOTY-127 or AOTY-131's parent needs the Scan grant restored first.
- **Covers are cached per user** (`users/<u>/chart_covers.json`), seeded once from the per-year file.
- **Track counts for since-release charts:** sync's track check also counts albums dated the request's
  release year (`tracks_only`, year = the album's), so later stores' hot albums get counted.
- **Status:** a single year's sync counts as charted; a window is `building` once every year is synced
  and the chart's `all_built_at_<X>` (row) is older than the last finish. Only the default listened
  chart removes the first-visit `preview`.
- **A window's album totals are its own chart's (AOTY-146, 2026-12-22).** The window status copied its
  slowest year's whole status, so `albums` was that year's listened chart (hits = albums dated *that*
  year): a 2024/all page whose 2026 listened chart had nothing dated 2026 read "no 2024 albums here yet".
  - The builder writes `all_albums_<X>`, `all_pending_<X>`, `all_hits_<X>` beside `all_built_at_<X>` (first
    write only; the covers rewrite leaves them). `_window_status` passes them to `api_core.window_status`.
  - **Freshness gate:** reported only when `all_built_at_<X>` ≥ every window year's `finished_at` (every
    year finished). Otherwise, and on rows built before this (no migration), all null: the page's "late".
    A build that read part of the window would give a false "none". Not summed: each year's hits count
    albums dated that year.
  - `scrobbles` is summed across the years; `so_far` is dropped; `weeks` and `new_plays` stay the slowest
    year's. The page's `firstVisitEnd` is unchanged. Replay: `tests/test_window_totals.py` (control: the old
    window status says "none").
- `tools/chart_check.py --year X --all` sums the stores and compares with M0; `tools/rebuild_charts.py`
  rebuilds every indexed chart per user (`{"rebuild": "all"}`). Run it after deploy (ask before prod).

## Nothing yearless (AOTY-126, 2026-12-22; AOTY-173, 2026-12-23)

- **Nothing writes or reads `data/users/<u>/chart.json` or `data/groups/<slug>/chart.json` any more.** The
  page fetches only `<id>/<year>[/all]/chart.json`; restyles read the per-year charts; uptime reads the
  uptime user's default-year chart and, on a 403/404, the year before (after Feb 1 the new year has no
  chart until that user syncs; last year's is settled).
- **Nor the yearless og.html and og.png (AOTY-173).** kamp-site's bot rewrite of a bare `user/<name>` or
  `group/<slug>` (short links included) goes to the default year's `<year>/og.html` (kamp-site #32, which
  computes the default year per request: last year until Feb 1 UTC). The default chart's card is drawn at
  its own `<year>/og.png`, and restyles always redraw it.
  - A bare link's bot now gets the per-year page, so its `og:url` is `user/<Name>/<year>`, not the bare
    path.
  - After Feb 1 the bare path names the new year, which has no og.html until the user's (or group's) chart
    for it is built: a bot gets a 403 (no preview) until then. The yearless page kept showing last year's
    instead; that's the trade kamp-site #32 made.
- A group delete still removes any leftover yearless files (`delete_group_chart`'s `(None, False)` window).
  There's no user delete path.
- **`tools/delete_legacy_charts.py --env <env> [--og]`** (dry run unless `--yes`; prod asks for the env typed
  back) deletes leftover legacy chart.json files, and with `--og` the og.html and og.png. One whose `<default
  year>/chart.json` is missing is an **orphan**: reported (users by hash) and kept; run `rebuild_charts.py`
  first. Staging's dry run on 2026-12-22: 31 files, 0 orphans. Leftovers are harmless, so it's tidying, not
  a release step. Use `--og` in an env only once AOTY-173's release and kamp-site #32 are both there.
- `tests/test_chart_handler.py::test_no_yearless_key_of_any_kind_is_written_…` is the positive control
  (user and group builds and restyles; fails on the code before); `test_build_shell` guards the page's
  fetches.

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
- **Cover lookups run 3 at once (AOTY-153, 2026-12-20).** Serial, at ~0.55 s a call, a first
  since-release chart spent most of its time here.
  - `_look_up_covers` (`_cover_images` until AOTY-152) keeps at most `COVER_WORKERS` (3) in flight,
    submitting lazily in chart order and checking the deadline before each submit (lookups in flight
    finish). Only the main thread writes the cache and `totals`; a raising lookup is logged and not
    cached, as before.
  - `lastfm.Client` is thread-safe: `_pace` reserves the next slot under a lock and sleeps outside
    it (one thread paces as before); `calls` is counted under the lock.
  - The chart's client uses `COVER_MIN_INTERVAL` (0.2 s), a 5/s ceiling from this Lambda, since
    the default 0.5 s lock would cap 3 workers at serial speed. Sync (2 workers at 0.5 s) and the
    mb lane keep theirs, and all share one API key: sync overlapping a build can briefly top 5/s.
  - Expect ~2.5-3x on a heavy first chart, not 3x or more; staging measures it (`ChartSeconds`).
- **Publish before covers (AOTY-152, 2026-12-20, user decision: tiles first, then covers).** A first
  past-year or since-release chart used to paint only after the whole cover pass (up to 90 s) and a card
  render.
  - With lookups due, `build` writes chart.json first with the covers it has (cached, the CAA front, the
    artist-name tile) and `"covers_pending": true`, then the pending file and the users row (the
    `preview` REMOVE included: once, here), all before any `album_image` call. After the lookups it
    writes chart.json again with no flag, then only the built-at field
    (`chart_built_at[_Y]` or `all_built_at_X`). The second write always happens once the flag is set,
    even when nothing was found, so the flag always clears.
  - **The second write's stamp is `max(clock, first + 1)`**, for `generated_at` and the row alike: the
    page refetches when the stamp passes its chart's `generated_at` (whole seconds). The index entry's
    `built_at` follows.
  - **The row goes before the preview**, so the first paint never waits on the card Lambda.
  - **One card per build.** When the #1's own cover is among the lookups (`top_pending`), the card is
    drawn after them. A new chart (not in the index) gets a bare og.html first, so a known link never
    403s; an indexed chart keeps its og.html until the card is drawn (Discord caches embeds for days).
  - **The pass is capped to the time left:** `min(COVER_BUDGET_S, remaining - TIME_MARGIN_MS)`
    (`_cover_deadline`). With none left it's dropped (no flag, one write); the next build continues it.
  - The page polls every 3 s while the chart on screen has the flag (web/CLAUDE.md, "Pages keep
    checking"). A warm cache, dependents, groups, restyles and the pending pass are one write, as before.
  - The charts index is saved once, at the end of `_build_requested`, as before: only the builder reads
    it. A Lambda that dies inside the cover pass loses that entry until the next visit.
  - EMF plain field `covers_late` (second writes); the log line gives the seconds to each write.
  - Preview: `serve_shell.py`, `user/latecovers1`.
- **Cover hosts vs the CSP** (found in sandbox, 2026-11-22: every cover showed as a tile):
  getRecentTracks serves covers from `lastfm-img.freetls.fastly.net`, but kamp.fm's CSP allows
  only `lastfm.freetls.fastly.net` (same paths), so `cover()` rewrites the host. CAA redirects
  `coverartarchive.org` → `archive.org` → `iaNNN.us.archive.org`, and browsers check `img-src`
  on every hop, so the CSP lists the bare `archive.org` as well as `*.archive.org` (kamp-site
  PR #22). A new image source means checking every redirect hop against the CSP.
- `display_name` (Last.fm's casing) is fetched by sync with `user.getInfo` at most every 30
  days and used only if it lowercases to the username. The page rewrites the URL to it.
- Pending rebuilds: mb pokes `{"pending": true, "keys": [...]}` (keys since AOTY-169). The builder rebuilds a user only when one of
  the keys in their `chart_pending.json` now has an item, so an album the lane never answers
  doesn't loop. Index re-checks that change an album already on a chart show up at the next sync
  (for a settled year's dependents and groups, its next changed sync or their own visit: AOTY-151).
- **Albums items are read once per run** (AOTY-150 and #142, 2026-12-20).
  - **The cost:** on staging a 21-member group build read ~31k items (313 BatchGets), CPU-bound on
    parsing them. A member's run rebuilds 2–3 groups that share most of their keys.
  - **The fix:** `handler()` keeps a per-run cache (`deps.item_cache`, dropped in a `finally`).
    Items are projected to `ITEM_FIELDS`: an attribute a build starts reading must be added there.
    The Lambda has 1769 MB, one full vCPU.
  - **Staleness:** a reused item can be one run (≤300 s) old. A key the lane dates mid-run stays in
    that chart's pending file until the lane's poke (a later run) rebuilds it.
  - **The EMF line's `items_fetched` / `items_reused`** show the split.
- **Settled albums items are kept across runs in the warm container** (AOTY-169, 2026-12-22). AOTY-156:
  ~97% of the DynamoDB bill was the builder re-reading the same unchanged items every run.
  - **What's kept:** `deps.kept_items` (`{key: (item, read_at)}` on `Deps`, a module global in
    production), only items that exist and don't `needs_tracks`. A key with no item (undated) and a
    counting one are what the pending pass waits on, so every run reads them again. A cold container
    starts empty, as every run did before.
  - **The store isn't undated → dated only.** Re-checks overwrite whole items (a year can change, a miss
    can become dated) and counts land on dated items. The lane is the only writer, so:
    - its pending poke names the keys it wrote, `{"pending": true, "keys": [join_key]}`. They're noted
      before each write, kept until a send succeeds, and the end-of-run poke is in a `finally`. Over
      `POKE_KEYS_MAX_BYTES` (200 KB) it sends `{"pending": true, "flush": true}`;
    - the run taking the poke evicts them first (`_start_items`);
    - **`ITEM_TTL_S` (1 h)** bounds what a poke can't reach: one lost after the lane's run ended, a second
      container, a sandbox reset.
  - **Staleness:** a re-check of a settled item can miss builds that run before its poke is taken (up to
    ~60 s of lane batching plus the chart queue), or up to the TTL if the poke is lost. Re-checks
    already reached a chart only at its next build, so the pending pass is unchanged.
  - **Size:** `KEPT_MAX` 200k entries (~0.8 KB each, ~165 MB of the 1769 MB), oldest reads dropped first.
  - EMF plain fields `items_kept`, `items_evicted`, `items_expired`.
- Sandbox has no kamp.fm path: test the Lambda half there (chart.json lands in its site bucket),
  and the page with `tools/serve_shell.py`.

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

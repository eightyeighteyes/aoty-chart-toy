"""Chart builder Lambda (AOTY-21): one user's store + the albums table -> chart.json on the site.

Started by the chart queue (AOTY-144: a FIFO queue, one message group). Reserved concurrency 1
runs builds one at a time, so a build that read older data can never overwrite a newer chart.
Requests:

  {"username": "alice", "requested_at": uts, "year": 2026?}
      From the sync worker after each sync. Skipped when the user's chart was built at or after
      requested_at: queue messages can repeat (at-least-once delivery, a DLQ redrive).
      With "unchanged": true (AOTY-151, a settled year the sync didn't change), only the requested
      chart is built; the other charts and group charts that read the year wait for a changed sync.
  {"pending": true, "keys": [key, ...]?, "flush": true?}
      From the mb lane after it writes albums (at most once a minute), and from a 10-minute
      schedule (no keys). Rebuilds every user whose last chart had pending albums, if at least one
      of those now has an albums item. An album the lane can never answer doesn't cause a rebuild
      loop. Corrections to an album that was already on a chart (index re-checks) show up at the
      user's next sync. "keys" (the lane's writes) are evicted from the settled items this warm
      container keeps across runs, "flush" drops them all (AOTY-169, _start_items).
  {"group": "<slug>", "requested_at": uts?}
      From the api after a group change (AOTY-48). Skipped when the group's chart_built_at is at
      or after requested_at. A group is also rebuilt after each member's own build, unless a group
      build since that member's sync finished already read them (chart_read_at, AOTY-55).
  {"username": "alice", "restyle": true}
      From the api after the owner picked a page theme (AOTY-65): copies the users row's theme
      into the published chart.json, without rebuilding anything (restyle). Full builds carry the
      row's theme too.
  {"group": "<slug>", "restyle": true}
      From the api after the group's owner picked a page theme (AOTY-76): copies the meta's theme
      into the group's published chart.json, without a build (restyle_group).
  {"group": "<slug>", "deleted": true}
      From the api after a group was deleted or moved to a new slug: removes its chart, unless a
      group with that slug exists again by now (then it's rebuilt). Coming through here orders the
      delete after any build that was in flight.

A build:
  1. Loads s3://$STORE_BUCKET/users/<u>/<year>/weeks.json.gz (no store: nothing to build).
  2. BatchGets the albums items for every key the user played this year.
  3. Writes s3://$SITE_BUCKET/$SITE_PREFIX/data/users/<u>/<year>[/all]/chart.json with Cache-Control
     no-cache (no yearless copy since AOTY-126),
     and users/<u>/<year>/chart_pending.json (the keys still pending) in the store bucket.
  4. Sets chart_built_at and chart_pending on the users row, then writes the link preview.
  5. Looks up album.getInfo covers for shown albums whose scrobbles carried none (cached in
     users/<u>/chart_covers.json; at most COVER_LOOKUPS per build, the requested chart only).

Publish before covers (AOTY-152): when step 5 has lookups to make, the first chart.json carries
"covers_pending": true, and after the lookups the chart is written again with the new covers, a
generated_at and built-at stamp at least a second newer, and no flag (even when nothing was found).
The page polls while the chart on screen has the flag. One card per build: when the #1 itself waits
on a lookup, the card is drawn after it (a new chart gets a bare og.html first; an indexed one keeps
its page until then).

The pending pass Queries the users table's sparse `pending` GSI (AOTY-127): rows carry
pending_gsi = "1" while pending_charts > 0 (_save_index sets and removes it), so a pass reads only
the users waiting, not the whole table. The role has no Scan (AOTY-131).

Logs name users by a hash (_tag), never by username. One EMF line per run.
"""

import gzip
import hashlib
import json
import logging
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from urllib.parse import quote

import chart_core as core
import group_core
import og

from common import dynamo, lastfm
from common import groups as grp
from common import yearfields as yf
from common.albumkey import join_key, split_key
from common.config import current_year, default_year
from common.mbmatch import needs_tracks
from common.username import USERNAME_RE

log = logging.getLogger()
log.setLevel(logging.INFO)

NAMESPACE = "kamp-aoty"
BATCH_GET = 100  # DynamoDB BatchGetItem limit
# The albums item attributes a build reads (chart_core, group_core, mbmatch.needs_tracks/is_single).
# A new one read from an item must be added here, or it's always missing. year is a reserved word.
ITEM_FIELDS = ("artist_key", "title_key", "year", "tracks", "tracks_type", "rg_mbid")
# Settled albums items kept across runs in the warm container (AOTY-169, _start_items): re-read after
# this long whatever the pokes said, and at most this many (~0.8 KB each in Python: ~165 MB of 1769).
ITEM_TTL_S = 3600
KEPT_MAX = 200_000
RETRIES = 4
# album.getInfo cover lookups per build: at Last.fm's 0.5 s pacing, ~60 s at most. A heavy
# user's first chart needed ~50; the next build continues where this one stopped.
COVER_LOOKUPS = 120
COVER_BUDGET_S = 90
# Lookups in flight at once (AOTY-153). The chart's Last.fm client paces to COVER_MIN_INTERVAL (5/s at
# most from this Lambda), so 3 workers hide the ~0.55 s a call takes without bursting past that.
COVER_WORKERS = 3
COVER_MIN_INTERVAL = 0.2
CARD_PAYLOAD_MAX = 5_000_000  # under Lambda's 6 MB synchronous request limit (AOTY-91)
# The users table's sparse GSI of rows with a chart to look at again (AOTY-127). infra's tables.tf
# declares the same names (tests/test_chart_handler.py reads it); the key is always the string "1".
PENDING_INDEX, PENDING_KEY, PENDING_VALUE = "pending", "pending_gsi", "1"
# The groups table's (AOTY-132): the same index and key names, on meta items only, set while any of
# the group's charts waits on albums or was left stale. tables.tf declares it too.
GROUP_PENDING_INDEX = "pending"
# The group pass rebuilds a chart whose top albums (any member's top 150) got their item or count at
# once; one whose changes are only in the cold tail at most this often (a 25-member since-release
# build is the costliest build there is, and the cold tail moves on nearly every mb poke).
GROUP_PENDING_MIN_S = 300
# The user pending pass's cold-tail floors (AOTY-139): a chart whose only new albums are past its top
# waits this long after its last read before rebuilding. Since release longer: its page never says "still
# checking" for cold albums (pending_top counts hot and counting keys only), and it's the costly build
# (staging: one 1944/all chart, 15,784 undated, was rebuilt 33 times in 2 hours).
PENDING_COLD_S = 600
PENDING_COLD_ALL_S = 1800


class Deps:
  """Everything a build touches, so tests can pass fakes. from_env() builds the real ones.

  lastfm may be None: covers then come only from the scrobbles and the Cover Art Archive.
  """

  def __init__(self, *, s3, ddb, env, lastfm_client=None, clock=time.time, mono=time.monotonic,
               sleep=time.sleep, lambda_=None):  # fmt: skip
    self.s3, self.ddb, self.env, self.lastfm = s3, ddb, env, lastfm_client
    self.clock, self.mono, self.sleep = clock, mono, sleep
    self.lambda_ = lambda_  # the card Lambda's client (AOTY-91); None draws no card

  @classmethod
  def from_env(cls):
    import boto3  # in the Lambda runtime; not needed by tests
    from botocore.config import Config

    env = os.environ
    key = lastfm.api_key_from_ssm(boto3.client("ssm"), f"{env['SSM_PREFIX']}lastfm_api_key")
    client = lastfm.Client(key, min_interval=COVER_MIN_INTERVAL)  # album_image is this Lambda's only call
    deps = cls(s3=boto3.client("s3"), ddb=boto3.client("dynamodb"), env=env, lastfm_client=client)
    # The card Lambda (AOTY-91), called synchronously: its 20 s timeout plus a cold start, never
    # retried by the SDK (a retry would only repeat a slow render; the build falls back instead).
    deps.lambda_ = boto3.client("lambda", config=Config(read_timeout=40, retries={"max_attempts": 1}))
    return deps


_deps = None


def handler(event, context, deps=None):
  global _deps
  if deps is None:
    _deps = _deps or Deps.from_env()
    deps = _deps
  event = event or {}
  started = deps.mono()
  # The client lives as long as the warm container: count this run's calls as a difference.
  calls_before = _lastfm_calls(deps)
  totals = {"built": 0, "skipped": 0, "failed": 0, "checked": 0}
  # The chart queue (AOTY-144): an SQS event, one record (batch size 1), each body a chart request as
  # the old async payloads were. A direct event (a test, or an invoke by hand) is one request itself.
  records = event.get("Records") if isinstance(event.get("Records"), list) else None
  requests, failures = [], []  # requests: [(the record's messageId or None, body)]
  if records is None:
    requests = [(None, event)]
  else:
    for r in records:
      try:
        body = json.loads(r.get("body") or "")
      except ValueError:
        body = None
      if isinstance(body, dict):
        requests.append((r.get("messageId"), body))
      else:
        log.warning("invalid chart request on the queue; dropped")
        totals["skipped"] += 1
  # The run's albums items (AOTY-150): a member's build and their groups' read mostly the same keys,
  # so each is fetched once per run. It starts from the settled items the warm container kept
  # (AOTY-169), less the keys the lane's poke names and those past the TTL.
  read_at = deps.clock()
  deps.item_cache = _start_items(deps, [r for _, r in requests], read_at, totals)
  try:
    for message_id, request in requests:
      try:
        _dispatch(deps, request, totals, context)
      except Exception:  # _guarded catches build errors; this is anything past it
        log.exception("chart request failed")
        totals["failed"] += 1
        if records is None:
          raise
        failures.append(message_id)
  finally:
    _keep_items(deps, read_at)
    deps.item_cache = None
  _emit(deps, totals, deps.mono() - started, _lastfm_calls(deps) - calls_before)
  if records is not None:
    # ReportBatchItemFailures: exactly this shape. Batch size 1, so FIFO's "fail every later record
    # too" rule never applies.
    return {"batchItemFailures": [{"itemIdentifier": m} for m in failures]}
  return totals


def _dispatch(deps, event, totals, context):
  """One chart request's work. Never emits: that's once per run."""
  # An event's year, or the default year (AOTY-116).
  year = int(event.get("year") or default_year(int(deps.clock())))
  if event.get("group"):
    group_id = str(event["group"])
    if event.get("deleted"):
      _guarded(deps, group_id, totals,
               lambda: _count(totals, delete_group_chart(deps, group_id, year, event.get("charts"))))  # fmt: skip
    elif event.get("restyle"):  # before the build fall-through: a restyle must never rebuild (AOTY-76)
      _guarded(deps, group_id, totals, lambda: _count(totals, restyle_group(deps, group_id)))
    elif event.get("rebuild") == "all":  # a rename, a member change, or rebuild_charts (AOTY-122)
      requested_at = int(event.get("requested_at") or 0)
      _guarded(deps, group_id, totals, lambda: _group_charts(deps, group_id, None, 0, totals, context,
                                                             all_charts=True, requested_at=requested_at))  # fmt: skip
    else:
      requested_at = int(event.get("requested_at") or 0)
      chart_year, chart_all = _chart_of(event, year, int(deps.clock()))

      def build():
        # A visit's create (AOTY-136): only a window the group hasn't got yet. Once indexed, its members'
        # syncs keep it fresh (_group_charts). It carries no requested_at, and its build's built_at is the
        # meta's chart_requested_at as for any build: never an event's, or a later rebuild-all would skip.
        if event.get("create"):
          meta, _ = _load_group(deps, group_id)
          if meta is None or (chart_year, chart_all) in _group_index(meta):
            totals["skipped"] += 1
            return
        _count(totals, build_group(deps, group_id, chart_year, requested_at=requested_at, totals=totals,
                                   all_=chart_all))  # fmt: skip

      _guarded(deps, group_id, totals, build)
  elif event.get("pending"):
    rebuilt = []
    for row in _pending_users(deps):
      totals["checked"] += 1
      _guarded(
        deps, row["username"], totals, lambda r=row: _rebuild_pending(deps, r, totals, context, rebuilt)
      )
    # Albums the mb lane just dated reach the groups too (AOTY-50), each group once per run. A group
    # marked as waiting (AOTY-132) is left to the group pass and its own rule below, and one whose
    # charts all wait on nothing is skipped (AOTY-139): only groups from before AOTY-132, with no
    # pending fields in their index, keep the old rebuild-everything.
    marked = set(_pending_groups(deps))
    done = []
    for group_id in _groups_with(deps, *rebuilt):
      if group_id in marked or not _legacy_group(deps, group_id):
        continue
      done.append(group_id)
      _guarded(deps, group_id, totals,
               lambda g=group_id: _group_charts(deps, g, None, 0, totals, context, all_charts=True))  # fmt: skip
    # Then every group whose own charts wait on albums (AOTY-132), through the groups table's sparse
    # GSI: a past year's or since-release group chart often has no member chart behind it to do it.
    for group_id in sorted(marked):
      if group_id in done or not _time_left(context):
        continue
      _guarded(deps, group_id, totals, lambda g=group_id: _rebuild_pending_group(deps, g, totals, context))
  else:
    username = str(event.get("username") or "").strip().lower()
    if not USERNAME_RE.match(username):
      log.warning("invalid username in event; dropped")
      totals["skipped"] += 1
    elif event.get("restyle"):
      _guarded(deps, username, totals, lambda: _count(totals, restyle(deps, username, context)))
    elif event.get("rebuild") == "all":
      _guarded(deps, username, totals, lambda: rebuild_all(deps, username, totals, context))
    else:
      _guarded(deps, username, totals, lambda: _build_requested(deps, username, year, event, totals, context))


def _lastfm_calls(deps):
  """lastfm.Client's running count of HTTP attempts (0 without a client)."""
  n = getattr(deps.lastfm, "calls", 0)
  return n if isinstance(n, int) else 0


def _guarded(deps, username, totals, fn):
  """Run one user's build; a failure is logged and counted, never raised past the others."""
  try:
    fn()
  except Exception:
    log.exception("chart build failed for %s", _tag(username))
    totals["failed"] += 1


# ---- user charts: any release year, either window (AOTY-119) --------------------------------
#
# A chart is (year X, all): listened that year (the store for X), or since release (the stores for X
# through now, summed). Candidates are albums dated X either way. Each has its own path,
# data/users/<u>/<X>[/all]/chart.json, with og.html and og.png beside it, and an entry in the user's
# index, users/<u>/charts.json: {year, all, built_at, read_at (ms), pending, stale?, card_stale?}.
# The legacy data/users/<u>/chart.json is gone (AOTY-126). The default year's listened chart still
# gets the legacy og.html and og.png, because kamp-site's bot rewrite of a bare user/<name> reads them.

TIME_MARGIN_MS = 60_000  # leave this much of the Lambda's time when starting another build
_DRAW = object()  # _put_preview's "draw a card" (rather than one already drawn, or None)


def _chart_of(event, year, now):
  """(X, all) from an event's "chart" ({"year", "all"}), else the listened chart of `year`. The
  current year's two windows are the same chart, so its "all" is the listened one."""
  c = event.get("chart") if isinstance(event.get("chart"), dict) else {}
  try:
    x = int(c.get("year") or year)
  except (TypeError, ValueError):
    x = year
  return x, bool(c.get("all")) and x < current_year(now)


def _depends(chart_id, year):
  """Whether chart (X, all) reads the store of listening year `year`."""
  x, all_ = chart_id
  return (x <= year) if all_ else (x == year)


def _time_left(context):
  return context is None or context.get_remaining_time_in_millis() > TIME_MARGIN_MS


def _build_requested(deps, username, year, event, totals, context=None):
  """A sync's poke for listening year `year` (or the api's create): the requested chart first, then
  every indexed chart that reads `year`'s store, while time allows (the rest are marked stale for
  the pending pass). A chart that already read this year's finished sync is skipped (read_at).

  An "unchanged" poke (AOTY-151: a settled year whose sync changed nothing a chart reads) builds only
  the requested chart, by the same rules. The member's other charts and their groups' charts are
  skipped; they get the year at their own next visit or the year's next changed sync. A group
  visit's poke (origin "group") builds that group window only, in each of the member's groups."""
  row = _get_user(deps, username)
  now = int(deps.clock())
  index = _load_index(deps, username, row)
  wanted = _chart_of(event, year, now)
  unchanged = bool(event.get("unchanged")) and not event.get("create")
  if unchanged:
    totals["unchanged_pokes"] = totals.get("unchanged_pokes", 0) + 1
  group_visit = isinstance(event.get("chart"), dict) and event["chart"].get("origin") == "group"
  if event.get("create"):
    # The api's ask when its request queued nothing (all in cooldown): make it only if it's new.
    if wanted in index:
      totals["skipped"] += 1
      return
    targets = [wanted]
  elif group_visit:
    # AOTY-122: a group visit's member sync (its chart names the group's window) makes no user
    # chart: only the member's own charts that read the year rebuild (none when unchanged).
    targets = [c for c in index if _depends(c, year)]
  else:
    targets = [wanted] + [c for c in index if c != wanted and _depends(c, year)]
  if unchanged:
    keep = [] if group_visit else [wanted]
    totals["dependents_skipped"] = totals.get("dependents_skipped", 0) + sum(c not in keep for c in targets)
    targets = keep
  finished = int(yf.view(row, year).get("sync_finished_at") or 0)
  requested_at = int(event.get("requested_at") or 0)
  first, changed = True, False
  for chart_id in targets:
    entry = index.get(chart_id)
    if entry and finished and (entry.get("read_at") or 0) >= (finished + 1) * 1000:
      totals["skipped"] += 1  # already read this sync's store (AOTY-55's rule, per chart)
      continue
    if (
      entry
      and requested_at
      and (entry.get("built_at") or 0) >= requested_at
      and (not finished or not entry.get("read_at"))
    ):
      totals["skipped"] += 1  # a repeated or retried event (AOTY-21)
      continue
    if not first and not _time_left(context):
      index.setdefault(chart_id, {}).update(stale=True)  # the pending pass rebuilds it
      changed = True
      continue
    built = build(
      deps, username, row, chart_id, index, totals, lookups=first, context=context if first else None
    )
    _count(totals, built)
    changed, first = changed or built, False
  if changed:
    _save_index(deps, username, index)
  # The groups this user is in get their new plays too (AOTY-50): every group chart that reads the
  # synced year (AOTY-122), unless a build since their sync finished already read them (AOTY-55).
  # An unchanged poke skips them (AOTY-151), except a group visit's, which builds the visited window.
  if event.get("create") or (unchanged and not group_visit):
    return
  only = wanted if unchanged else None
  for group_id in _groups_with(deps, username):
    _guarded(
      deps,
      group_id,
      totals,
      lambda g=group_id: _group_charts(deps, g, year, finished, totals, context, only=only),
    )


def _rebuild_pending(deps, row, totals, context=None, rebuilt=None):
  """The pending pass for one user: each indexed chart that's stale, whose undated keys now have an
  albums item, or whose counting keys' items now have a track count (AOTY-124), is rebuilt; a card
  left undrawn by a restyle is drawn. A chart waiting only on counts isn't rebuilt on every pass."""
  username = row["username"]
  full = _get_user(deps, username)
  index = _load_index(deps, username, full)
  did = False
  now_ms = int(deps.clock() * 1000)
  for chart_id, entry in sorted(index.items()):
    if not _time_left(context):
      break
    if entry.get("stale") or entry.get("pending"):
      floor = PENDING_COLD_ALL_S if chart_id[1] else PENDING_COLD_S
      decision = _should_rebuild(deps, entry, _load_pending(deps, username, *chart_id), floor, now_ms, totals)
      if decision == "deferred":
        _bump(totals, "pending_deferred")  # the mark stays: a later pass (or the schedule) comes back
      elif decision:
        _count(totals, build(deps, username, full, chart_id, index, totals, lookups=False))
        did = True
        continue
    if entry.get("card_stale"):
      _redraw(deps, username, chart_id, index)
  if not did:
    totals["skipped"] += 1
  _save_index(deps, username, index)
  if did and rebuilt is not None:
    rebuilt.append(username)


def _should_rebuild(deps, entry, waits, floor_s, now_ms, totals=None):
  """The pending pass's rule for one chart (users and groups; AOTY-124, AOTY-132, AOTY-139): True to
  rebuild, False when nothing it waits on has landed, "deferred" when only its cold tail may have.

  waits: (undated, counting, top or None). Stale, or waiting on nothing (an old file), rebuilds. A
  landed key in `top` (None: every key is) rebuilds at once; any landed key does once the chart's
  read_at (ms) is floor_s old. Until then only the top keys are read, so a deferral costs a few
  lookups, not one per undated album."""
  if entry.get("stale"):
    return True
  undated, counting, top = waits
  if not (undated or counting):
    return True
  old = now_ms - int(entry.get("read_at") or 0) >= floor_s * 1000
  if old or top is None:
    return bool(_landed(deps, undated, counting, totals))
  top = set(top)
  if _landed(deps, [k for k in undated if k in top], [k for k in counting if k in top], totals):
    return True
  return "deferred" if (set(undated) | set(counting)) - top else False


def _landed(deps, undated, counting, totals=None):
  """The undated keys that have an albums item now, and the counting keys whose item has a count.
  Whole items, not keys only (AOTY-150): they fill the run's cache for the rebuild that follows."""
  landed = set(_get_items(deps, undated, totals)) if undated else set()
  if counting:
    landed |= {k for k, it in _get_items(deps, counting, totals).items() if "tracks" in it}
  return landed


def _legacy_group(deps, group_id):
  """True for a group whose charts index predates AOTY-132 (empty, or entries with no pending field):
  a member's rebuild still rebuilds all of its charts. A group built since tracks what it waits on."""
  meta, _ = _load_group(deps, group_id)
  if meta is None:
    return False
  index = _group_index(meta)
  return not index or not all("pending" in e for e in index.values())


def _count(totals, built):
  totals["built" if built else "skipped"] += 1


def _cover_todo(deps, username, store, items, now, lookups=True):
  """(the user's cover cache, the keys to look up): shown albums whose scrobbles carried no cover and
  the cache has no fresh answer for, in chart order, at most COVER_LOOKUPS. None to look up when
  lookups=False (a dependent rebuild, to keep the run short) or there's no Last.fm client. Answers
  ("none" included) are cached per user (AOTY-119: one cache serves every year and window)."""
  cache = _load_covers(deps, username, store.get("year"))
  if not lookups or deps.lastfm is None:
    return cache, []
  return cache, core.cover_lookups(core.shown_keys(store, items), store, cache, now)[:COVER_LOOKUPS]


def _cover_deadline(deps, context):
  """The monotonic time the cover pass stops submitting at: COVER_BUDGET_S, or less when the Lambda
  has under that left past TIME_MARGIN_MS (AOTY-152). None when there's no time for it at all."""
  budget = COVER_BUDGET_S
  if context is not None:
    budget = min(budget, (context.get_remaining_time_in_millis() - TIME_MARGIN_MS) / 1000)
  return deps.mono() + budget if budget > 0 else None


def _look_up_covers(deps, username, store, cache, todo, now, stop_at, totals=None):
  """album.getInfo for each key in todo, into cache, until stop_at (deps.mono()).

  COVER_WORKERS lookups run at once (AOTY-153), submitted lazily in chart order, so the top of the
  chart is covered first and the next build continues; nothing new starts past stop_at, and those in
  flight finish. A failed request isn't cached, so it's retried. The cache is saved if it changed."""
  meta, changed = store.get("albums", {}), False
  pending, inflight = iter(todo), {}  # inflight: future -> key
  with ThreadPoolExecutor(max_workers=COVER_WORKERS) as pool:
    while True:
      while len(inflight) < COVER_WORKERS and deps.mono() < stop_at:
        k = next(pending, None)
        if k is None:
          break
        m = meta.get(k, {})
        inflight[pool.submit(deps.lastfm.album_image, m.get("artist", ""), m.get("album", ""))] = k
      if not inflight:
        break
      done, _ = wait(inflight, return_when=FIRST_COMPLETED)
      for f in done:  # only this thread writes the cache and the totals
        k = inflight.pop(f)
        try:
          url = f.result()
        except Exception as e:  # LastfmError or the network: not cached, so the next build retries
          log.warning("cover lookup failed: %s", getattr(e, "code", type(e).__name__))
          continue
        cache[k] = {"url": url, "at": now}
        changed = True
        _bump(totals, "covers")
  if changed:
    _put_json(deps, deps.env["STORE_BUCKET"], covers_key(username), {"version": 1, "covers": cache})


def _cover_urls(cache):
  return {k: v["url"] for k, v in cache.items() if v.get("url")}


def _listening_years(row, year, now):
  """A since-release chart's listening years: from X (or the registration year, if later) to now."""
  first = max(year, row.get("registered_year") or year)
  return list(range(first, current_year(now) + 1))


def build(deps, username, row, chart_id, index=None, totals=None, lookups=True, context=None):
  """One user chart, (year, all). False when there's nothing to build: no store for a listened chart
  (never synced), or none of a since-release chart's years synced yet. index (the user's charts
  index) gets the chart's entry; the caller saves it. context: the Lambda's, which caps the cover pass
  to the time left (None: COVER_BUDGET_S)."""
  year, all_ = chart_id
  index = {} if index is None else index
  now = int(deps.clock())
  read_at = int(deps.clock() * 1000)
  if all_:
    years = _listening_years(row, year, now)
    stores = [st for st in (_load_store(deps, username, y) for y in years) if st is not None]
    synced = {y for y in years if yf.view(row, y).get("last_synced_at")}
    waiting = [y for y in years if y not in synced]
    if not stores and not waiting:
      return False
    store, hot = core.merge_stores(stores, year), core.hot_keys(stores)
  else:
    store = _load_store(deps, username, year)
    if store is None:
      return False
    years, waiting, hot = None, None, None
  plays = core.year_plays(store)
  items = _get_items(deps, sorted(plays), totals)
  started = deps.mono()
  # Publish before covers (AOTY-152): with a cover pass due, the chart is written first with the covers
  # it has (cached ones, the CAA front, the artist-name tile), flagged covers_pending, and again with
  # the new covers after the lookups. A warm cache is one write, as before.
  cache, todo = _cover_todo(deps, username, store, items, now, lookups)
  stop_at = _cover_deadline(deps, context) if todo else None
  late = stop_at is not None
  # The year picker's floor (AOTY-116): this build's earliest dated album, kept on the row only
  # ever lowered, and published as the lower of the two.
  found = core.earliest_year(items, now)
  stored = row.get("earliest_year")
  earliest = core.earliest_year({}, now, known=[v for v in (found, stored) if v is not None])

  def assemble(at):
    chart, waits = core.build_chart(
      store, items, username=username, display_name=row.get("display_name"), now=at, images=_cover_urls(cache),
      theme=row.get("theme"), background=row.get("background"), all_=all_, years=years,
      waiting_years=waiting, hot=hot,
    )  # fmt: skip
    core.with_earliest(chart, earliest)
    return chart, waits

  chart, (undated, counting) = assemble(now)
  if found is not None and (not isinstance(stored, int) or found < stored):
    _lower_earliest(deps, username, found)
  ranked = chart["rankings"]["album"]
  # The card shows the #1's cover (AOTY-91): one card per build, drawn once the #1 has its best cover.
  top_pending = late and bool(ranked) and core.shown_keys(store, items)[ranked[0][0]] in set(todo)
  if late:
    chart["covers_pending"] = True
  is_default = chart_id == (default_year(now), False)
  new = chart_id not in index
  _put_user_chart(deps, username, chart_id, chart)
  # The pending pass rebuilds when an undated key gets an item, or a counting key a count (AOTY-124):
  # at once for a "top" one, later for the cold tail (AOTY-139). Top: undated and counting keys among
  # the chart's top keys (what sync sent to mb-hot), as pending_top counts them (AOTY-141).
  hot_set = hot if hot is not None else set(core.top_keys(plays))
  top = sorted(k for k in {*undated, *counting} if k in hot_set)
  _put_json(
    deps, deps.env["STORE_BUCKET"], pending_key(username, year, all_),
    {"keys": undated, "tracks": counting, "top": top},
  )  # fmt: skip
  pending = len(undated) + len(counting)
  # Finished for the page (AOTY-142): nothing in the top still being checked, no listening year still
  # waiting, something ranked. A finished year is what a still-checking page offers instead.
  ready = not chart.get("pending_top") and not chart.get("waiting_years") and bool(ranked)
  # The row before the previews, so the first paint never waits on the card Lambda (AOTY-152).
  if all_:
    # The window's status reads these (api_core.window_status): building until it's newer, and the
    # window's own album totals (AOTY-146), as the listened chart_albums/_pending/_hits below.
    _update_user(deps, username, {
      f"all_built_at_{year}": now, f"all_ready_{year}": ready, f"all_albums_{year}": len(plays),
      f"all_pending_{year}": pending, f"all_hits_{year}": core.year_hits(plays, items, year),
    })  # fmt: skip
  else:
    # The status API (AOTY-22) reads these: new plays = sync's total - chart_plays (the same sum),
    # albums checked = chart_albums - chart_pending, hits = this year's albums found so far.
    # Once the default chart ranks anything, the first-visit cover wall (sync's `preview`,
    # AOTY-24) is done with, so status polls stop carrying it. No other chart removes it.
    _update_user(deps, username, yf.fields({
      "chart_built_at": now, "chart_pending": pending, "chart_plays": sum(plays.values()), "chart_ready": ready,
      "chart_albums": len(plays), "chart_hits": core.year_hits(plays, items, year),
    }, year), remove=("preview",) if is_default and ranked else ())  # fmt: skip
  index[chart_id] = {"built_at": now, "read_at": read_at, "pending": pending}
  if not top_pending:
    _put_user_previews(deps, username, chart_id, chart, is_default, totals)
  elif new:
    # A new chart's link must never 403 while its card waits on the #1's cover: a bare page now. An
    # indexed chart keeps the page it has until the card is drawn (Discord caches embeds for days).
    _put_user_previews(deps, username, chart_id, chart, is_default, totals, card=None)
  log.info("chart %s %s%s: %d albums shown, %d undated, %d counting, written at %.1f s%s", _tag(username),
           year, "/all" if all_ else "", len(chart["albums"]), len(undated), len(counting),
           deps.mono() - started, f", {len(todo)} covers to look up" if late else "")  # fmt: skip
  if late:
    _look_up_covers(deps, username, store, cache, todo, now, stop_at, totals)
    # Strictly newer than the first write, in generated_at and the built-at stamp alike: the page
    # refetches when the stamp passes its chart's generated_at (whole seconds).
    now2 = max(int(deps.clock()), now + 1)
    chart, _ = assemble(now2)
    _put_user_chart(deps, username, chart_id, chart)  # the object before the status
    if all_:
      _update_user(deps, username, {f"all_built_at_{year}": now2})
    else:
      _update_user(deps, username, yf.fields({"chart_built_at": now2}, year))
    index[chart_id]["built_at"] = now2
    if top_pending:
      _put_user_previews(deps, username, chart_id, chart, is_default, totals)
    _bump(totals, "covers_late")
    log.info("chart %s %s%s: covers written at %.1f s", _tag(username), year, "/all" if all_ else "",
             deps.mono() - started)  # fmt: skip
  return True


def _put_user_chart(deps, username, chart_id, chart):
  """chart.json at the chart's path. There's no yearless copy since AOTY-126: nothing reads it."""
  prefix, (year, all_) = deps.env.get("SITE_PREFIX", ""), chart_id
  _put_json(
    deps, deps.env["SITE_BUCKET"], chart_key(prefix, username, year, all_), chart, CacheControl="no-cache"
  )


def _put_user_previews(deps, username, chart_id, chart, is_default, totals, card=_DRAW):
  """The chart's og.html (and the default chart's legacy one). One card serves both of the default
  chart's pages: it's drawn at the legacy og.png. The legacy og.html stays (AOTY-126) while
  kamp-site's bare user/<name> bot rewrite reads it. card=None writes the bare cover without drawing."""
  prefix, (year, all_) = deps.env.get("SITE_PREFIX", ""), chart_id
  if is_default:
    card = _put_preview(deps, og_key(prefix, username), og.user_page, chart, totals, card)
    _put_preview(deps, og_key(prefix, username, year, all_), _user_page(per_year=True), chart, None, card)
  else:
    _put_preview(deps, og_key(prefix, username, year, all_), _user_page(per_year=True), chart, totals, card)


def _user_page(per_year):
  return lambda chart, origin, base, card=None: og.user_page(chart, origin, base, card, per_year=per_year)


def restyle(deps, username, context=None):
  """Copy the users row's theme (AOTY-65) and background (AOTY-96) into every published chart of
  the user (AOTY-119). False when nothing changed.

  They come from the row, never the event: requests repeat and can arrive out of order, so a late
  one for an older pick must not undo a newer one. Nothing is rebuilt. A chart's preview card is
  redrawn only for a new theme (it's in the theme's colours, AOTY-91; a background is never drawn
  on it), while time allows; the rest are marked card_stale for the pending pass. The default chart's
  card is always drawn, at the legacy og.png, and serves its per-year page and the legacy og.html
  that kamp-site's bare-path bots still read (AOTY-126: there's no legacy chart.json to restyle)."""
  row = _get_user(deps, username)
  index = _load_index(deps, username, row)
  if not index:
    return False
  prefix, changed = deps.env.get("SITE_PREFIX", ""), False
  default = (default_year(int(deps.clock())), False)
  for chart_id in sorted(index, key=lambda c: (c != default, c)):  # the default chart first
    restyled = _restyle_published(deps, chart_key(prefix, username, *chart_id), row.get("theme"),
                                  row.get("background"))  # fmt: skip
    if restyled is None:
      continue
    changed = True
    chart, theme_changed = restyled
    if not theme_changed:
      continue
    if chart_id == default:
      _put_user_previews(deps, username, chart_id, chart, True, None)
    elif _time_left(context):
      _put_preview(deps, og_key(prefix, username, *chart_id), _user_page(per_year=True), chart)
    else:
      index[chart_id]["card_stale"] = True
  if changed:
    _save_index(deps, username, index)
  if changed:
    log.info("charts of %s restyled", _tag(username))
  return changed


def _redraw(deps, username, chart_id, index):
  """A card a restyle ran out of time for: redraw it from the published chart."""
  prefix = deps.env.get("SITE_PREFIX", "")
  body = _get_object(deps, deps.env["SITE_BUCKET"], chart_key(prefix, username, *chart_id))
  if body is not None:
    _put_preview(deps, og_key(prefix, username, *chart_id), _user_page(per_year=True), json.loads(body))
  index[chart_id].pop("card_stale", None)


def rebuild_all(deps, username, totals, context=None):
  """tools/rebuild_charts.py: every chart in the user's index, while time allows (the rest stale)."""
  row = _get_user(deps, username)
  index = _load_index(deps, username, row)
  if not index:
    index[(default_year(int(deps.clock())), False)] = {}
  for n, chart_id in enumerate(sorted(index)):
    if n and not _time_left(context):
      index[chart_id]["stale"] = True
      continue
    _count(totals, build(deps, username, row, chart_id, index, totals, lookups=n == 0,
                         context=context if n == 0 else None))  # fmt: skip
  _save_index(deps, username, index)


def restyle_group(deps, group_id):
  """Copy the group meta's theme (AOTY-76) and background (AOTY-96) into its published chart.json,
  as restyle does for a user. They come from the meta, never the event. No group (deleted, or
  moved by a rename, whose new slug's build carries them) or no published chart (404, or the 403 a
  missing object answers without ListBucket): nothing to do. Not gated on chart_built_at, which a
  build stamps only from chart_requested_at."""
  if not grp.SLUG_RE.match(group_id):
    log.warning("invalid group id in event; dropped")
    return False
  meta, _ = _load_group(deps, group_id)
  if meta is None:
    return False
  prefix = deps.env.get("SITE_PREFIX", "")
  per_year = lambda c, o, b, card=None: og.group_page(c, o, b, card, per_year=True)  # noqa: E731
  # Every indexed chart (AOTY-122), and the default one whatever the index says. A group has a handful
  # of charts, and each restyle is a read, a write and maybe a card, so they all go in one run.
  done, default = False, (default_year(int(deps.clock())), False)
  for y, a in sorted(set(_group_index(meta)) | {default}):
    restyled = _restyle_published(
      deps, group_chart_key(prefix, group_id, y, a), meta.get("theme"), meta.get("background")
    )
    if restyled is None:
      continue
    chart, theme_changed = restyled
    if theme_changed and (y, a) == default:
      # The card is in the theme. The default chart's one card is drawn at the legacy og.png and serves
      # the legacy og.html too, which kamp-site's bare-path bots still read (AOTY-126).
      card = _put_preview(deps, group_og_key(prefix, group_id), og.group_page, chart)
      _put_preview(deps, group_og_key(prefix, group_id, y, a), per_year, chart, None, card)
    elif theme_changed:
      _put_preview(deps, group_og_key(prefix, group_id, y, a), per_year, chart)
    done = True
  if done:
    log.info("group %s restyled", group_id)
  return done


def _restyle_published(deps, key, theme, background=None):
  """Set (or clear) the theme and background of the chart.json published at key: (the restyled
  chart, whether its theme changed), or None when there's no chart, or it already has both. The
  role has no s3:ListBucket on the site bucket, so a missing chart can answer 403 rather than 404:
  either way there's nothing to restyle."""
  try:
    body = _get_object(deps, deps.env["SITE_BUCKET"], key)
  except Exception as e:
    if _error_code(e) not in ("AccessDenied", "403"):
      raise
    body = None
  if body is None:
    return None
  chart = json.loads(body)
  before = (chart.get("theme"), chart.get("background"))
  core.with_background(core.with_theme(chart, theme), background)
  after = (chart.get("theme"), chart.get("background"))
  if after == before:
    return None
  _put_json(deps, deps.env["SITE_BUCKET"], key, chart, CacheControl="no-cache")
  return chart, after[0] != before[0]


def _group_index(meta):
  """{(year, all): {built_at, read_at, pending?, stale?}} from the meta's charts (AOTY-122), a JSON
  string: the chart role updates the meta already and can't write the store bucket's groups/. The
  parse is common/groups.chart_windows, which the api reads too (AOTY-136)."""
  return grp.chart_windows(meta)


def _save_group_index(deps, group_id, index):
  """The meta's charts, only while the group exists (as _stamp_group). The pending pass finds the
  group by the sparse key (AOTY-132): there exactly while one of its charts is pending or stale."""
  charts = [{"year": y, "all": a, **e} for (y, a), e in sorted(index.items())]
  values = {":c": {"S": json.dumps(charts, separators=(",", ":"))}}
  if any(e.get("pending") or e.get("stale") for e in index.values()):
    update = "SET charts = :c, #k = :p"
    values[":p"] = {"S": PENDING_VALUE}  # always the string "1": a GSI key of another type fails the write
  else:
    update = "SET charts = :c REMOVE #k"
  try:
    deps.ddb.update_item(
      TableName=deps.env["GROUPS_TABLE"], Key={"pk": {"S": grp.pk(group_id)}, "sk": {"S": grp.META}},
      UpdateExpression=update, ConditionExpression="attribute_exists(pk)",
      ExpressionAttributeNames={"#k": PENDING_KEY}, ExpressionAttributeValues=values,
    )  # fmt: skip
  except Exception as e:
    if _error_code(e) != "ConditionalCheckFailedException":
      raise


def _group_charts(deps, group_id, year, finished, totals, context=None, all_charts=False, requested_at=0,
                  only=None):  # fmt: skip
  """A member's sync of `year` (or, with all_charts, a rebuild of everything): every indexed group
  chart that reads it, the default listened chart always included, while time allows; the rest are
  marked stale in the meta's index for the pending pass.

  only (AOTY-151): a group visit's unchanged poke builds just that window, if the group has it (the
  default listened chart always counts as had; a new window is the visit's create)."""
  meta, _ = _load_group(deps, group_id)
  if meta is None:
    return
  now = int(deps.clock())
  default = (default_year(now), False)
  index = _group_index(meta)
  if only is not None:
    targets = [only] if (only == default or only in index) and _depends(only, year) else []
  else:
    # Stale charts (left by an earlier run out of time) ride along with any member's poke.
    targets = [default] + [c for c in sorted(index)
                           if c != default and (all_charts or _depends(c, year) or index[c].get("stale"))]  # fmt: skip
    if not all_charts and not _depends(default, year):
      targets = targets[1:]
  marked = False
  for n, (y, a) in enumerate(targets):
    if n and not _time_left(context):
      index.setdefault((y, a), {})["stale"] = True
      marked = True
      continue
    _count(totals, build_group(deps, group_id, y, requested_at=requested_at, member_finished_at=finished,
                               totals=totals, all_=a))  # fmt: skip
  if marked:
    _save_group_index(
      deps,
      group_id,
      {
        **_group_index(_load_group(deps, group_id)[0] or {}),
        **{c: e for c, e in index.items() if e.get("stale")},
      },
    )


def _pending_groups(deps):
  """The slugs whose meta carries the pending key (AOTY-132), from the groups table's sparse GSI."""
  items = _query_all(deps, IndexName=GROUP_PENDING_INDEX, KeyConditionExpression="#k = :p",
                     ExpressionAttributeNames={"#k": PENDING_KEY},
                     ExpressionAttributeValues={":p": {"S": PENDING_VALUE}})  # fmt: skip
  return sorted({s for s in (grp.slug_of(it.get("pk")) for it in items) if s})


def _rebuild_pending_group(deps, group_id, totals, context=None):
  """The pending pass for one group (AOTY-132): each indexed chart that's stale, or whose pending
  albums got an item (undated) or a track count (counting), is rebuilt, while time allows. Changes
  among its top albums rebuild it at once; changes only in the cold tail at most every
  GROUP_PENDING_MIN_S. build_group saves the index itself, so this never saves its own (older) copy,
  except to take the mark off a group with nothing left waiting."""
  meta, _ = _load_group(deps, group_id)
  if meta is None:
    return
  index = _group_index(meta)
  waiting = {c: e for c, e in index.items() if e.get("pending") or e.get("stale")}
  if not waiting:
    _save_group_index(deps, group_id, index)  # marked with nothing waiting: heal
    return
  now_ms = int(deps.clock() * 1000)
  for (year, all_), entry in sorted(waiting.items()):
    if not _time_left(context):
      return
    waits = _load_group_pending(deps, group_id, year, all_)
    decision = _should_rebuild(deps, entry, waits, GROUP_PENDING_MIN_S, now_ms, totals)
    if decision == "deferred":
      _bump(totals, "pending_deferred")
    if decision is not True:
      continue
    built = build_group(deps, group_id, year, totals=totals, all_=all_)
    _count(totals, built)
    if built:
      _bump(totals, "groups_pending_built")


def build_group(deps, group_id, year, requested_at=0, member_finished_at=0, totals=None, all_=False):
  """One group chart, (year, all) (AOTY-122), from its ready members' plays (group_core). False for
  no such group, or when the chart already covers requested_at, or (for a member's build)
  member_finished_at. A since-release chart sums each member's stores from the year (or their
  registration) to now, merged per member and dropped.

  member_finished_at (AOTY-55): the sync_finished_at of the member whose build asked for this one.
  The meta's chart_read_at is when the last build started reading stores, in ms; the sync worker
  saves the store before it writes sync_finished_at, so a build that started reading in a later
  second already has the member's plays. A visit that syncs 25 members then costs a few group
  builds, not 25. A build that started in the same second may have read the old store: it rebuilds.

  The group is the groups table's partition (common/groups.py, AOTY-48). Each member's state for
  the window is groups.window_state (AOTY-160), the rule GET api/groups/<id> counts with: members
  with a listening year whose first sync hasn't finished are waiting, not_found or private ones
  unavailable. A ready member with no store for the window (a sync that ended hidden, now re-syncing)
  is ranked with no plays, as the api counts them ready (AOTY-168).

  chart_built_at is stamped with the chart_requested_at read before the build, not the time it
  ends: a member change made while a 25-member build runs must not count as built.

  totals, if given, gets the run's group counts for its metric line (AOTY-53): groups_built,
  groups_coalesced (skipped because a build already covers the request or the member's sync), and
  the biggest build's group_seconds_max and group_members_max.
  """
  totals = {} if totals is None else totals
  if not grp.SLUG_RE.match(group_id):
    log.warning("invalid group id in event; dropped")
    return False
  meta, members = _load_group(deps, group_id)
  if meta is None:
    return False
  now = int(deps.clock())
  chart_id = (year, bool(all_))
  is_default = chart_id == (default_year(now), False)
  index = _group_index(meta)
  entry = index.get(chart_id, {})
  # The default listened chart keeps the meta's own stamps (AOTY-48/55); others their index entry.
  built_at = meta.get("chart_built_at") if is_default else entry.get("built_at")
  read_before = meta.get("chart_read_at") if is_default else entry.get("read_at")
  if requested_at and (built_at or 0) >= requested_at:
    _bump(totals, "groups_coalesced")
    return False
  # sync_finished_at is whole seconds: the finish was somewhere in that second, so only a read from
  # the next second on is sure to be after it.
  if member_finished_at and (read_before or 0) >= (member_finished_at + 1) * 1000:
    log.info("group %s: already has this member's sync", group_id)
    _bump(totals, "groups_coalesced")
    return False
  started = deps.mono()
  read_at = int(deps.clock() * 1000)
  stores, waiting, unavailable, images, floors, hot = {}, 0, 0, {}, [], set()
  for member in members:
    if not USERNAME_RE.match(member):
      continue
    row = _get_user(deps, member)
    state = grp.window_state(row, year, all_, now)
    if row.get("earliest_year") is not None:
      floors.append(row["earliest_year"])  # the group's floor is its members' (AOTY-116)
    if state != "ready":
      store = None
    elif all_:  # since release: this member's years merged, then dropped (memory: 25 members x years)
      mine = [st for st in (_load_store(deps, member, y) for y in _listening_years(row, year, now)) if st]
      store = core.merge_stores(mine, year) if mine else None
      hot |= core.hot_keys(mine) if mine else set()  # what sync sent hot, for pending_top (AOTY-141)
    else:
      store = _load_store(deps, member, year)
    if state == "ready" and store is None:
      # A finished year with no store (a sync that ended hidden, now re-syncing, AOTY-168): ready to
      # window_state, so ranked with no plays, as the api counts them. The re-sync's build adds them.
      store = core.merge_stores([], year)
    if state == "unavailable":
      unavailable += 1
    elif store is None:
      waiting += 1  # a first sync still running; a re-sync of a ready member keeps them ranked
    else:
      stores[member] = store
      images.update(
        {k: v["url"] for k, v in _load_covers(deps, member, year).items() if v.get("url")}
      )  # per user
  keys = sorted({k for s in stores.values() for k in core.year_plays(s)})
  items = _get_items(deps, keys, totals)
  chart, (undated, counting, top) = group_core.build_group_chart(
    stores, items, group_id=group_id, name=str(meta.get("name") or ""), year=year,
    waiting=waiting, unavailable=unavailable, now=int(deps.clock()), images=images,
    theme=meta.get("theme"), background=meta.get("background"), hot=hot if all_ else None,
  )  # fmt: skip
  core.with_earliest(chart, core.earliest_year(items, int(deps.clock()), known=floors))
  chart["all"] = bool(all_)
  prefix = deps.env.get("SITE_PREFIX", "")
  per_year = lambda c, o, b, card=None: og.group_page(c, o, b, card, per_year=True)  # noqa: E731
  _put_json(
    deps,
    deps.env["SITE_BUCKET"],
    group_chart_key(prefix, group_id, year, all_),
    chart,
    CacheControl="no-cache",
  )
  if is_default:
    # The legacy og.html too, with its one card serving both pages (AOTY-119's rule): kamp-site's bare
    # group/<slug> bot rewrite still reads it. No legacy chart.json since AOTY-126.
    card = _put_preview(deps, group_og_key(prefix, group_id), og.group_page, chart)
    _put_preview(deps, group_og_key(prefix, group_id, year, all_), per_year, chart, None, card)
    _stamp_group(deps, group_id, meta.get("chart_requested_at"), read_at)
  else:
    _put_preview(deps, group_og_key(prefix, group_id, year, all_), per_year, chart)
  # built_at is the chart_requested_at read before the build, as the meta's (AOTY-48): a member
  # change made during the build must not be skipped.
  # What it waits on (AOTY-132): the group pass rebuilds it when these get an item or a count.
  pending = len(undated) + len(counting)
  _put_json(deps, deps.env["STORE_BUCKET"], group_pending_key(group_id, year, all_),
            {"keys": undated, "tracks": counting, "top": top})  # fmt: skip
  # Finished for the page (AOTY-142): nothing in the top still being checked, no member still waiting,
  # something ranked.
  ready = not chart.get("pending_top") and not waiting and bool(chart["rankings"]["listener"])
  index[chart_id] = {
    "built_at": int(meta.get("chart_requested_at") or 0),
    "read_at": read_at,
    "pending": pending,
    "ready": ready,
  }
  _save_group_index(deps, group_id, index)
  _bump(totals, "groups_built")
  seconds = round(deps.mono() - started, 2)
  if seconds >= totals.get("group_seconds_max", 0):
    totals["group_seconds_max"], totals["group_members_max"] = seconds, len(members)
  log.info(
    "group %s: %d ready, %d waiting, %d albums shown", group_id, len(stores), waiting, len(chart["albums"])
  )
  return True


def delete_group_chart(deps, group_id, year, charts=None):
  """A deleted or moved group's charts go: the legacy path and every year and window's (AOTY-122).
  charts: the (year, all) list the api read from the meta. Every candidate from the earliest of those
  (or the default year) to now, in both windows, is removed, which also catches a chart built after
  the api's read. If the slug is a group again by now, it's rebuilt instead, so a quick
  delete-and-recreate doesn't lose the new group's chart."""
  if not grp.SLUG_RE.match(group_id):
    log.warning("invalid group id in event; dropped")
    return False
  meta, _ = _load_group(deps, group_id)
  if meta is not None:
    return build_group(deps, group_id, year)
  prefix, bucket = deps.env.get("SITE_PREFIX", ""), deps.env["SITE_BUCKET"]
  now = int(deps.clock())
  listed = [
    int(c["year"]) for c in (charts or []) if isinstance(c, dict) and str(c.get("year", "")).isdigit()
  ]
  windows = [(None, False)] + [(y, a) for y in range(min(listed + [default_year(now)]), current_year(now) + 1)
                               for a in (False, True)]  # fmt: skip
  for y, a in windows:
    deps.s3.delete_object(Bucket=bucket, Key=group_chart_key(prefix, group_id, y, a))
    og_html = group_og_key(prefix, group_id, y, a)
    deps.s3.delete_object(Bucket=bucket, Key=og_html)
    deps.s3.delete_object(Bucket=bucket, Key=og_html[: -len("og.html")] + "og.png")  # AOTY-91
  log.info("group %s: chart deleted", group_id)
  return True


def _put_preview(deps, key, page, chart, totals=None, card=_DRAW):
  """The chart's link preview page (AOTY-85, og.py), beside its chart.json, with the rendered card
  (AOTY-91) when the card Lambda draws one. Best effort: a failed write is logged and counted, never
  the build's failure, since the chart itself is published. card: a card already drawn for this
  chart (its URL, or None), so the same chart's other page doesn't draw it twice (AOTY-119).
  Returns the card URL used."""
  if card is _DRAW:
    card = _card(deps, chart, key[: -len("og.html")] + "og.png", totals)
  try:
    body = page(chart, deps.env.get("PUBLIC_ORIGIN", "https://kamp.fm"), deps.env.get("BASE_PATH", "/"), card)
    deps.s3.put_object(
      Bucket=deps.env["SITE_BUCKET"], Key=key, Body=body.encode(),
      ContentType="text/html; charset=utf-8", CacheControl="max-age=300",
    )  # fmt: skip
  except Exception:
    log.exception("could not write the link preview page")
    _bump(totals, "og_failed")
  return card


def _bump(totals, name):
  if totals is not None:
    totals[name] = totals.get(name, 0) + 1


def _card(deps, chart, key, totals=None):
  """The link preview card's public URL (AOTY-91), or None for og.html's bare cover.

  The card Lambda (lambdas/card) draws Everyone's #1, 1200x630 (AOTY-95), from the chart and writes og.png at
  key. It's called synchronously, and this Lambda runs one build at a time, so og.html and og.png
  are always written in order and can't race. No card when the Lambda isn't configured (tests, the
  placeholder code before its first deploy), when nothing ranks yet or the text needs glyphs its
  fonts lack (by design), or when it fails or times out (counted in card_failed, never the build's
  failure). The ?v= is the build, for platforms that cache by image URL.
  """
  fn, client = deps.env.get("CARD_FUNCTION"), getattr(deps, "lambda_", None)
  if not fn or client is None:
    return None
  payload = json.dumps({"chart": chart, "key": key}, ensure_ascii=False, separators=(",", ":")).encode()
  if len(payload) > CARD_PAYLOAD_MAX:
    log.warning("chart too big for the card Lambda's payload; no card")
    _bump(totals, "card_failed")
    return None
  try:
    out = client.invoke(FunctionName=fn, InvocationType="RequestResponse", Payload=payload)
    answer = json.loads(out["Payload"].read() or b"null")
    if out.get("FunctionError") or not isinstance(answer, dict):
      raise RuntimeError(f"card Lambda error: {out.get('FunctionError') or 'no answer'}")
  except Exception:
    log.exception("could not draw the preview card")
    _bump(totals, "card_failed")
    return None
  if not answer.get("ok") or answer.get("key") != key:  # e.g. Terraform's placeholder answers {"ok": true}
    if answer.get("ok") or answer.get("reason") not in ("empty", "glyphs"):  # those two are by design
      log.warning("no preview card: %s", answer.get("reason"))
      _bump(totals, "card_failed")
    return None
  version = quote(str(chart.get("generated_at") or ""), safe="")
  return f"{deps.env.get('PUBLIC_ORIGIN', 'https://kamp.fm')}/{key}?v={version}"


def _groups_with(deps, *usernames):
  """Slugs of the groups any of these users is in (the by_member index), in a stable order. A
  lookup that fails is logged and skipped: the user's own chart is already built."""
  out = set()
  for username in dict.fromkeys(usernames):
    try:
      out.update(_member_groups(deps, username))
    except Exception:
      log.exception("could not look up the groups of %s", _tag(username))
  return sorted(out)


# ---- storage --------------------------------------------------------------------------


def _window(year, all_):
  return "" if year is None else f"{year}/" + ("all/" if all_ else "")


def chart_key(site_prefix, username, year=None, all_=False):
  """A user chart's path (AOTY-119): data/users/<u>/<year>[/all]/chart.json; with no year, the legacy
  data/users/<u>/chart.json, which nothing writes since AOTY-126."""
  return f"{site_prefix}data/users/{username}/{_window(year, all_)}chart.json"


def group_chart_key(site_prefix, group_id, year=None, all_=False):
  """A group chart's path (AOTY-122): data/groups/<slug>/<year>[/all]/chart.json; with no year, the
  legacy data/groups/<slug>/chart.json, which only a delete touches since AOTY-126."""
  return f"{site_prefix}data/groups/{group_id}/{_window(year, all_)}chart.json"


# Link preview pages (AOTY-85): kamp-site's shell function sends preview bots here.
def og_key(site_prefix, username, year=None, all_=False):
  return f"{site_prefix}data/users/{username}/{_window(year, all_)}og.html"


def group_og_key(site_prefix, group_id, year=None, all_=False):
  return f"{site_prefix}data/groups/{group_id}/{_window(year, all_)}og.html"


def store_key(username, year):
  return f"users/{username}/{year}/weeks.json.gz"  # the sync worker's (lambdas/sync/handler.py)


def pending_key(username, year, all_=False):
  return f"users/{username}/{_window(year, all_)}chart_pending.json"


def group_pending_key(group_id, year, all_=False):
  """A group chart's pending file (AOTY-132), in the store bucket: {"keys", "tracks", "top"}."""
  return f"groups/{group_id}/{_window(year, all_)}chart_pending.json"


def covers_key(username, year=None):
  """The album.getInfo cover cache: one per user since AOTY-119 (year: the old per-year file)."""
  return f"users/{username}/{_window(year, False)}chart_covers.json"


def index_key(username):
  return f"users/{username}/charts.json"


def _load_covers(deps, username, year=None):
  """The user's cover cache; while it doesn't exist yet, the old per-year one of `year` seeds it."""
  body = _get_object(deps, deps.env["STORE_BUCKET"], covers_key(username))
  if body is None and year is not None:
    body = _get_object(deps, deps.env["STORE_BUCKET"], covers_key(username, year))
  return json.loads(body).get("covers", {}) if body else {}


def _load_index(deps, username, row):
  """{(year, all): entry} for the user's built charts. A row from before AOTY-119 has none: its one
  chart is 2026's listened chart (common/yearfields.LEGACY_YEAR) if that was ever built."""
  body = _get_object(deps, deps.env["STORE_BUCKET"], index_key(username))
  if body is not None:
    return {(int(c["year"]), bool(c["all"])): {k: v for k, v in c.items() if k not in ("year", "all")}
            for c in json.loads(body).get("charts", [])}  # fmt: skip
  if row.get("chart_built_at") or row.get("chart_pending"):
    return {(yf.LEGACY_YEAR, False): {"built_at": row.get("chart_built_at") or 0,
                                      "pending": row.get("chart_pending") or 0}}  # fmt: skip
  return {}


def _save_index(deps, username, index):
  charts = [{"year": y, "all": a, **e} for (y, a), e in sorted(index.items())]
  _put_json(deps, deps.env["STORE_BUCKET"], index_key(username), {"version": 1, "charts": charts})
  # The pending pass finds the user by this (account-level, AOTY-119), through the sparse GSI
  # (AOTY-127): the key is there exactly while something waits.
  waiting = sum(1 for e in index.values() if e.get("pending") or e.get("stale") or e.get("card_stale"))
  if waiting:
    _update_user(deps, username, {"pending_charts": waiting, PENDING_KEY: PENDING_VALUE})
  else:
    _update_user(deps, username, {"pending_charts": 0}, remove=(PENDING_KEY,))


def _get_object(deps, bucket, key):
  try:
    return deps.s3.get_object(Bucket=bucket, Key=key)["Body"].read()
  except Exception as e:
    if _error_code(e) in ("NoSuchKey", "404"):
      return None
    raise


def _load_store(deps, username, year):
  body = _get_object(deps, deps.env["STORE_BUCKET"], store_key(username, year))
  if body is None:
    return None
  store = json.loads(gzip.decompress(body))
  if store.get("version") != 1:
    raise RuntimeError(f"unknown store version {store.get('version')!r}")
  return store


def _load_pending(deps, username, year, all_=False):
  """(undated keys, counting keys, top keys or None). A file written before AOTY-124 has no "tracks";
  one written before AOTY-139 has no "top" (None: every key counts as top, as before)."""
  body = _get_object(deps, deps.env["STORE_BUCKET"], pending_key(username, year, all_))
  if not body:
    return [], [], None
  saved = json.loads(body)
  return saved.get("keys") or [], saved.get("tracks") or [], saved.get("top")


def _load_group_pending(deps, group_id, year, all_=False):
  """(undated keys, counting keys, top keys) from a group chart's pending file; empty when none."""
  body = _get_object(deps, deps.env["STORE_BUCKET"], group_pending_key(group_id, year, all_))
  if not body:
    return [], [], None
  saved = json.loads(body)
  return saved.get("keys") or [], saved.get("tracks") or [], saved.get("top")


def _put_json(deps, bucket, key, obj, **extra):
  deps.s3.put_object(
    Bucket=bucket,
    Key=key,
    Body=json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(),
    ContentType="application/json",
    **extra,
  )


def _error_code(e):
  return str((getattr(e, "response", None) or {}).get("Error", {}).get("Code", ""))


# ---- albums table -----------------------------------------------------------------------


def _get_items(deps, keys, totals=None):
  """{key: item} for the keys that have an albums item; BatchGetItem in 100s, with retries.

  Items carry only ITEM_FIELDS: a group build reads ~31k items, and on 512 MB parsing the unused
  half of each (names, mbids, sources, timestamps) was most of its ~30 s.

  The run's cache (deps.item_cache, set by handler(), AOTY-150) answers keys already read this run,
  found or not, and keeps what's fetched. Items are shared between builds, so nothing may write into
  one. A reused item can be up to one run (the 300 s timeout) old: a key the mb lane dates or counts
  meanwhile is left undated or counting in that chart's pending file, which the lane's pending poke
  (a later run) rebuilds. A chart's read_at is stamped at its build, after the items it reuses were
  read, so a cold-tail landing can wait one more floor (AOTY-139). Without a cache (outside
  handler()), every key is fetched.

  The run's cache also starts with the settled items earlier runs in this container read (AOTY-169,
  _start_items): a re-check of one shows once the run taking the lane's poke has evicted it, or after
  ITEM_TTL_S. Undated and counting keys are never carried from one run to the next."""
  cache = getattr(deps, "item_cache", None)
  keys = list(dict.fromkeys(keys))
  todo = keys if cache is None else [k for k in keys if k not in cache]
  if totals is not None:
    totals["items_fetched"] = totals.get("items_fetched", 0) + len(todo)
    totals["items_reused"] = totals.get("items_reused", 0) + len(keys) - len(todo)
  fetched = _fetch_items(deps, todo)
  if cache is None:
    return fetched
  cache.update({k: fetched.get(k) for k in todo})  # None: no item, so a miss isn't asked again
  return {k: cache[k] for k in keys if cache[k] is not None}  # a new dict, never the cache


def _start_items(deps, requests, now, totals):
  """The run's item cache, seeded from the settled items this warm container kept (AOTY-169).

  deps.kept_items: {key: (item, read_at)}, in read order. It lives on Deps, which production keeps in
  a module global, so a cold container starts empty, as every run did before. The mb lane is the
  albums table's only writer, and its pending poke names the keys it wrote ({"pending", "keys"}) or
  asks for a flush: those go first. Then anything read more than ITEM_TTL_S ago, which bounds what a
  poke can't reach (one lost after the lane's run ended, a second container, a sandbox reset)."""
  kept = getattr(deps, "kept_items", None)
  if kept is None:
    kept = deps.kept_items = {}
  evicted = 0
  for r in requests:
    if not r.get("pending"):
      continue
    if r.get("flush"):
      evicted += len(kept)
      kept.clear()
    elif isinstance(r.get("keys"), list):
      evicted += sum(kept.pop(k, None) is not None for k in r["keys"] if isinstance(k, str))
  expired = [k for k, (_, at) in kept.items() if now - at > ITEM_TTL_S]
  for k in expired:
    del kept[k]
  for name, n in (("items_kept", len(kept)), ("items_evicted", evicted), ("items_expired", len(expired))):
    if n:  # the EMF line writes 0 for an absent one
      totals[name] = n
  return {k: item for k, (item, _) in kept.items()}


def _keep_items(deps, read_at):
  """Keep the run's newly read settled items for later runs (AOTY-169): an item that exists and isn't
  waiting on a count. A key with no item (undated) and a counting one are what the pending pass waits
  on, so every run reads them again. The oldest reads go first past KEPT_MAX."""
  kept, cache = getattr(deps, "kept_items", None), deps.item_cache
  if kept is None or cache is None:
    return
  for k, item in cache.items():
    if k not in kept and item is not None and not needs_tracks(item):
      kept[k] = (item, read_at)
  while len(kept) > KEPT_MAX:
    del kept[next(iter(kept))]


def _fetch_items(deps, keys):
  """{key: item} from the albums table for these keys, projected to ITEM_FIELDS."""
  table, found = deps.env["ALBUMS_TABLE"], {}
  for i in range(0, len(keys), BATCH_GET):
    request = {
      "Keys": [
        {"artist_key": {"S": a}, "title_key": {"S": t}} for a, t in map(split_key, keys[i : i + BATCH_GET])
      ],
      "ProjectionExpression": ", ".join(f"#a{n}" for n in range(len(ITEM_FIELDS))),
      "ExpressionAttributeNames": {f"#a{n}": f for n, f in enumerate(ITEM_FIELDS)},
    }
    pending = {table: request}
    for attempt in range(RETRIES + 1):
      out = deps.ddb.batch_get_item(RequestItems=pending)
      for raw in out.get("Responses", {}).get(table, []):
        item = dynamo.from_item(raw)
        found[join_key((item["artist_key"], item["title_key"]))] = item
      pending = out.get("UnprocessedKeys") or {}
      if not pending:
        break
      if attempt == RETRIES:
        raise RuntimeError("BatchGetItem left unprocessed keys after retries")
      deps.sleep(0.2 * 2**attempt)
  return found


# ---- groups table (AOTY-48) -------------------------------------------------------------


def _query_all(deps, **kwargs):
  items = []
  while True:
    out = deps.ddb.query(TableName=deps.env["GROUPS_TABLE"], **kwargs)
    items += [dynamo.from_item(it) for it in out.get("Items", [])]
    if not out.get("LastEvaluatedKey"):
      return items
    kwargs["ExclusiveStartKey"] = out["LastEvaluatedKey"]


def _load_group(deps, group_id):
  """(meta, [members]) from the group's partition, consistent; (None, []) for no such group."""
  items = _query_all(deps, KeyConditionExpression="pk = :pk", ConsistentRead=True,
                     ExpressionAttributeValues={":pk": {"S": grp.pk(group_id)}})  # fmt: skip
  meta, members = grp.split_items(items)
  return (meta, members) if meta else (None, [])


def _member_groups(deps, username):
  items = _query_all(deps, IndexName=grp.BY_MEMBER, KeyConditionExpression="username = :u",
                     ExpressionAttributeValues={":u": {"S": username}})  # fmt: skip
  return [s for s in (grp.slug_of(it.get("pk")) for it in items) if s]


def _stamp_group(deps, group_id, built, read_at):
  """chart_built_at (when the meta had a chart_requested_at) and chart_read_at on the meta, only
  while the group still exists: an update would otherwise create a bare meta item for a group
  deleted mid-build."""
  sets, values = ["chart_read_at = :r"], {":r": {"N": str(read_at)}}
  if built:
    sets.append("chart_built_at = :t")
    values[":t"] = {"N": str(built)}
  try:
    deps.ddb.update_item(
      TableName=deps.env["GROUPS_TABLE"], Key={"pk": {"S": grp.pk(group_id)}, "sk": {"S": grp.META}},
      UpdateExpression="SET " + ", ".join(sets), ConditionExpression="attribute_exists(pk)",
      ExpressionAttributeValues=values,
    )  # fmt: skip
  except Exception as e:
    if _error_code(e) != "ConditionalCheckFailedException":
      raise


# ---- users table ------------------------------------------------------------------------


def _get_user(deps, username):
  out = deps.ddb.get_item(TableName=deps.env["USERS_TABLE"], Key={"username": {"S": username}})
  return dynamo.from_item(out.get("Item") or {})


def _update_user(deps, username, fields, remove=()):
  names = {f"#f{i}": k for i, k in enumerate(fields)}
  values = {f":f{i}": v for i, v in enumerate(fields.values())}
  expr = "SET " + ", ".join(f"#f{i} = :f{i}" for i in range(len(fields)))
  if remove:
    names.update({f"#r{i}": k for i, k in enumerate(remove)})
    expr += " REMOVE " + ", ".join(f"#r{i}" for i in range(len(remove)))
  deps.ddb.update_item(
    TableName=deps.env["USERS_TABLE"],
    Key={"username": {"S": username}},
    UpdateExpression=expr,
    ExpressionAttributeNames=names,
    ExpressionAttributeValues=dynamo.to_item(values),
  )


def _lower_earliest(deps, username, year):
  """Set the users row's earliest_year to year only if it's absent or later (AOTY-116). Its own
  update, so its condition can never block the build's. Losing the race to an earlier value is fine."""
  try:
    deps.ddb.update_item(
      TableName=deps.env["USERS_TABLE"],
      Key={"username": {"S": username}},
      UpdateExpression="SET earliest_year = :y",
      ConditionExpression="attribute_not_exists(earliest_year) OR earliest_year > :y",
      ExpressionAttributeValues={":y": {"N": str(year)}},
    )
  except Exception as e:  # a missed floor is harmless: the next build tries again
    if _error_code(e) != "ConditionalCheckFailedException":
      log.warning("earliest_year not saved for %s: %s", _tag(username), _error_code(e) or type(e).__name__)


def _pending_users(deps):
  """Users rows with a chart to look at again, from the sparse GSI (AOTY-127). [{"username"}], each
  user once. The index is eventually consistent: a row missed now is found by the next poke."""
  kwargs = {
    "TableName": deps.env["USERS_TABLE"],
    "IndexName": PENDING_INDEX,
    "KeyConditionExpression": "#k = :p",
    "ExpressionAttributeNames": {"#k": PENDING_KEY},
    "ExpressionAttributeValues": {":p": {"S": PENDING_VALUE}},
  }
  rows = []
  while True:
    out = deps.ddb.query(**kwargs)
    rows += [dynamo.from_item(it) for it in out.get("Items", [])]
    if not out.get("LastEvaluatedKey"):
      return list({r["username"]: r for r in rows}.values())
    kwargs["ExclusiveStartKey"] = out["LastEvaluatedKey"]


# ---- metrics ----------------------------------------------------------------------------


def _emit(deps, totals, elapsed, lastfm_calls=0):
  values = {
    "ChartsBuilt": (totals["built"], "Count"),
    "ChartsSkipped": (totals["skipped"], "Count"),
    "ChartFailures": (totals["failed"], "Count"),
    "ChartSeconds": (round(elapsed, 2), "Seconds"),
    "CoverLookups": (totals.get("covers", 0), "Count"),
    "LastfmCalls": (lastfm_calls, "Count"),  # one metric shared by every function
  }
  line = {
    "_aws": {
      "Timestamp": int(deps.clock() * 1000),
      "CloudWatchMetrics": [
        {
          "Namespace": NAMESPACE,
          "Dimensions": [["Environment"]],
          "Metrics": [{"Name": n, "Unit": u} for n, (_, u) in values.items()],
        }
      ],
    },
    "Environment": deps.env.get("AOTY_ENV", ""),
    **{n: v for n, (v, _) in values.items()},
    "pending_checked": totals["checked"],
    "og_failed": totals.get("og_failed", 0),  # preview pages not written (AOTY-85); not a metric
    "card_failed": totals.get("card_failed", 0),  # preview cards not drawn, by failure (AOTY-91)
    # Group builds (AOTY-53): plain fields, not metrics (user decision 2026-11-27). A run's
    # coalesced builds are the ones AOTY-55's chart_read_at check (or chart_built_at) saved.
    **{k: totals.get(k, 0) for k in GROUP_FIELDS},
  }
  print(json.dumps(line, separators=(",", ":")))


GROUP_FIELDS = (
  "groups_built",
  "groups_coalesced",
  "group_seconds_max",
  "group_members_max",
  "groups_pending_built",  # the group pass's builds (AOTY-132)
  "pending_deferred",  # user and group charts whose cold-tail rebuild waits (AOTY-139)
  "items_fetched",  # albums keys asked of DynamoDB this run (AOTY-150)
  "items_reused",  # albums keys answered from the run's cache (AOTY-150)
  "items_kept",  # settled items carried into the run from earlier ones (AOTY-169)
  "items_evicted",  # kept items dropped because the lane's poke named them, or flushed (AOTY-169)
  "items_expired",  # kept items dropped as older than ITEM_TTL_S (AOTY-169)
  "dependents_skipped",  # indexed user charts an unchanged settled poke didn't rebuild (AOTY-151)
  "unchanged_pokes",  # settled-year pokes whose sync changed nothing a chart reads (AOTY-151)
  "covers_late",  # charts written a second time, with the covers their first write waited on (AOTY-152)
)


def _tag(username):
  """A short stable hash, so logs can follow one user without naming them (as sync's)."""
  if not username:
    return "-"
  return hashlib.sha256(str(username).lower().encode()).hexdigest()[:10]

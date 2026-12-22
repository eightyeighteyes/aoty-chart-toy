"""MusicBrainz lane Lambda (AOTY-19): one MusicBrainz client per run, draining mb-hot then mb-cold.

Started by the sync worker (async invoke, payload {}) whenever it queues albums, and by a
schedule every 5 minutes (infra/modules/stack/schedule.tf), which is also how a run that ran
out of time with work left gets its successor. Reserved concurrency (mb_concurrency, AOTY-154)
(infra/modules/stack/functions.tf) allows that many runs at once, each its own container and outbound IP: an extra
start is throttled and Lambda retries it when a run exits.

It never invokes itself (AOTY-58). Each self-invoke was one more hop in the same request chain,
and Lambda's recursive loop detection stops a chain after about 16 hops, which a large backlog
reached. A Scheduler start is outside any chain.

A message is one album, as the sync worker sends it (AOTY-18):

  {"artist_key", "title_key", "artist", "album", "mbid"}

plus "recheck": true when the index build (jobs/index/build.py, AOTY-20) asks for an album
to be looked up again, and from sync "year" (the store it was reading) and "tracks_only" (AOTY-36,
AOTY-124: a dated album that still needs a count), on either queue, and from the release-dump job
(jobs/index/tracks.py, AOTY-125) "dump_tracks": {"rg_mbid", "tracks", "type"} on mb-cold: a count
written with no MusicBrainz request, only onto an item that still has none, for the same release
group (_write_dump_counts). Messages can repeat (several users, or a crash in sync), so a run is
idempotent: an album with an albums-table item is resolved and its messages are just deleted,
unless any of its messages is a re-check, which overwrites the item.

Years come from the release index first (common.releaseindex, in the store bucket): the
manifest is re-read at most hourly, shards are kept in an LRU while the container is warm. An
unusable manifest (missing, other format, other norm) turns the index off for the run and
counts as an index error, so every album goes to the live search as before AOTY-20.

One run, until both queues are empty or time runs short:
  1. Receive up to BATCH messages, from mb-hot if it has any, else mb-cold.
  2. Delete messages whose album already has an item (re-checks excepted).
  3. Resolve the rest (mb_core.resolve: index, year, then track count for target-year albums).
  4. Write an item per resolved album (a confirmed miss included, with year null), then
     delete all of that album's messages, from both queues.
  5. Failed albums are neither written nor deleted. They come back after the queue's
     visibility timeout (sooner when the run stopped for time), and after 5 receives go to the
     dead-letter queue.
  6. Once items are written, poke the chart builder (AOTY-21) with {"pending": true}: after the
     first such batch, then at most once a minute, and at the end of the run (ChartPoke), even one
     that raises. Since AOTY-169 the poke names the keys written ("keys"), which the builder evicts
     from the albums items it keeps across runs.
With both queues empty, a run makes no MusicBrainz request. Each run logs one EMF line. Its
metrics are only the six mb-slow and mb-throttled read; a run that received no messages declares
none (AOTY-170) and leaves out RunSeconds and AlbumsPerSecond, so the empty scheduled runs neither
bill metric hours nor dilute throughput (mb-slow divides by RunSeconds).
"""

import gzip
import json
import logging
import os
import time
from collections import OrderedDict

import mb_core as core
from common import chartq, dynamo, emf, lastfm, musicbrainz
from common import releaseindex as ri
from common.albumkey import join_key
from common.config import current_year, default_year
from common.mbmatch import needs_tracks

log = logging.getLogger()
log.setLevel(logging.INFO)

UA_VERSION = "0.1.0"
RECEIVE_MAX = 10  # SQS ReceiveMessage limit
BATCH = 20  # albums per resolve: one release-group search (mb_core.MB_BATCH_SIZE)
WAIT_S = 1  # long poll: an empty answer means the queue is empty, not an unlucky sample
DEADLINE_MARGIN_S = 20  # stop MusicBrainz work this long before the Lambda timeout
MIN_BATCH_S = 30  # don't start a batch with less than this left
BATCH_GET, BATCH_WRITE, DELETE_BATCH = 100, 25, 10  # DynamoDB / SQS limits
RETRIES = 4
MANIFEST_TTL_S = 3600
CHART_POKE_S = 60  # at most one chart-builder poke a minute (ChartPoke)
# A poke names the keys written since the last one sent (AOTY-169). Past this many bytes of JSON (SQS
# takes 256 KB) it says "flush" instead, and the chart builder drops every item it kept.
POKE_KEYS_MAX_BYTES = 200_000
SHARD_CACHE = 128  # a batch of 20 albums reads at most 40 shards (~250 KB parsed each)


class Index:
  """The release index in the store bucket, cached across warm invocations."""

  def __init__(self, s3, bucket, clock=time.time):
    self.s3, self.bucket, self.clock = s3, bucket, clock
    self.manifest, self.fetched_at, self.state = None, None, "missing"
    self.shards = OrderedDict()  # (dump, shard) -> {norm(title): [records]}

  def current(self):
    """The usable manifest, or None. Raises if it can't be read."""
    now = self.clock()
    if self.fetched_at is None or now - self.fetched_at > MANIFEST_TTL_S:
      try:
        body = self.s3.get_object(Bucket=self.bucket, Key=ri.MANIFEST_KEY)["Body"].read()
        m = json.loads(body)
      except Exception as e:
        if _error_code(e) not in ("NoSuchKey", "404"):
          raise
        m = None
      self.manifest = m if ri.usable(m) else None
      self.fetched_at = now
      self.state = "missing" if m is None else "ok" if self.manifest else "unusable"
      if self.state == "unusable":
        log.error("release index manifest is unusable (format or norm changed); index off")
    return self.manifest

  def shard(self, dump, shard):
    key = (dump, shard)
    if key in self.shards:
      self.shards.move_to_end(key)
      return self.shards[key]
    body = self.s3.get_object(Bucket=self.bucket, Key=ri.shard_key(dump, shard))["Body"].read()
    data = json.loads(gzip.decompress(body))
    self.shards[key] = data
    while len(self.shards) > SHARD_CACHE:
      self.shards.popitem(last=False)
    return data

  def lookup_fn(self, manifest):
    dump = manifest["dump"]

    def year_from_index(album):
      return ri.lookup(album["artist"], album["album"], lambda shard: self.shard(dump, shard))

    return year_from_index


def _error_code(e):
  return getattr(e, "response", {}).get("Error", {}).get("Code")


class Deps:
  """Everything a run touches, so tests can pass fakes. from_env() builds the real ones."""

  def __init__(self, *, sqs, ddb, mb, lastfm_client, env, index=None, clock=time.time,
               mono=time.monotonic, sleep=time.sleep):  # fmt: skip
    self.sqs, self.ddb, self.mb, self.lastfm = sqs, ddb, mb, lastfm_client
    self.env, self.index, self.clock, self.mono, self.sleep = env, index, clock, mono, sleep

  @classmethod
  def from_env(cls):
    import boto3  # in the Lambda runtime; not needed by tests

    env = os.environ
    ssm = boto3.client("ssm")
    key = lastfm.api_key_from_ssm(ssm, f"{env['SSM_PREFIX']}lastfm_api_key")
    contact = _ssm_value(ssm, f"{env['SSM_PREFIX']}mb_contact")
    global _index
    if _index is None:
      _index = Index(boto3.client("s3"), env["STORE_BUCKET"])
    return cls(
      sqs=boto3.client("sqs"),
      ddb=boto3.client("dynamodb"),
      mb=musicbrainz.Client(musicbrainz.user_agent(UA_VERSION, contact)),
      lastfm_client=lastfm.Client(key),
      env=env,
      index=_index,
    )


_contact = {}
_index = None  # one Index per container, so its caches outlive an invocation


def _ssm_value(ssm, name):
  if name not in _contact:
    _contact[name] = ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
  return _contact[name]


def handler(event, context, deps=None):
  # A fresh MusicBrainz client per run: its stats are this run's metrics. Pacing still holds,
  # because pacing is per container: each run is its own client.
  deps = deps or Deps.from_env()
  return run(deps, context)


def run(deps, context):
  started = deps.mono()
  calls_before = getattr(deps.lastfm, "calls", 0)  # track-count fallback; a difference, as sync's
  remaining = context.get_remaining_time_in_millis() / 1000 if context else 900
  deadline = started + remaining - DEADLINE_MARGIN_S
  totals = {"messages": 0, "already_resolved": 0, "resolved": 0, "missed": 0, "failed": 0,
            "year_wasted": 0, "invalid": 0, "batches": 0, "rechecks": 0, "index_hits": 0,
            "index_untrusted": 0, "index_misses": 0, "index_errors": 0, "index_fallbacks": 0,
            "tracks_reused": 0, "tracks_only": 0, "written": 0, "chart_pokes": 0,
            "dump_tracks": 0, "dump_skipped": 0, "dump_s": 0.0,
            "index_final_misses": 0, "index_old_trusted": 0, "tracks_deferred": 0,
            "index_only": 0}  # fmt: skip
  queues = [("hot", deps.env["MB_HOT_URL"]), ("cold", deps.env["MB_COLD_URL"])]
  out_of_time = False
  year_from_index, index_age = _open_index(deps, totals)
  # When the dump was made (AOTY-138): a past year's miss is final only against a dump made well after
  # that year ended, so a stale index (builds failing: AOTY-37's alarm) never makes one final.
  dump_time = None if index_age is None else deps.clock() - index_age * 3600
  charts = ChartPoke(deps, totals)

  try:
    while True:
      if deps.mono() + MIN_BATCH_S > deadline:
        out_of_time = True
        break
      msgs = _receive(deps, queues)
      if not msgs:
        break
      totals["batches"] += 1
      _process(deps, msgs, deadline, totals, year_from_index, dump_time, wrote=charts.keys)
      charts.after_batch()
      if deps.mono() + MIN_BATCH_S > deadline:
        out_of_time = True
        break
  finally:
    # Even a run that raises (a failed write may have landed some items): the builder must evict
    # every key it wrote (AOTY-169).
    charts.at_end()
  depths = _depths(deps, queues)
  # No self-invoke (AOTY-58): the schedule, or a start throttled behind this run, picks it up.
  work_left = out_of_time and sum(depths.values()) > 0
  elapsed = deps.mono() - started
  totals["lastfm_calls"] = getattr(deps.lastfm, "calls", 0) - calls_before
  _emit(deps, totals, depths, elapsed, out_of_time, work_left, index_age)
  return {**totals, "out_of_time": out_of_time, "work_left": work_left}


class ChartPoke:
  """Ask the chart builder (AOTY-21) to rebuild charts with pending albums, as items land.

  Right after the first batch that writes items (so a new user's chart fills in quickly), then
  at most every CHART_POKE_S, and once at the end for anything written since. The builder only
  rebuilds users whose pending albums now have items. Best effort: a failed send is logged
  and never fails the batch; the next poke covers it.

  Each poke names the keys written since the last poke sent, {"pending": true, "keys": [join_key]}
  (AOTY-169): the builder keeps settled albums items across runs and evicts these. Keys are noted
  before each write (`keys`, filled by _process), so a write that fails partway is still named, and
  kept until a send succeeds. Too many for one message: {"pending": true, "flush": true}.
  """

  def __init__(self, deps, totals):
    self.deps, self.totals = deps, totals
    self.url = deps.env.get("CHART_QUEUE_URL")  # the chart queue (AOTY-144), not an async invoke
    self.last = None
    self.keys = set()  # (artist_key, title_key) written, or about to be, and not yet in a sent poke

  def _due(self):
    return self.url and bool(self.keys)

  def _poke(self):
    self.last = self.deps.mono()
    payload = {"pending": True, "keys": sorted(join_key(k) for k in self.keys)}
    if len(json.dumps(payload, separators=(",", ":"))) > POKE_KEYS_MAX_BYTES:  # as chartq encodes it
      payload = {"pending": True, "flush": True}
    if chartq.send_chart(self.deps.sqs, self.url, payload):
      self.keys.clear()
      self.totals["chart_pokes"] += 1

  def after_batch(self):
    if self._due() and (self.last is None or self.deps.mono() - self.last >= CHART_POKE_S):
      self._poke()

  def at_end(self):
    if self._due():
      self._poke()


def _open_index(deps, totals):
  """(year_from_index or None, the dump's age in hours or None) for this run."""
  if deps.index is None:
    return None, None
  try:
    m = deps.index.current()
  except Exception:
    log.exception("could not read the release index manifest; index off for this run")
    totals["index_errors"] += 1
    return None, None
  if m is None:
    if deps.index.state == "unusable":
      totals["index_errors"] += 1
    return None, None
  return deps.index.lookup_fn(m), ri.dump_age_hours(m["dump"], deps.clock())


# ---- queues -----------------------------------------------------------------------------


def _receive(deps, queues):
  """Up to BATCH messages from the first queue that has any: [(album, queue_url, receipt)].

  SQS often answers with fewer than asked even when more are waiting (sandbox, 2026-11-22: 51
  messages came in 12 batches), so keep receiving until BATCH or an empty answer. Small batches
  waste MusicBrainz requests: one search covers 20 albums as cheaply as 4.
  """
  for _, url in queues:
    got = []
    while len(got) < BATCH:
      out = deps.sqs.receive_message(
        QueueUrl=url,
        MaxNumberOfMessages=min(RECEIVE_MAX, BATCH - len(got)),
        WaitTimeSeconds=WAIT_S,
      )
      page = out.get("Messages", [])
      if not page:
        break
      got += [(m.get("Body", ""), url, m["ReceiptHandle"]) for m in page]
    if got:
      return got
  return []


def _parse(body):
  try:
    msg = json.loads(body)
  except ValueError:
    return None
  if not isinstance(msg, dict):
    return None
  if not all(isinstance(msg.get(k), str) and msg[k] for k in ("artist_key", "title_key", "artist", "album")):
    return None
  msg.setdefault("mbid", "")
  msg["recheck"] = msg.get("recheck") is True
  # AOTY-36/124: sync's messages name the year of the store they came from, on either queue, and
  # tracks_only marks a re-send for an album that's dated but has no count yet.
  year = msg.get("year")
  msg["year"] = year if isinstance(year, int) and not isinstance(year, bool) else None
  msg["tracks_only"] = msg.get("tracks_only") is True
  # AOTY-125: a count from the release dump (jobs/index/tracks.py), for an item still without one.
  dt = msg.get("dump_tracks")
  ok = (
    isinstance(dt, dict)
    and isinstance(dt.get("rg_mbid"), str)
    and dt["rg_mbid"]
    and isinstance(dt.get("tracks"), int)
    and not isinstance(dt.get("tracks"), bool)
    and dt["tracks"] > 0
    and (dt.get("type") is None or isinstance(dt.get("type"), str))
  )
  msg["dump_tracks"] = (
    {"rg_mbid": dt["rg_mbid"], "tracks": dt["tracks"], "type": dt.get("type")} if ok else None
  )
  return msg


def _delete(deps, handles):
  """Delete (queue_url, receipt) pairs, in tens per queue. Best effort: a miss just repeats."""
  by_queue = {}
  for url, receipt in handles:
    by_queue.setdefault(url, []).append(receipt)
  for url, receipts in by_queue.items():
    for i in range(0, len(receipts), DELETE_BATCH):
      entries = [{"Id": str(j), "ReceiptHandle": r} for j, r in enumerate(receipts[i : i + DELETE_BATCH])]
      out = deps.sqs.delete_message_batch(QueueUrl=url, Entries=entries)
      if out.get("Failed"):
        log.warning("could not delete %d messages; they will be skipped as resolved", len(out["Failed"]))


def _release(deps, handles):
  """Make messages visible again now, so the next run (not one 15 min later) retries them."""
  for url, receipt in handles:
    try:
      deps.sqs.change_message_visibility(QueueUrl=url, ReceiptHandle=receipt, VisibilityTimeout=0)
    except Exception:
      log.exception("could not release a message; it returns after the visibility timeout")


def _depths(deps, queues):
  depths = {}
  for name, url in queues:
    try:
      attrs = deps.sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])
      depths[name] = int(attrs.get("Attributes", {}).get("ApproximateNumberOfMessages", 0))
    except Exception:
      log.exception("could not read the %s queue depth", name)
      depths[name] = 0
  return depths


# ---- one batch --------------------------------------------------------------------------


def _process(deps, msgs, deadline, totals, year_from_index=None, dump_time=None, wrote=None):
  """One batch. `wrote` (a set, ChartPoke.keys) gets every key before its item is written (AOTY-169)."""
  wrote = set() if wrote is None else wrote
  handles, albums, recheck, msg_years = {}, [], set(), {}
  dump, plain = {}, set()
  for body, url, receipt in msgs:
    album = _parse(body)
    if album is None:
      log.warning("invalid mb message; dropped")
      totals["invalid"] += 1
      _delete(deps, [(url, receipt)])
      continue
    key = core.key_of(album)
    if album["dump_tracks"] is not None and not album["recheck"]:
      dump.setdefault(key, album["dump_tracks"])
    else:
      plain.add(key)
    if key not in handles:
      albums.append(album)
    handles.setdefault(key, []).append((url, receipt))
    if album["recheck"]:
      recheck.add(key)  # any message for the key decides, not just the first
    if album["year"] is not None:
      # Every year any message names, hot or cold (AOTY-124): several users' stores can send one
      # album with different years, and only the one it's dated matters.
      msg_years.setdefault(key, set()).add(album["year"])
  totals["messages"] += len(msgs)
  totals["rechecks"] += len(recheck)

  # Keys with only dump messages take the free path (AOTY-125); a key that also has a sync or
  # re-check message in this batch goes the usual way, which settles it anyway.
  fast = {k: d for k, d in dump.items() if k not in plain}
  if fast:
    _write_dump_counts(deps, fast, handles, totals, wrote)
    albums = [a for a in albums if core.key_of(a) not in fast]
    if not albums:
      return

  # An album that already has an item is resolved, unless a message names the year it's dated and
  # it has never had a track lookup (AOTY-36/124): then only its count is looked up. That covers an
  # album another message dated first, and sync's tracks_only re-sends.
  check = [k for k in handles if k not in recheck]
  stored = _get_items(deps, [k for k in check if k in msg_years])
  # A past year's cold album waits for the release dump's count (AOTY-141): it's live only when it came
  # hot (a year's top 150), is the default or current year, or has waited COLD_LIVE_AFTER_S already.
  now = deps.clock()
  live_years = {default_year(now), current_year(now)}
  hot = set(handles) if msgs and msgs[0][1] == deps.env["MB_HOT_URL"] else set()

  def count_now(k, it):
    return (k in hot or it.get("year") in live_years
            or now - int(it.get("looked_up_at") or 0) >= core.COLD_LIVE_AFTER_S)  # fmt: skip

  tracks_only = {k: it for k, it in stored.items()
                 if needs_tracks(it) and it.get("year") in msg_years[k] and count_now(k, it)}  # fmt: skip
  totals["tracks_deferred"] += sum(
    1
    for k, it in stored.items()
    if needs_tracks(it) and it.get("year") in msg_years[k] and k not in tracks_only
  )
  done = set(_get_items(deps, [k for k in check if k not in msg_years], keys_only=True))
  done |= set(stored) - set(tracks_only)
  # A deferred cold count whose dump answer came in the same batch: write it now, free (AOTY-141).
  waiting_dump = {k: dump[k] for k in done & set(dump) if k in stored and needs_tracks(stored[k])}
  if waiting_dump:
    _write_dump_counts(deps, waiting_dump, handles, totals, wrote)
    done -= set(waiting_dump)
    albums = [a for a in albums if core.key_of(a) not in waiting_dump]
  totals["already_resolved"] += len(done)
  _delete(deps, [h for k in done for h in handles[k]])
  albums = [a for a in albums if core.key_of(a) not in done]
  if not albums:
    return
  previous = _get_items(deps, sorted(recheck)) if recheck else {}

  result = core.resolve(
    albums,
    search=lambda entity, query, limit: deps.mb.search(entity, query, limit, deadline=deadline),
    lastfm_tracks=deps.lastfm.album_track_count,
    track_years={default_year(deps.clock()), current_year(deps.clock())},
    now=deps.clock(),
    year_from_index=year_from_index,
    previous=previous,
    msg_years=msg_years,
    tracks_only=tracks_only,
    dump_time=dump_time,
    recheck=recheck,  # a re-check is never a past key's final answer (AOTY-138)
    hot=hot,  # only these get a live count for a year their messages name (AOTY-141)
  )
  if result.stats.get("index_errors"):
    log.warning("%d release index lookups failed; those albums went to the live search",
                result.stats["index_errors"])  # fmt: skip
  # An album dated in this batch that gets no live count (a past year's cold one, AOTY-141) takes the
  # dump's answer from the same batch, when it's for the release group the lane just matched.
  for k, item in result.items.items():
    d = dump.get(k)
    if d and "tracks" not in item and item.get("rg_mbid") == d["rg_mbid"]:
      item.update(tracks=d["tracks"], tracks_type=d["type"], tracks_source="dump")
      totals["dump_tracks"] += 1
  wrote.update(result.items)
  _write(deps, list(result.items.values()))
  totals["written"] += len(result.items)
  _delete(deps, [h for k in result.items for h in handles[k]])
  if deps.mono() + MIN_BATCH_S > deadline:
    _release(deps, [h for k in result.failed for h in handles[k]])
  for name in ("resolved", "missed", "failed", "year_wasted", "index_hits", "index_untrusted", "index_misses",
               "index_errors", "index_fallbacks", "tracks_reused", "tracks_only",
               "index_final_misses", "index_old_trusted", "index_only"):  # fmt: skip
    totals[name] += result.stats.get(name, 0)


def _write_dump_counts(deps, fast, handles, totals, wrote=None):
  """Write the release dump's track counts (AOTY-125): key -> {"rg_mbid", "tracks", "type"}.

  Only onto an item that still needs tracks (mbmatch.needs_tracks: a count is never replaced) and
  whose release group is the one the dump answered for; anything else (counted since, re-dated,
  another release group, no item) just drops its messages. No MusicBrainz request either way. Read
  then Put is safe: the lane is the albums table's only writer and may run several times at once (AOTY-154): last write wins and needs_tracks stays true, so the album is asked again.
  Its time is kept out of RunSeconds, which the mb-slow alarm divides live answers by.
  """
  t0 = deps.mono()
  items = _get_items(deps, list(fast))
  writes = []
  for k, item in items.items():
    d = fast[k]
    if needs_tracks(item) and item.get("rg_mbid") == d["rg_mbid"]:
      writes.append({**item, "tracks": d["tracks"], "tracks_type": d["type"], "tracks_source": "dump"})
      if wrote is not None:
        wrote.add(k)  # named in the chart poke (AOTY-169), before the write
  _write(deps, writes)
  totals["written"] += len(writes)
  totals["dump_tracks"] += len(writes)
  totals["dump_skipped"] += len(fast) - len(writes)
  _delete(deps, [h for k in fast for h in handles[k]])
  totals["dump_s"] += deps.mono() - t0


# ---- albums table -----------------------------------------------------------------------


def _get_items(deps, keys, keys_only=False):
  """key -> the albums-table item as plain values, for the keys that have one."""
  table, found = deps.env["ALBUMS_TABLE"], {}
  for i in range(0, len(keys), BATCH_GET):
    request = {"Keys": [{"artist_key": {"S": a}, "title_key": {"S": t}} for a, t in keys[i : i + BATCH_GET]]}
    if keys_only:
      request["ProjectionExpression"] = "artist_key, title_key"
    pending = {table: request}
    for attempt in range(RETRIES + 1):
      out = deps.ddb.batch_get_item(RequestItems=pending)
      for item in out.get("Responses", {}).get(table, []):
        found[(item["artist_key"]["S"], item["title_key"]["S"])] = dynamo.from_item(item)
      pending = out.get("UnprocessedKeys") or {}
      if not pending:
        break
      if attempt == RETRIES:
        raise RuntimeError("BatchGetItem left unprocessed keys after retries")
      deps.sleep(0.2 * 2**attempt)
  return found


def _write(deps, items):
  """BatchWriteItem in 25s, retrying unprocessed items; raises if any are left.

  Raising leaves every message of the batch on the queue, so nothing is lost: the albums
  that did get written are skipped as resolved next time.
  """
  table = deps.env["ALBUMS_TABLE"]
  for i in range(0, len(items), BATCH_WRITE):
    pending = {table: [{"PutRequest": {"Item": to_dynamo(it)}} for it in items[i : i + BATCH_WRITE]]}
    for attempt in range(RETRIES + 1):
      out = deps.ddb.batch_write_item(RequestItems=pending)
      pending = out.get("UnprocessedItems") or {}
      if not pending:
        break
      if attempt == RETRIES:
        raise RuntimeError("BatchWriteItem left unprocessed items after retries")
      deps.sleep(0.2 * 2**attempt)


to_dynamo = dynamo.to_item


# ---- metrics ----------------------------------------------------------------------------


def _emit(deps, totals, depths, elapsed, out_of_time, work_left, index_age=None):
  """One CloudWatch Embedded Metric Format line per run, by Environment.

  Metrics only where an alarm reads them (AOTY-170): mb-throttled's MbRequests and MbThrottled,
  mb-slow's AlbumsResolved/Missed/Failed and RunSeconds. Everything else is a plain field under its
  old name, which the dashboard's Logs Insights widgets read. An empty run (most scheduled starts,
  every 5 minutes in every env) declares no metric at all: its zeros were ~82% of the CloudWatch bill,
  and both alarms treat missing data as not breaching. It still prints its fields.
  """
  mb = deps.mb.summary()
  elapsed = max(0.0, elapsed - totals.get("dump_s", 0.0))  # live lane time only (AOTY-125)
  metrics = {}
  if totals["messages"]:
    metrics = {
      "MbRequests": (mb["requests"], "Count"),
      "MbThrottled": (mb["throttled"], "Count"),
      "AlbumsResolved": (totals["resolved"], "Count"),
      "AlbumsMissed": (totals["missed"], "Count"),
      "AlbumsFailed": (totals["failed"], "Count"),
      "RunSeconds": (round(elapsed, 1), "Seconds"),
    }
  fields = {
    "MbErrors": mb["errors"],
    "MbRetryAfterSeconds": mb["retry_after_s"],
    "MbDeadlineStops": mb["deadline_stops"],
    "AlbumsAlreadyResolved": totals["already_resolved"],
    "YearWasted": totals["year_wasted"],
    "IndexHits": totals["index_hits"],
    "IndexUntrusted": totals["index_untrusted"],
    "IndexMisses": totals["index_misses"],
    "IndexErrors": totals["index_errors"],
    "Rechecks": totals["rechecks"],
    "TracksReused": totals["tracks_reused"],
    "HotQueueDepth": depths.get("hot", 0),
    "ColdQueueDepth": depths.get("cold", 0),
    "LastfmCalls": totals.get("lastfm_calls", 0),  # every function's line has it (the dashboard sums them)
  }
  if not totals["messages"]:
    # An empty run did no lane work: its few seconds of polling would drag down albums per second.
    fields |= {"MbRequests": mb["requests"], "MbThrottled": mb["throttled"], "AlbumsResolved": 0,
               "AlbumsMissed": 0, "AlbumsFailed": 0}  # fmt: skip
  else:
    fields["AlbumsPerSecond"] = round(totals["resolved"] / elapsed, 3) if elapsed > 0 else 0
  if index_age is not None:  # absent rather than 0 when there's no usable index
    fields["IndexAgeHours"] = index_age
  emf.emit(
    deps.env.get("AOTY_ENV", ""),
    metrics,
    clock=deps.clock,
    **fields,
    messages=totals["messages"],
    invalid=totals["invalid"],
    batches=totals["batches"],
    out_of_time=out_of_time,
    work_left=work_left,
    chart_pokes=totals["chart_pokes"],
    # Untrusted index answers stored after a live miss (AOTY-108): a plain field, not a metric.
    index_fallbacks=totals["index_fallbacks"],
    # Past years answered from the index alone (AOTY-138): plain fields, not metrics. An index_old
    # answer is also counted in IndexUntrusted.
    index_final_misses=totals["index_final_misses"],
    index_old_trusted=totals["index_old_trusted"],
    # Every answer no live year search made (AOTY-163), a plain field: AlbumsResolved counts them, so the
    # live rate is (AlbumsResolved - index_only) / RunSeconds (infra/README.md, "mb-slow").
    index_only=totals["index_only"],
    # Past years' cold counts left to the release dump (AOTY-141): a plain field.
    tracks_deferred=totals["tracks_deferred"],
    tracks_only=totals["tracks_only"],  # a plain field, not a metric (AOTY-36)
    # Counts written from the release dump, and dump messages dropped (AOTY-125): plain fields.
    dump_tracks=totals["dump_tracks"],
    dump_skipped=totals["dump_skipped"],
    slept_s=round(mb["slept_s"], 1),
    server_s=round(mb["server_s"], 1),
  )
  if not totals["messages"]:
    log.info("queues empty: no MusicBrainz requests")

"""Sync worker Lambda (AOTY-18): Last.fm weekly album charts -> per-user store in S3.

Triggered by the sync FIFO queue (message group = username, so one sync per user at a time),
batch size 1, with ReportBatchItemFailures, and by the history queue the same way (AOTY-164,
common/syncq: past years). A record's continuation and visibility changes go back to the queue it
came from (eventSourceARN). A history record paces Last.fm at HISTORY_MIN_INTERVAL and never uses the
users row's queue_ticket, which is the main queue's. A user can have one sync on each queue at once:
they write different years' fields, and the account's (display_name, registered_year) with the same
values. A message body is

  {"username": "alice", "year": 2026?, "full": false?, "continuation": n?}   (year: config.default_year when absent; continuations always carry it)

(continuation: set by the worker itself when a run out of time hands on to a fresh message,
_continue) and a direct invoke with that same object (no "Records") runs one sync, for manual testing.

One sync:
  0. On a first sync, fetch one page of recent tracks and write the users row's `preview`
     (JSON: {"wall": [...]}, sync_core.wall_from_tracks), the cover wall a first visit shows
     (AOTY-24). The chart builder removes it once a chart ranks anything. `progress` (weeks,
     plays and sync_core.running_stats) is written after every week.
  1. Fetch the year's chart weeks that aren't settled yet (all on a first or monthly full
     sync) and overwrite them in s3://$STORE_BUCKET/users/<username>/<year>/weeks.json.gz,
     checkpointing every CHECKPOINT_EVERY weeks. A kill loses at most those weeks; the rerun
     refetches them, so totals come out the same.
  2. Harvest covers and the high-water mark from getRecentTracks (best effort).
  3. Queue albums with no albums-table item to mb-hot (the user's top 150) or mb-cold, and
     poke the mb Lambda if anything was queued. mb messages can repeat; AOTY-19 must treat
     them idempotently.
  4. Refresh the user's display name (Last.fm's casing) when it's missing or 30 days old, start
     the chart builder (AOTY-21) asynchronously, and mark the users row done.

A settled past year costs no Last.fm call (AOTY-117). Its poke carries "unchanged": true when the
sync changed nothing a chart reads (AOTY-151: the store existed, no track count newly seen, no earlier
error, a finish already recorded, the same display name and registration year), so the builder makes
only the requested chart.

Error 6 (confirmed by user.getInfo) and 17 mark the user not_found / private and delete the
message; a new request always tries again. Other errors fail the message for an SQS retry
after retry_delay (60 s doubling, not the queue's 90-min visibility timeout), with the users
row set to "retrying"; on the last receive it is set to "error" before the DLQ.
"""

import gzip
import hashlib
import json
import logging
import os
import time

import sync_core as core
from common import chartq, emf, lastfm, syncq
from common import yearfields as yf
from common.albumkey import join_key, split_key
from common.config import current_year, default_year, hot_years
from common.mbmatch import needs_tracks
from common.username import USERNAME_RE

log = logging.getLogger()
log.setLevel(logging.INFO)

MAX_RECEIVES = 5  # the sync queue's redrive maxReceiveCount (infra/modules/stack/queues.tf)
# A full year is ~48 weeks; even at a week a minute a sync needs ~4 runs. Past this, something
# is wrong: fall back to re-receiving, which the DLQ bounds.
MAX_CONTINUATIONS = 20
CHECKPOINT_EVERY = 8
TIME_MARGIN_MS = 60_000
FIRST_COVER_PAGES = 20
DELTA_COVER_PAGES = 5
BATCH_GET = 100  # DynamoDB BatchGetItem limit
SEND_BATCH = 10  # SQS SendMessageBatch limit
RETRIES = 4
RETRY_BASE_S = 60  # a failed sync is retried after 60 s, then 120, 240, 480
RETRY_MAX_S = 900
DISPLAY_NAME_MAX_AGE = 30 * core.DAY
# A history record's Last.fm pace (AOTY-164): with 2 workers on each queue, about 3 requests a second
# in all (6 at most) instead of 8, and current-year syncs keep their 0.5 s.
HISTORY_MIN_INTERVAL = 1.0


class Deps:
  """Everything a sync touches, so tests can pass fakes. from_env() builds the real ones."""

  def __init__(self, *, s3, ddb, sqs, lambda_, lastfm_client, env, clock=time.time, sleep=time.sleep):
    self.s3, self.ddb, self.sqs, self.lambda_ = s3, ddb, sqs, lambda_
    self.lastfm, self.env, self.clock, self.sleep = lastfm_client, env, clock, sleep

  @classmethod
  def from_env(cls):
    import boto3  # in the Lambda runtime; not needed by tests

    env = os.environ
    key = lastfm.api_key_from_ssm(boto3.client("ssm"), f"{env['SSM_PREFIX']}lastfm_api_key")
    return cls(
      s3=boto3.client("s3"),
      ddb=boto3.client("dynamodb"),
      sqs=boto3.client("sqs"),
      lambda_=boto3.client("lambda"),
      lastfm_client=lastfm.Client(key),
      env=env,
    )


_deps = None


def handler(event, context, deps=None):
  global _deps
  if deps is None:
    _deps = _deps or Deps.from_env()
    deps = _deps
  if "Records" not in event:
    return {"result": sync_user(event, context, deps)}

  failures = []
  for rec in event["Records"]:
    msg, result = {}, "failed"
    # Which queue this came from (AOTY-164): its continuation and visibility changes go back there.
    queue_url = syncq.url_for_arn(deps.env, rec.get("eventSourceARN"))
    history = syncq.name_of(deps.env, queue_url) == "history"
    info = {"queue": "history" if history else "sync", "history": history}
    sent_ms = (rec.get("attributes") or {}).get("SentTimestamp")
    started, calls_before = deps.clock(), _lastfm_calls(deps)
    if sent_ms:
      info["queue_wait_s"] = max(0, round(started - int(sent_ms) / 1000))
    pace = _set_pace(deps, HISTORY_MIN_INTERVAL) if history else None
    try:
      msg = json.loads(rec["body"])
      result = sync_user(msg, context, deps, info)
    except Exception as e:
      log.exception("sync failed for %s", _tag(msg.get("username")))
      receives = int((rec.get("attributes") or {}).get("ApproximateReceiveCount", 1))
      last = receives >= MAX_RECEIVES
      _mark_failed(deps, msg, e, "error" if last else "retrying")
      if not last:
        # Without this, a failed message waits out the queue's whole visibility timeout
        # (6 x the function timeout, 90 min) and blocks the user's FIFO group meanwhile.
        _set_visibility(deps, rec, retry_delay(receives), queue_url)
      failures.append({"itemIdentifier": rec["messageId"]})
      continue
    finally:
      if pace is not None:
        _set_pace(deps, pace)  # the container also serves the main queue's records
      _emit(deps, result, info, deps.clock() - started, _lastfm_calls(deps) - calls_before)
    if result == "partial" and not _continue(deps, msg, info, queue_url):
      # Out of time with weeks left, and no fresh message sent: checkpointed, so make this one
      # visible again right away. This receive counts toward the DLQ's maxReceiveCount.
      _set_visibility(deps, rec, 0, queue_url)
      failures.append({"itemIdentifier": rec["messageId"]})
  return {"batchItemFailures": failures}


def _set_pace(deps, seconds):
  """Set the Last.fm client's minimum interval between calls and return the old one (None when the
  client has no such setting: a test fake). A history record paces at HISTORY_MIN_INTERVAL (AOTY-164)."""
  old = getattr(deps.lastfm, "min_interval", None)
  if old is not None:
    deps.lastfm.min_interval = seconds
  return old


def _continue(deps, msg, info, queue_url=None):
  """Carry on a checkpointed sync in a fresh message, so its receive count starts again (AOTY-46).

  Re-receiving the same message would count every continuation toward maxReceiveCount, and a
  long first sync would reach the DLQ without failing. The new message goes to the same FIFO
  group in the queue this one came from (queue_url, AOTY-164), behind this one, which is deleted
  when the handler reports success. Not when the run
  made no progress (re-receiving then bounds a stuck sync by the DLQ), past MAX_CONTINUATIONS,
  or when the send fails: then the caller re-receives this message as before.
  """
  if not info.get("weeks"):
    return False
  n = int(msg.get("continuation") or 0) + 1
  if n > MAX_CONTINUATIONS:
    log.warning("sync %s: %d continuations, re-receiving instead", _tag(msg.get("username")), n - 1)
    return False
  username = str(msg.get("username") or "").strip().lower()
  try:
    deps.sqs.send_message(
      QueueUrl=queue_url or deps.env["SYNC_QUEUE_URL"],
      MessageBody=json.dumps(
        {**msg, **({"year": info["year"]} if info.get("year") else {}), "continuation": n}
      ),
      MessageGroupId=username,
      MessageDeduplicationId=f"{username}-cont-{n}-{int(deps.clock())}",
    )
  except Exception:
    log.exception("could not send the continuation for %s", _tag(username))
    return False
  return True


def _lastfm_calls(deps):
  """The client's running count of HTTP attempts. The client lives as long as the warm
  container, so callers take differences, never the total."""
  return getattr(deps.lastfm, "calls", 0)


def _emit(deps, outcome, info, seconds, calls):
  """One EMF line per record (AOTY-41). No alarm reads anything here, so it declares no metric
  (AOTY-170): SyncsDone, SyncFailures and LastfmCalls are plain fields like the rest, for the
  dashboard's Logs Insights widgets. No username."""
  emf.emit(
    deps.env.get("AOTY_ENV", ""),
    {},
    clock=deps.clock,
    SyncsDone=1 if outcome == "done" else 0,
    SyncFailures=1 if outcome == "failed" else 0,
    LastfmCalls=calls,
    source="sync",
    outcome=outcome,
    first_sync=bool(info.get("first_sync")),
    unchanged=bool(info.get("unchanged")),  # AOTY-151: a settled year's poke that rebuilds only one chart
    weeks=info.get("weeks", 0),
    seconds=round(seconds, 1),
    # AOTY-164: which queue the record came from, and how long it waited there (SentTimestamp; a
    # continuation's wait is from its own send).
    queue=info.get("queue", "sync"),
    **({"queue_wait_s": info["queue_wait_s"]} if "queue_wait_s" in info else {}),
  )


def sync_user(msg, context, deps, info=None):
  """One sync. Returns "done", "partial", "not_found", "private" or "invalid".

  info, if given, gets "weeks" (weeks fetched) and "first_sync" (a clean first sync) for the
  run's EMF line.
  """
  info = {} if info is None else info
  username = str(msg.get("username") or "").strip().lower()
  if not USERNAME_RE.match(username):
    log.warning("invalid username in message; dropped")
    return "invalid"
  now = int(deps.clock())
  # Resolved once and pinned into continuations (_continue), so a sync running across the default
  # year's turnover (Feb 1 00:00 UTC) finishes the year it started (AOTY-116).
  year = int(msg.get("year") or default_year(now))
  info["year"] = year
  tag = _tag(username)

  user = _get_user(deps, username)
  mine = yf.view(user, year)  # this year's sync fields (AOTY-117); account fields as they are
  # Only the default year's sync writes the first-visit preview or counts as a first-sync timing.
  # Every year's sync starts a chart build (AOTY-119: each chart has its own path), carrying the
  # chart the request was for ({"year", "all"}, from the api), so a since-release chart is made.
  is_default = year == default_year(now)
  chart = msg.get("chart") if isinstance(msg.get("chart"), dict) else None

  def put(fields, remove=()):
    """Write this year's fields under its names (common/yearfields), account fields as they are."""
    gone = [yf.field(k, year) if k in yf.YEAR_FIELDS else k for k in remove]
    _update_user(deps, username, yf.fields(fields, year), remove=gone)

  calls_before = getattr(deps.lastfm, "calls", 0)
  profile = _profile_fields(deps, username, user, now)  # display name, and the registration year
  registered = profile.get("registered_year") or user.get("registered_year")
  loaded = _load_store(deps, username, year)
  store = loaded or core.new_store(year)
  if registered and year < registered and not store["weeks"]:
    core.empty_year(store, now)  # before the account existed: nothing to fetch, ever
  # The queue ticket the api handed out (AOTY-26) is used up when the sync starts, so the users
  # still waiting move up a place. A request for several years has one ticket, used by its first
  # message to start. The ticket is the main queue's place in line: a history sync (AOTY-164) never
  # uses it, since it can run beside the user's main-queue sync (FIFO groups are per queue) and would
  # otherwise move the line before that sync starts.
  ticket = None if info.get("history") else user.get("queue_ticket")
  use_ticket = ("queue_ticket",) if ticket is not None else ()

  if core.settled(store, now):
    # A past year that's final costs no Last.fm call at all (AOTY-117), but its top albums may still
    # need track counts (AOTY-36): one BatchGetItem, no Last.fm.
    sent, marked, counted = _queue_tracks(deps, store, now, chart)
    # AOTY-151: whether anything a chart reads changed. When nothing did, the poke says so and the
    # builder makes only the requested chart, not every indexed and group chart that reads this year.
    changed = (
      loaded is None
      or bool(counted)
      or bool(mine.get("error_code"))
      or not mine.get("sync_finished_at")
      or any(k in profile and profile[k] != user.get(k) for k in ("display_name", "registered_year"))
    )
    info["unchanged"] = not changed
    if loaded is None or sent or marked:
      _save_store(deps, username, store)  # a new empty pre-registration year, or the track marks
    if sent:
      deps.lambda_.invoke(FunctionName=deps.env["MB_FUNCTION"], InvocationType="Event", Payload=b"{}")
    progress = {"weeks_done": 0, "weeks_total": 0, **_progress_stats(store)}
    put({"state": "done", "progress": progress, "last_synced_at": now, "sync_finished_at": int(deps.clock()),
         "sync_started_at": now, **profile}, remove=("error_code", *use_ticket))  # fmt: skip
    if ticket is not None:
      _guard_add(deps, {"started": 1})
    info["settled"] = True
    log.info("sync %s year=%s settled: no Last.fm calls", tag, year)
    start_chart_build(deps, username, year, now, chart, unchanged=not changed)
    return "done"

  # The monthly full pass is the current year's: past years are final once settled.
  full = not core.is_past(store, now) and (
    bool(msg.get("full")) or core.wants_full_resync(mine.get("last_full_sync_at"), now)
  )
  full_since = core.full_pass_start(store, now) if full else None
  todo = core.weeks_to_fetch(store, core.ranges_for(store, now), full_since)
  # The status a page polls: weeks, plays and the running stats, written after every week (a
  # small users-row update; the store itself is still checkpointed every CHECKPOINT_EVERY).
  progress = {"weeks_done": 0, "weeks_total": len(todo), **_progress_stats(store)}
  started = {"state": "syncing", "progress": progress, "sync_started_at": now, **profile}
  first_page = None
  if is_default and not store.get("last_seen_uts") and not user.get("preview"):
    # A first sync: one page of recent tracks up front, so the page's cover wall (AOTY-24)
    # fills while the weeks are read. The cover harvest reuses it as its page 1.
    first_page = _first_recent_page(deps, username, year)
    if first_page is not None:
      started["preview"] = json.dumps({"wall": core.wall_from_tracks(first_page[0])}, separators=(",", ":"))
  put(started, remove=use_ticket)
  if ticket is not None:
    _guard_add(deps, {"started": 1})
  # A clean first sync (no earlier attempt, no other year) measures the job time a queue's wait is
  # estimated from.
  timed_first = (
    is_default and not store.get("last_seen_uts") and not mine.get("sync_started_at") and yf.is_new(user)
  )
  info["first_sync"] = timed_first
  log.info("sync %s year=%s full=%s ranges=%d", tag, year, full, len(todo))

  try:
    for i, (frm, to) in enumerate(todo, 1):
      if _low_on_time(context):
        _save_progress(deps, username, store, progress, year)
        log.info("sync %s out of time after %d/%d ranges", tag, i - 1, len(todo))
        return "partial"
      try:
        rows = core.fetch_range(
          lambda f, t: deps.lastfm.weekly_album_chart(username, f, t), frm, min(to, now),
          check=lambda: not _low_on_time(context),
        )  # fmt: skip
      except core.OutOfTime:
        # A whole past year is one range: none of it is kept, and a fresh message starts it again.
        _save_progress(deps, username, store, progress, year)
        log.info("sync %s out of time inside a range after %d/%d", tag, i - 1, len(todo))
        return "partial"
      core.merge_week(store, (frm, to), *core.chart_plays(rows), now)
      info["weeks"] = i
      progress.update(weeks_done=i, **_progress_stats(store))
      if i % CHECKPOINT_EVERY == 0:
        _save_progress(deps, username, store, progress, year)
      else:
        put({"progress": progress})
  except lastfm.LastfmError as e:
    terminal = _terminal_state(deps, username, e)
    if terminal is None:
      raise
    put(
      {
        "state": terminal,
        "error_code": str(e.code),
        "last_synced_at": now,
        "sync_finished_at": int(deps.clock()),
      }
    )
    log.info("sync %s stopped: %s (Last.fm %s)", tag, terminal, e.code)
    return terminal

  store.pop("full_started_at", None)  # the full pass is complete
  if store.get("ranges") != "year":
    # A past year's range charts carry no covers either way; its chart builder looks them up.
    _harvest_covers(deps, username, store, year, first_page, now)
  _save_store(deps, username, store)
  queued = _queue_for_mb(deps, store, now, chart)
  tracks_sent, marked, _ = _queue_tracks(deps, store, now, chart)
  queued += tracks_sent
  if queued or marked:
    _save_store(deps, username, store)  # queued_at / resolved / track marks
  if queued:
    deps.lambda_.invoke(FunctionName=deps.env["MB_FUNCTION"], InvocationType="Event", Payload=b"{}")
  progress.update(_progress_stats(store))
  # Before the chart build starts: it reads display_name, and the status API compares its
  # chart_built_at with sync_finished_at, so the finish must be recorded first.
  done = {"state": "done", "progress": progress, "last_synced_at": now, "sync_finished_at": int(deps.clock())}
  if full:
    done["last_full_sync_at"] = now
  if is_default and store.get("last_seen_uts"):
    done["last_seen_uts"] = store["last_seen_uts"]
  put(done, remove=("error_code",))
  if timed_first:
    _guard_add(deps, {"first_syncs": 1, "first_sync_seconds": max(1, done["sync_finished_at"] - now)})
  start_chart_build(deps, username, year, now, chart)
  log.info("sync %s year=%s done: %d ranges, %d plays, %d queued for mb, %d Last.fm calls",
           tag, year, len(todo), progress["plays"], queued, getattr(deps.lastfm, "calls", 0) - calls_before)  # fmt: skip
  return "done"


def start_chart_build(deps, username, year, now, chart=None, unchanged=False):
  """Ask the chart builder (AOTY-21) for this user's charts. Best effort: the sync is done.

  year: the listening year just synced; the builder rebuilds the charts that read it, plus `chart`
  ({"year", "all"}, the one the request was for: AOTY-119). requested_at lets it skip a repeated or
  retried event. A lost poke leaves the charts stale until the user's next sync.

  unchanged (AOTY-151): a settled year whose store and profile this sync didn't change. The poke
  carries "unchanged": true, and the builder makes only the requested chart (a group visit's: that
  group window), skipping the other indexed charts and groups that read the year.
  """
  payload = {"username": username, "year": year, "requested_at": now, **({"chart": chart} if chart else {})}
  if unchanged:
    payload["unchanged"] = True
  chartq.send_chart(deps.sqs, deps.env.get("CHART_QUEUE_URL"), payload)  # the chart queue (AOTY-144)


def _profile_fields(deps, username, user, now):
  """{display_name, display_name_at, registered_year} from user.getInfo, or {} when nothing's due.

  One call when the stored casing is missing or DISPLAY_NAME_MAX_AGE old, or the row has no
  registered_year yet (AOTY-117: no year before it is fetched). Best effort: a failure keeps what's
  stored (the chart falls back to the username; an unknown registration only means no clipping).
  """
  fresh = user.get("display_name") and now - (user.get("display_name_at") or 0) < DISPLAY_NAME_MAX_AGE
  if fresh and user.get("registered_year"):
    return {}
  try:
    profile = deps.lastfm.user_profile(username)
  except lastfm.LastfmError as e:
    log.warning("profile lookup failed: Last.fm %s", e.code)
    return {}
  if not profile:
    return {}
  out = {}
  name = profile.get("name")
  if name and name.lower() == username:  # never store a name that isn't this user's
    out.update(display_name=name, display_name_at=now)
  if profile.get("registered"):
    out["registered_year"] = time.gmtime(profile["registered"]).tm_year
  return out


# ---- Last.fm --------------------------------------------------------------------------


def _terminal_state(deps, username, err):
  """not_found / private when the error means "stop retrying this user", else None."""
  if err.code == lastfm.PRIVATE:
    return "private"
  # Last.fm has been known to return 6 for real users now and then; confirm before giving up.
  if err.code == lastfm.NOT_FOUND and not deps.lastfm.user_exists(username):
    return "not_found"
  return None


def _progress_stats(store):
  """plays (the store's year total) plus the running stats a first visit shows."""
  return {"plays": sum(core.year_plays(store).values()), **core.running_stats(store)}


def _first_recent_page(deps, username, year):
  """(tracks, total pages) of a first sync's newest scrobbles, or None. Best effort."""
  try:
    return deps.lastfm.recent_tracks(username, core.year_bounds(year)[0], page=1)
  except lastfm.LastfmError as e:
    log.warning("cover wall page failed: Last.fm %s", e.code)
    return None


def _harvest_covers(deps, username, store, year, first_page=None, now=None):
  """Fill covers from getRecentTracks and advance last_seen_uts. Best effort: never fails a sync.

  first_page: page 1 already fetched for a first sync's cover wall, so it isn't fetched twice.
  Bounded to the year (AOTY-117): a past year's harvest must not page through every later scrobble.
  """
  first = not store.get("last_seen_uts")
  start, end = core.year_bounds(year)
  frm = start if first else store["last_seen_uts"] + 1
  to = end if now is not None and end <= now else None
  if to is not None and frm >= to:
    return  # nothing of this year left to read
  max_pages = FIRST_COVER_PAGES if first else DELTA_COVER_PAGES
  try:
    for page in range(1, max_pages + 1):
      if page == 1 and first and first_page is not None:
        tracks, total = first_page
      else:
        tracks, total = deps.lastfm.recent_tracks(username, frm, page=page, **({"to": to} if to else {}))
      newest = core.newest_uts(tracks)
      if newest and newest > (store.get("last_seen_uts") or 0):
        store["last_seen_uts"] = newest
      core.apply_covers(store, tracks)
      if page >= total or not tracks or core.missing_top_covers(store) == 0:
        break
  except lastfm.LastfmError as e:
    log.warning("cover harvest stopped early: Last.fm %s", e.code)


# ---- mb lane --------------------------------------------------------------------------


def _queue_for_mb(deps, store, now, chart=None):
  """Send the store's unresolved albums to the mb lane: its top HOT_N to mb-hot, the rest to mb-cold.

  AOTY-163: only a store whose year is hot (config.hot_years: the default and current years, plus the
  year of the chart the request was for) uses mb-hot. Any other store (a since-release window's
  in-between years) sends everything to mb-cold, so a history never delays other users' top albums;
  nothing on its chart waits on those years' tops (chart_core.hot_keys skips them too)."""
  candidates = core.mb_candidates(store, now)
  if not candidates:
    return 0
  resolved = _resolved_keys(deps, candidates)
  for k in resolved:
    store["albums"][k]["resolved"] = True
  todo = [k for k in candidates if k not in resolved]
  chart_year = int(chart["year"]) if chart and chart.get("year") else store["year"]
  hot, cold = core.split_hot_cold(store, todo)
  if store["year"] not in hot_years(now, chart_year):
    hot, cold = [], hot + cold  # the top first, then the tail
  # Every message names the store's year: the lane counts tracks for an album dated the year a
  # message names, whatever the year and whichever queue (AOTY-36, AOTY-124), so a past year's tail
  # is counted in the same write that dates it.
  year = {"year": store["year"]}
  return _send(deps, deps.env["MB_HOT_URL"], hot, store, now, year) + _send(
    deps, deps.env["MB_COLD_URL"], cold, store, now, year
  )


def _queue_tracks(deps, store, now, chart=None):
  """Re-send albums dated this store's year that never had a track lookup (mbmatch.needs_tracks)
  as tracks_only (AOTY-36): the top HOT_N to mb-hot, the rest to mb-cold, so a waiting user's top
  albums keep priority (AOTY-124). On every sync, settled or not, and whatever the store's resolved
  marks, so a store synced before AOTY-36, a message lost to the DLQ, or an album dated by a message
  with no year all get their count. At most once per REQUEUE_AFTER per album.

  Which keys are read: core.tracks_candidates. A default- or current-year store checks its top
  HOT_N; any other year checks the whole store (AOTY-124), with each key's last check remembered.

  chart (AOTY-119): the chart the request was for. A since-release chart of X ranks albums dated X
  from every later year's store, so albums dated X count too, each message naming the album's own
  year (the lane's track-only path checks the item is dated the message's year).

  Returns (sent, marked, counted): messages sent and keys whose check was recorded (either changes
  the store), and keys newly seen with a count (`counted` set by this check: candidates never have
  it, so every checked key whose item has `tracks` flips). Only `counted` changes a chart's input
  (AOTY-151): a send or a re-check mark changes the store's bookkeeping, not what a chart ranks."""
  years = {store["year"]} | (
    {int(chart["year"])} if chart and chart.get("all") and chart.get("year") else set()
  )
  top_only = years <= {default_year(now), current_year(now)}
  keys = core.tracks_candidates(store, now, years, top_only)
  if not keys:
    return 0, 0, 0
  items = _album_years(deps, keys)
  counted = sum(1 for k, item in items.items() if "tracks" in item and k in store["albums"])
  marked = core.mark_tracks_checked(store, items, now)
  top = set(core.ranked_keys(store)[: core.HOT_N])
  sent = 0
  for y in sorted(years):
    todo = [k for k in keys if needs_tracks(items.get(k)) and items[k].get("year") == y]
    extra = {"year": y, "tracks_only": True}
    for url, part in ((deps.env["MB_HOT_URL"], [k for k in todo if k in top]),
                      (deps.env["MB_COLD_URL"], [k for k in todo if k not in top])):  # fmt: skip
      sent += _send(deps, url, part, store, now, extra, stamp="tracks_queued_at")
  return sent, marked, counted


def _resolved_keys(deps, keys):
  """The keys that already have an albums-table item (a year or a confirmed miss)."""
  table, found = deps.env["ALBUMS_TABLE"], set()
  for i in range(0, len(keys), BATCH_GET):
    pending = {
      table: {
        "Keys": [
          {"artist_key": {"S": a}, "title_key": {"S": t}} for a, t in map(split_key, keys[i : i + BATCH_GET])
        ],
        "ProjectionExpression": "artist_key, title_key",
      }
    }
    for attempt in range(RETRIES + 1):
      out = deps.ddb.batch_get_item(RequestItems=pending)
      for item in out.get("Responses", {}).get(table, []):
        found.add(join_key((item["artist_key"]["S"], item["title_key"]["S"])))
      pending = out.get("UnprocessedKeys") or {}
      if not pending:
        break
      if attempt == RETRIES:
        raise RuntimeError("BatchGetItem left unprocessed keys after retries")
      deps.sleep(0.2 * 2**attempt)
  return found


def _album_years(deps, keys):
  """key -> {"year", "tracks"?} for the keys that have an albums item ("year" is a reserved word)."""
  table, found = deps.env["ALBUMS_TABLE"], {}
  for i in range(0, len(keys), BATCH_GET):
    pending = {
      table: {
        "Keys": [
          {"artist_key": {"S": a}, "title_key": {"S": t}} for a, t in map(split_key, keys[i : i + BATCH_GET])
        ],
        "ProjectionExpression": "artist_key, title_key, #y, tracks",
        "ExpressionAttributeNames": {"#y": "year"},
      }
    }
    for attempt in range(RETRIES + 1):
      out = deps.ddb.batch_get_item(RequestItems=pending)
      for item in out.get("Responses", {}).get(table, []):
        plain = {}
        for attr in ("year", "tracks"):
          if attr in item:
            plain[attr] = int(item[attr]["N"]) if "N" in item[attr] else None
        found[join_key((item["artist_key"]["S"], item["title_key"]["S"]))] = plain
      pending = out.get("UnprocessedKeys") or {}
      if not pending:
        break
      if attempt == RETRIES:
        raise RuntimeError("BatchGetItem left unprocessed keys after retries")
      deps.sleep(0.2 * 2**attempt)
  return found


def _send(deps, queue_url, keys, store, now, extra=None, stamp="queued_at"):
  """SendMessageBatch in tens, retrying failed entries; stamps the store field named by stamp on each sent key. extra: fields
  added to every message (a hot message's year, AOTY-36)."""
  sent = 0
  for i in range(0, len(keys), SEND_BATCH):
    batch = {str(j): k for j, k in enumerate(keys[i : i + SEND_BATCH])}
    for attempt in range(RETRIES + 1):
      entries = [{"Id": j, "MessageBody": json.dumps({**_mb_message(store, k), **(extra or {})})}
                 for j, k in batch.items()]  # fmt: skip
      out = deps.sqs.send_message_batch(QueueUrl=queue_url, Entries=entries)
      for ok in out.get("Successful", []):
        store["albums"][batch[ok["Id"]]][stamp] = now
        sent += 1
      batch = {f["Id"]: batch[f["Id"]] for f in out.get("Failed", [])}
      if not batch:
        break
      if attempt == RETRIES:
        raise RuntimeError(f"SendMessageBatch failed for {len(batch)} entries after retries")
      deps.sleep(0.2 * 2**attempt)
  return sent


def _mb_message(store, key):
  artist_key, title_key = split_key(key)
  a = store["albums"][key]
  return {
    "artist_key": artist_key,
    "title_key": title_key,
    "artist": a.get("artist", ""),
    "album": a.get("album", ""),
    "mbid": a.get("mbid", ""),
  }


# ---- storage --------------------------------------------------------------------------


def store_key(username, year):
  return f"users/{username}/{year}/weeks.json.gz"


def _load_store(deps, username, year):
  try:
    obj = deps.s3.get_object(Bucket=deps.env["STORE_BUCKET"], Key=store_key(username, year))
  except Exception as e:
    if _error_code(e) in ("NoSuchKey", "404"):
      return None
    raise
  store = json.loads(gzip.decompress(obj["Body"].read()))
  if store.get("version") != core.STORE_VERSION:
    raise RuntimeError(f"unknown store version {store.get('version')!r}")
  return store


def _save_store(deps, username, store):
  body = gzip.compress(json.dumps(store, separators=(",", ":")).encode(), mtime=0)
  deps.s3.put_object(
    Bucket=deps.env["STORE_BUCKET"],
    Key=store_key(username, store["year"]),
    Body=body,
    ContentType="application/json",
    ContentEncoding="gzip",
  )


def _save_progress(deps, username, store, progress, year):
  _save_store(deps, username, store)
  _update_user(deps, username, {yf.field("progress", year): progress})


def _error_code(e):
  return str((getattr(e, "response", None) or {}).get("Error", {}).get("Code", ""))


# ---- users table ----------------------------------------------------------------------


def _av(v):
  """A Python value as a DynamoDB attribute value (the few types the users row uses)."""
  if isinstance(v, bool):
    return {"BOOL": v}
  if isinstance(v, int | float):
    return {"N": str(v)}
  if isinstance(v, dict):
    return {"M": {k: _av(x) for k, x in v.items()}}
  if v is None:
    return {"NULL": True}
  return {"S": str(v)}


def _get_user(deps, username):
  out = deps.ddb.get_item(TableName=deps.env["USERS_TABLE"], Key={"username": {"S": username}})
  item = out.get("Item") or {}
  return {k: int(v["N"]) if "N" in v else v.get("S") for k, v in item.items() if "N" in v or "S" in v}


def _update_user(deps, username, fields, remove=()):
  names, values, sets = {}, {}, []
  for i, (k, v) in enumerate(fields.items()):
    names[f"#s{i}"], values[f":s{i}"] = k, _av(v)
    sets.append(f"#s{i} = :s{i}")
  expr = "SET " + ", ".join(sets)
  if remove:
    for i, k in enumerate(remove):
      names[f"#r{i}"] = k
    expr += " REMOVE " + ", ".join(f"#r{i}" for i in range(len(remove)))
  deps.ddb.update_item(
    TableName=deps.env["USERS_TABLE"],
    Key={"username": {"S": username}},
    UpdateExpression=expr,
    ExpressionAttributeNames=names,
    ExpressionAttributeValues=values,
  )


def _guard_add(deps, counts):
  """ADD counts to the guard table's queue item (AOTY-26). Best effort: a lost count only skews
  the queue position or the wait estimate a little, never a sync."""
  names = {f"#c{i}": k for i, k in enumerate(counts)}
  values = {f":c{i}": {"N": str(v)} for i, v in enumerate(counts.values())}
  try:
    deps.ddb.update_item(
      TableName=deps.env["GUARD_TABLE"],
      Key={"id": {"S": "queue"}},
      UpdateExpression="ADD " + ", ".join(f"#c{i} :c{i}" for i in range(len(counts))),
      ExpressionAttributeNames=names,
      ExpressionAttributeValues=values,
    )
  except Exception:
    log.exception("could not update the queue counters")


def _mark_failed(deps, msg, err, state):
  username = str(msg.get("username") or "").strip().lower()
  if not USERNAME_RE.match(username):
    return
  try:
    year = int(msg.get("year") or default_year(int(deps.clock())))
    _update_user(deps, username, yf.fields({"state": state, "error_code": type(err).__name__}, year))
  except Exception:
    log.exception("could not mark %s as %s", _tag(username), state)


def retry_delay(receives):
  """Seconds before a failed message is retried: 60, 120, 240, 480 for receives 1-4."""
  return min(RETRY_BASE_S * 2 ** (max(receives, 1) - 1), RETRY_MAX_S)


def _set_visibility(deps, rec, seconds, queue_url=None):
  """queue_url: the queue the record came from (AOTY-164); a receipt handle is only good there."""
  try:
    deps.sqs.change_message_visibility(
      QueueUrl=queue_url or deps.env["SYNC_QUEUE_URL"],
      ReceiptHandle=rec["receiptHandle"],
      VisibilityTimeout=seconds,
    )
  except Exception:
    # The message still comes back, just after the queue's full visibility timeout.
    log.exception("could not change message visibility")


# ---- helpers --------------------------------------------------------------------------


def _low_on_time(context):
  return context is not None and context.get_remaining_time_in_millis() < TIME_MARGIN_MS


def _tag(username):
  """A short stable hash, so logs can follow one user without naming them."""
  if not username:
    return "-"
  return hashlib.sha256(str(username).lower().encode()).hexdigest()[:10]

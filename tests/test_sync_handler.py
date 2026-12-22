"""The sync worker handler (lambdas/sync/handler.py) against in-memory fakes of AWS and Last.fm."""

import calendar
import gzip
import importlib.util
import json
from collections import Counter
from pathlib import Path

import pytest

import sync_core as core
from common import lastfm
from common.albumkey import album_key, join_key

HANDLER = Path(__file__).resolve().parent.parent / "lambdas" / "sync" / "handler.py"
NOW = calendar.timegm((2026, 11, 21, 18, 0, 0))
YEAR_START = calendar.timegm((2026, 1, 1, 0, 0, 0))
ENV = {
  "USERS_TABLE": "users",
  "ALBUMS_TABLE": "albums",
  "GUARD_TABLE": "guard",
  "STORE_BUCKET": "store",
  "SYNC_QUEUE_URL": "q/sync",
  "MB_HOT_URL": "q/hot",
  "MB_COLD_URL": "q/cold",
  "MB_FUNCTION": "mb",
  "CHART_QUEUE_URL": "q/chart.fifo",  # chart requests go through its queue (AOTY-144)
}


@pytest.fixture(scope="module")
def h():
  spec = importlib.util.spec_from_file_location("sync_handler", HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


# ---- fakes ------------------------------------------------------------------------------


class Killed(Exception):
  """Stands in for the Lambda dying mid-run."""


def make_world(n_albums=200, seed_plays=None):
  """Deterministic scrobbles: album i gets n_albums - i plays spread over the year.

  Album 0 is a compilation (album artist "Various Artists", track artists vary), and two
  albums come as editions of one title, so grouping and edition merging are exercised.
  """
  scrobbles = []
  span = NOW - YEAR_START - 3600
  for i in range(n_albums):
    plays = (seed_plays or {}).get(i, n_albums - i)
    album = f"Album {i:03d}"
    artist = f"Artist {i % 37}"
    for p in range(plays):
      uts = YEAR_START + (i * 7919 + p * 104729) % span
      edition = " (Deluxe Edition)" if i == 5 and p % 2 else ""
      track_artist = f"Guest {p % 4}" if i == 0 else artist
      scrobbles.append({"uts": uts, "album_artist": "Various Artists" if i == 0 else artist,
                        "artist": track_artist, "album": album + edition})  # fmt: skip
  return scrobbles


def world_totals(scrobbles):
  return Counter(join_key(album_key(s["album_artist"], s["album"])) for s in scrobbles)


class FakeLastfm:
  def __init__(self, scrobbles, *, kill_after=None, chart_error=None, exists=True, display_name="AliCe",
               info_error=None, registered=calendar.timegm((2010, 6, 1, 0, 0, 0))):  # fmt: skip
    self.scrobbles = scrobbles
    self.kill_after, self.chart_error, self.exists = kill_after, chart_error, exists
    self.display_name, self.info_error, self.registered = display_name, info_error, registered
    self.recent_calls = []
    self.chart_calls, self.calls = [], 0

  def weekly_album_chart(self, user, frm, to):
    if self.chart_error is not None:
      raise lastfm.LastfmError(self.chart_error, "fake")
    if self.kill_after is not None and len(self.chart_calls) >= self.kill_after:
      raise Killed()
    self.chart_calls.append((frm, to))
    c = Counter((s["album_artist"], s["album"]) for s in self.scrobbles if frm <= s["uts"] < to)
    return [{"artist": {"#text": a}, "name": b, "mbid": "", "playcount": str(n)} for (a, b), n in c.items()]

  def recent_tracks(self, user, frm, page=1, limit=200, to=None):
    self.recent_calls.append((frm, to))
    rows = sorted(
      (s for s in self.scrobbles if s["uts"] >= frm and (to is None or s["uts"] < to)),
      key=lambda s: -s["uts"],
    )
    total = max(1, -(-len(rows) // limit))
    tracks = [
      {
        "artist": {"#text": s["artist"]},
        "album": {"#text": s["album"], "mbid": ""},
        "image": [{"size": "extralarge", "#text": f"https://img/{s['album']}.jpg"}],
        "date": {"uts": str(s["uts"])},
      }
      for s in rows[(page - 1) * limit : page * limit]
    ]
    if page == 1:
      tracks.insert(0, {"artist": {"#text": "X"}, "album": {"#text": "Now"}, "image": [],
                        "@attr": {"nowplaying": "true"}})  # fmt: skip
    return tracks, total

  def user_exists(self, user):
    return self.exists

  def user_info(self, user):
    self.info_calls = getattr(self, "info_calls", 0) + 1
    if self.info_error is not None:
      raise lastfm.LastfmError(self.info_error, "fake")
    return self.display_name if self.exists else None

  def user_profile(self, user):
    name = self.user_info(user)
    return {"name": name, "registered": self.registered} if name else None


class FakeS3:
  class NoSuchKey(Exception):
    response = {"Error": {"Code": "NoSuchKey"}}

  def __init__(self):
    self.objects, self.puts = {}, 0

  def get_object(self, Bucket, Key):
    if (Bucket, Key) not in self.objects:
      raise self.NoSuchKey()
    body = self.objects[(Bucket, Key)]

    class Body:
      def read(self):
        return body

    return {"Body": Body()}

  def put_object(self, Bucket, Key, Body, **kw):
    self.objects[(Bucket, Key)] = Body
    self.puts += 1

  def store(self, username="alice", year=2026):
    return json.loads(gzip.decompress(self.objects[("store", f"users/{username}/{year}/weeks.json.gz")]))


def _py(av):
  """A DynamoDB attribute value back to Python (the inverse of handler._av)."""
  (t, v), = av.items()  # fmt: skip
  if t == "M":
    return {k: _py(x) for k, x in v.items()}
  if t == "NULL":
    return None
  return {"S": str, "N": int, "BOOL": bool}[t](v)


class FakeDDB:
  def __init__(self, resolved=(), unprocessed_once=False):
    self.users, self.resolved = {}, set(resolved)
    self.items = {}  # key -> {"year": int | None, "tracks"?: int | None}: albums with more than a key (AOTY-36)
    self.unprocessed_once, self.batch_gets = unprocessed_once, 0
    self.guard = Counter()  # the guard table's queue item

  def get_item(self, TableName, Key):
    item = self.users.get(Key["username"]["S"])
    if item is None:
      return {}
    return {"Item": {k: {"N": str(v)} if isinstance(v, int) else {"S": str(v)} for k, v in item.items()
                     if isinstance(v, int | str)}}  # fmt: skip

  def update_item(
    self, TableName, Key, UpdateExpression, ExpressionAttributeNames, ExpressionAttributeValues
  ):
    if TableName == "guard":
      assert Key == {"id": {"S": "queue"}} and UpdateExpression.startswith("ADD ")
      for part in UpdateExpression.removeprefix("ADD ").split(", "):
        name, value = part.split(" ")
        self.guard[ExpressionAttributeNames[name]] += _py(ExpressionAttributeValues[value])
      return
    row = self.users.setdefault(Key["username"]["S"], {})
    sets, _, removes = UpdateExpression.removeprefix("SET ").partition(" REMOVE ")
    for part in sets.split(", "):
      name, value = part.split(" = ")
      row[ExpressionAttributeNames[name]] = _py(ExpressionAttributeValues[value])
    for name in filter(None, removes.split(", ")):
      row.pop(ExpressionAttributeNames[name], None)

  def batch_get_item(self, RequestItems):
    self.batch_gets += 1
    (table, req), = RequestItems.items()  # fmt: skip
    keys = req["Keys"]
    assert len(keys) <= 100
    if any(not v["S"] for k in keys for v in k.values()):
      # What real DynamoDB answered on staging (AOTY-18's first real sync).
      raise ValueError("ValidationException: key attribute cannot contain an empty string value")
    if self.unprocessed_once:
      self.unprocessed_once = False
      return {"Responses": {table: []}, "UnprocessedKeys": RequestItems}
    names = req.get("ExpressionAttributeNames", {})
    wanted = {names.get(a.strip(), a.strip()) for a in req.get("ProjectionExpression", "").split(",")}
    hits = []
    for k in keys:
      key = join_key((k["artist_key"]["S"], k["title_key"]["S"]))
      if key not in self.resolved and key not in self.items:
        continue
      out = dict(k)
      for attr, v in self.items.get(key, {}).items():  # only what the projection names
        if attr in wanted:
          out[attr] = {"NULL": True} if v is None else {"N": str(v)}
      hits.append(out)
    return {"Responses": {table: hits}, "UnprocessedKeys": {}}


class FakeSQS:
  def __init__(self, fail_sends=0, fail_entries_once=False):
    self.sent, self.visibility = {}, []
    self.fail_sends, self.fail_entries_once = fail_sends, fail_entries_once

  def send_message_batch(self, QueueUrl, Entries):
    assert len(Entries) <= 10
    if self.fail_sends:
      self.fail_sends -= 1
      raise Killed()
    failed = []
    if self.fail_entries_once:
      self.fail_entries_once = False
      failed, Entries = Entries[:1], Entries[1:]
    self.sent.setdefault(QueueUrl, []).extend(json.loads(e["MessageBody"]) for e in Entries)
    return {"Successful": [{"Id": e["Id"]} for e in Entries], "Failed": [{"Id": e["Id"]} for e in failed]}

  def change_message_visibility(self, **kw):
    self.visibility.append(kw)

  def send_message(self, **kw):
    if kw.get("QueueUrl") == "q/chart.fifo":  # a chart request (AOTY-144): one group, never content-deduped
      assert kw["MessageGroupId"] == "charts" and kw["MessageDeduplicationId"]
      self.charts = getattr(self, "charts", []) + [json.loads(kw["MessageBody"])]
      return
    if self.fail_sends:
      self.fail_sends -= 1
      raise Killed()
    self.singles = getattr(self, "singles", []) + [kw]

  def all_sent(self):
    return [join_key((m["artist_key"], m["title_key"])) for msgs in self.sent.values() for m in msgs]


class FakeLambda:
  def __init__(self, fail=False):
    self.all, self.fail = [], fail

  def invoke(self, **kw):
    if self.fail:
      raise RuntimeError("invoke failed")
    self.all.append(kw)

  @property
  def invokes(self):
    """The mb lane pokes."""
    return [kw for kw in self.all if kw["FunctionName"] == "mb"]

  @property
  def charts(self):
    """Chart requests: through the chart queue since AOTY-144 (the Env links its SQS here)."""
    return list(getattr(self.sqs, "charts", [])) if getattr(self, "sqs", None) is not None else []


class Context:
  def __init__(self, remaining):
    self.remaining = list(remaining)

  def get_remaining_time_in_millis(self):
    return self.remaining.pop(0) if len(self.remaining) > 1 else self.remaining[0]


class Env:
  """One fake AWS account, reused across syncs; a fresh FakeLastfm per run."""

  def __init__(self, h, scrobbles, ddb=None, sqs=None, env=None):
    self.h, self.scrobbles, self.env = h, scrobbles, env or ENV
    self.s3, self.ddb, self.sqs, self.lam = FakeS3(), ddb or FakeDDB(), sqs or FakeSQS(), FakeLambda()
    self.lam.sqs = self.sqs  # the chart queue's requests read through lam.charts (AOTY-144)
    self.now = NOW

  def deps(self, fm):
    return self.h.Deps(s3=self.s3, ddb=self.ddb, sqs=self.sqs, lambda_=self.lam, lastfm_client=fm,
                       env=self.env, clock=lambda: self.now, sleep=lambda s: None)  # fmt: skip

  def run(self, msg=None, context=None, **fm_kw):
    fm = FakeLastfm(self.scrobbles, **fm_kw)
    result = self.h.sync_user(msg or {"username": "Alice"}, context, self.deps(fm))
    return result, fm

  def record(self, msg=None, receives=1, **fm_kw):
    fm = FakeLastfm(self.scrobbles, **fm_kw)
    rec = {"messageId": "m1", "receiptHandle": "r1", "body": json.dumps(msg or {"username": "alice"}),
           "attributes": {"ApproximateReceiveCount": str(receives)}}  # fmt: skip
    return self.h.handler({"Records": [rec]}, None, self.deps(fm)), fm


# ---- tests ------------------------------------------------------------------------------


def test_first_sync_backfills_the_year_and_matches_counted_scrobbles(h):
  scrobbles = make_world()
  env = Env(h, scrobbles)
  result, fm = env.run()
  assert result == "done"
  assert len(fm.chart_calls) == 47
  store = env.s3.store()
  assert len(store["weeks"]) == 47
  assert core.year_plays(store) == world_totals(scrobbles)
  # The compilation is one album under its album artist, and the editions are one key.
  assert join_key(("various artists", "album 000")) in store["albums"]
  assert join_key(("artist 5", "album 005")) in store["albums"]
  user = env.ddb.users["alice"]
  assert user["state"] == "done" and user["last_full_sync_at"] == NOW
  assert user["progress"] == {
    "weeks_done": 47, "weeks_total": 47, "plays": len(scrobbles), "albums": 200,
    "top_artist": "Various Artists", "top_album": "Album 000", "top_plays": 200,
  }  # fmt: skip
  assert user["last_seen_uts"] == max(s["uts"] for s in scrobbles)


def test_first_sync_queues_unresolved_albums_top_150_hot_and_pokes_mb_once(h):
  env = Env(h, make_world(), ddb=FakeDDB(resolved={join_key(("artist 1", "album 001"))}))
  env.run()
  hot, cold = env.sqs.sent["q/hot"], env.sqs.sent["q/cold"]
  ranked = core.ranked_keys(env.s3.store())
  assert [join_key((m["artist_key"], m["title_key"])) for m in hot] == [
    k for k in ranked[:150] if k != ranked[1]
  ]
  assert len(cold) == 50
  assert hot[0]["album"] == "Album 000" and hot[0]["artist"] == "Various Artists"
  assert len(env.lam.invokes) == 1 and env.lam.invokes[0]["InvocationType"] == "Event"
  assert env.s3.store()["albums"][ranked[1]]["resolved"] is True


def test_a_second_sync_fetches_only_the_refresh_window_and_queues_nothing_new(h):
  env = Env(h, make_world())
  env.run()
  sent = len(env.sqs.all_sent())
  env.now += 3600
  result, fm = env.run()
  assert result == "done"
  assert len(fm.chart_calls) == 4  # current week + last 3 closed
  assert len(env.sqs.all_sent()) == sent
  assert len(env.lam.invokes) == 1
  assert (
    "last_full_sync_at" not in env.ddb.users["alice"] or env.ddb.users["alice"]["last_full_sync_at"] == NOW
  )


def test_new_scrobbles_land_in_the_current_week(h):
  scrobbles = make_world()
  env = Env(h, scrobbles)
  env.run()
  env.now += 3600
  scrobbles.append({"uts": NOW + 60, "album_artist": "New", "artist": "New", "album": "Fresh"})
  env.run()
  assert core.year_plays(env.s3.store())[join_key(("new", "fresh"))] == 1
  assert env.sqs.all_sent()[-1] == join_key(("new", "fresh"))


def test_killing_a_backfill_partway_and_rerunning_gives_the_same_totals(h):
  scrobbles = make_world()
  clean = Env(h, scrobbles)
  clean.run()
  env = Env(h, scrobbles)
  with pytest.raises(Killed):
    env.run(kill_after=20)
  assert len(env.s3.store()["weeks"]) == 16  # checkpoints after weeks 8 and 16
  result, fm = env.run()
  assert result == "done"
  assert len(fm.chart_calls) == 47 - 16  # resumed, not restarted
  assert core.year_plays(env.s3.store()) == core.year_plays(clean.s3.store())
  assert "full_started_at" not in env.s3.store()


def test_a_kill_between_the_store_write_and_mb_queueing_still_queues_each_album_once(h):
  env = Env(h, make_world(), sqs=FakeSQS(fail_sends=1))
  with pytest.raises(Killed):
    env.run()
  env.run()
  sent = env.sqs.all_sent()
  assert len(sent) == len(set(sent)) == 200


def test_failed_batch_entries_and_unprocessed_keys_are_retried(h):
  env = Env(h, make_world(20), ddb=FakeDDB(unprocessed_once=True), sqs=FakeSQS(fail_entries_once=True))
  assert env.run()[0] == "done"
  assert sorted(env.sqs.all_sent()) == sorted(world_totals(env.scrobbles))


def test_low_time_checkpoints_and_redelivers_at_once(h):
  env = Env(h, make_world(20))
  # Two time checks a range: the loop's, and fetch_range's before its call (AOTY-117).
  result, fm = env.run(context=Context([900_000] * 20 + [30_000]))
  assert result == "partial"
  assert len(fm.chart_calls) == 10
  assert len(env.s3.store()["weeks"]) == 10
  assert env.ddb.users["alice"]["progress"]["weeks_done"] == 10


def _partial(weeks):
  def run(msg, ctx, deps, info=None):
    if info is not None:
      info["weeks"] = weeks
    return "partial"

  return run


def test_partial_with_progress_continues_in_a_fresh_message(h, monkeypatch):
  # AOTY-46: re-receiving the same message counted every continuation toward the DLQ.
  env = Env(h, make_world(20))
  monkeypatch.setattr(h, "sync_user", _partial(weeks=12))
  out, _ = env.record(msg={"username": "alice", "full": True})
  assert out == {"batchItemFailures": []}  # this message is deleted
  assert env.sqs.visibility == []
  (sent,) = env.sqs.singles
  assert sent["QueueUrl"] == "q/sync" and sent["MessageGroupId"] == "alice"
  assert json.loads(sent["MessageBody"]) == {"username": "alice", "full": True, "continuation": 1}
  assert sent["MessageDeduplicationId"].startswith("alice-cont-1-")


def test_continuations_count_up_and_stop_at_the_cap(h, monkeypatch):
  env = Env(h, make_world(20))
  monkeypatch.setattr(h, "sync_user", _partial(weeks=1))
  env.record(msg={"username": "alice", "continuation": 4})
  assert json.loads(env.sqs.singles[-1]["MessageBody"])["continuation"] == 5
  out, _ = env.record(msg={"username": "alice", "continuation": h.MAX_CONTINUATIONS})
  assert out == {"batchItemFailures": [{"itemIdentifier": "m1"}]}  # re-received, DLQ-bounded
  assert len(env.sqs.singles) == 1


def test_partial_without_progress_or_a_failed_send_re_receives(h, monkeypatch):
  env = Env(h, make_world(20))
  monkeypatch.setattr(h, "sync_user", _partial(weeks=0))
  out, _ = env.record()
  assert out == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
  assert env.sqs.visibility == [{"QueueUrl": "q/sync", "ReceiptHandle": "r1", "VisibilityTimeout": 0}]

  env.sqs.fail_sends = 1
  monkeypatch.setattr(h, "sync_user", _partial(weeks=3))
  out, _ = env.record()
  assert out == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
  assert not getattr(env.sqs, "singles", [])


def _emf_lines(capsys):
  # The sync line declares no metric since AOTY-170 (no alarm reads it), so it has no "_aws".
  return [json.loads(x) for x in capsys.readouterr().out.splitlines() if '"source":"sync"' in x]


class CountingLastfm(FakeLastfm):
  """Counts chart calls the way lastfm.Client.calls does: a running total for the container."""

  def weekly_album_chart(self, user, frm, to):
    self.calls += 1
    return super().weekly_album_chart(user, frm, to)


def test_each_record_emits_one_metric_line_with_this_syncs_calls_only(h, capsys):
  env = Env(h, make_world(5))
  fm = CountingLastfm(env.scrobbles)
  fm.calls = 100  # a warm container's earlier syncs
  rec = {"messageId": "m1", "receiptHandle": "r1", "body": json.dumps({"username": "alice"}),
         "attributes": {"ApproximateReceiveCount": "1"}}  # fmt: skip
  h.handler({"Records": [rec]}, None, env.deps(fm))
  (line,) = _emf_lines(capsys)
  assert line["outcome"] == "done" and line["SyncsDone"] == 1 and line["SyncFailures"] == 0
  assert line["LastfmCalls"] == fm.calls - 100 > 0
  assert line["first_sync"] is True and line["weeks"] == 47
  assert "_aws" not in line  # plain fields for the dashboard's Logs Insights widgets (AOTY-170)
  assert "alice" not in json.dumps(line)


def test_failed_and_terminal_records_are_counted_by_outcome(h, capsys):
  env = Env(h, make_world(5))
  env.record(chart_error=lastfm.NOT_FOUND, exists=True)  # unconfirmed: a failure, retried
  env.record(chart_error=lastfm.PRIVATE)
  env.record(msg={"username": "!!"})
  outcomes = [(x["outcome"], x["SyncsDone"], x["SyncFailures"]) for x in _emf_lines(capsys)]
  assert outcomes == [("failed", 0, 1), ("private", 0, 0), ("invalid", 0, 0)]


def test_confirmed_not_found_and_private_users_are_marked_and_not_retried(h):
  env = Env(h, make_world(5))
  out, _ = env.record(chart_error=lastfm.NOT_FOUND, exists=False)
  assert out == {"batchItemFailures": []}
  assert env.ddb.users["alice"]["state"] == "not_found"
  assert env.ddb.users["alice"]["error_code"] == "6"
  out, _ = env.record(chart_error=lastfm.PRIVATE)
  assert out == {"batchItemFailures": []}
  assert env.ddb.users["alice"]["state"] == "private"


def test_an_unconfirmed_not_found_is_retried(h):
  env = Env(h, make_world(5))
  out, _ = env.record(chart_error=lastfm.NOT_FOUND, exists=True)
  assert out == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
  assert env.ddb.users["alice"]["state"] == "retrying"


def test_a_failed_sync_is_retried_within_minutes_not_after_the_visibility_timeout(h):
  env = Env(h, make_world(5))
  for receives in (1, 2, 3, 4):
    env.record(receives=receives, chart_error=16)
    assert env.ddb.users["alice"]["state"] == "retrying"
  assert [v["VisibilityTimeout"] for v in env.sqs.visibility] == [60, 120, 240, 480]
  assert {v["ReceiptHandle"] for v in env.sqs.visibility} == {"r1"}


def test_the_last_receive_marks_the_user_as_errored_before_the_dlq(h):
  env = Env(h, make_world(5))
  out, _ = env.record(receives=5, chart_error=16)
  assert out == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
  assert env.ddb.users["alice"]["state"] == "error"
  assert env.sqs.visibility == []  # off to the DLQ; no point shortening the wait


def test_all_punctuation_titles_and_artists_are_keyed_and_queued(h):
  # The staging crash: an album titled "( )" normalized to an empty title_key.
  scrobbles = make_world(5) + [
    {"uts": NOW - 3 * 86400, "album_artist": "Sigur Rós", "artist": "Sigur Rós", "album": "( )"},
    {"uts": NOW - 3 * 86400, "album_artist": "!!!", "artist": "!!!", "album": "Shake the Shudder"},
  ]
  env = Env(h, scrobbles)
  assert env.run()[0] == "done"
  sent = env.sqs.all_sent()
  assert join_key(("sigur rós", "( )")) in sent
  assert join_key(("!!!", "shake the shudder")) in sent


def test_a_store_written_before_the_fix_still_syncs(h):
  env = Env(h, make_world(5))
  env.run()
  store = env.s3.store()
  legacy = join_key(("sigur rós", ""))
  week = next(iter(store["weeks"].values()))
  week["plays"][legacy] = 3
  store["albums"][legacy] = {"artist": "Sigur Rós", "album": "( )", "mbid": "", "image": ""}
  env.s3.put_object(Bucket="store", Key="users/alice/2026/weeks.json.gz",
                    Body=gzip.compress(json.dumps(store).encode()))  # fmt: skip
  env.now += 8 * 86400
  assert env.run()[0] == "done"
  assert legacy not in env.sqs.all_sent()


def test_a_new_request_retries_a_user_marked_not_found(h):
  env = Env(h, make_world(5))
  env.record(chart_error=lastfm.NOT_FOUND, exists=False)
  out, _ = env.record()
  assert out == {"batchItemFailures": []}
  assert env.ddb.users["alice"]["state"] == "done"
  assert "error_code" not in env.ddb.users["alice"]


def test_invalid_usernames_are_dropped_without_writes(h):
  env = Env(h, make_world(5))
  out, _ = env.record(msg={"username": "../etc"})
  assert out == {"batchItemFailures": []}
  assert env.ddb.users == {} and env.s3.objects == {}


def test_a_name_starting_with_an_underscore_is_synced(h):
  # AOTY-80: older Last.fm accounts such as "_korps_" start with "_"; they used to be dropped.
  env = Env(h, make_world(5))
  out, _ = env.record(msg={"username": "_korps_"})
  assert out == {"batchItemFailures": []}
  assert env.ddb.users["_korps_"]["state"] == "done"


def test_covers_come_from_recent_tracks(h):
  env = Env(h, make_world(20))
  env.run()
  albums = env.s3.store()["albums"]
  assert albums[join_key(("artist 3", "album 003"))]["image"] == "https://img/Album 003.jpg"
  # Compilation scrobbles carry track artists, so it waits for AOTY-21's fallback.
  assert albums[join_key(("various artists", "album 000"))]["image"] == ""


def test_the_year_is_a_parameter(h):
  env = Env(h, make_world(5))
  env.now = calendar.timegm((2027, 1, 20, 0, 0, 0))
  result, fm = env.run(msg={"username": "alice", "year": 2026})
  assert result == "done"
  assert fm.chart_calls[-1][1] == calendar.timegm((2027, 1, 1, 0, 0, 0))
  assert ("store", "users/alice/2026/weeks.json.gz") in env.s3.objects


# ---- chart builder hook (AOTY-21) ---------------------------------------------------------


def test_a_sync_starts_one_chart_build_with_its_time(h):
  env = Env(h, make_world(5))
  env.run(msg={"username": "Alice"})
  assert env.lam.charts == [{"username": "alice", "year": 2026, "requested_at": NOW}]
  # Through the chart queue (AOTY-144), never an invoke of the chart function.
  assert [kw for kw in env.lam.all if kw["FunctionName"] == "chart"] == []


def test_a_failed_chart_poke_doesnt_fail_the_sync(h):
  env = Env(h, make_world(5))
  env.ddb.resolved = set(world_totals(make_world(5)))  # nothing for mb, so only chart is asked
  send = env.sqs.send_message

  def failing(**kw):
    if kw.get("QueueUrl") == "q/chart.fifo":
      raise RuntimeError("SQS down")
    return send(**kw)

  env.sqs.send_message = failing
  result, _ = env.run()
  assert result == "done"
  assert env.ddb.users["alice"]["state"] == "done"


def test_the_display_name_is_stored_before_the_chart_build(h):
  env = Env(h, make_world(5))
  _, fm = env.run()
  user = env.ddb.users["alice"]
  assert user["display_name"] == "AliCe" and user["display_name_at"] == NOW
  assert fm.info_calls == 1


def test_the_display_name_is_refreshed_monthly_not_every_sync(h):
  env = Env(h, make_world(5))
  env.run()
  env.now += 3600
  _, fm = env.run()
  assert getattr(fm, "info_calls", 0) == 0
  env.now += h.DISPLAY_NAME_MAX_AGE
  _, fm = env.run(display_name="ALICE")
  assert fm.info_calls == 1 and env.ddb.users["alice"]["display_name"] == "ALICE"


def test_a_failed_or_foreign_display_name_isnt_stored(h):
  env = Env(h, make_world(5))
  result, _ = env.run(info_error=16)
  assert result == "done" and "display_name" not in env.ddb.users["alice"]
  env.now += 3600
  env.run(display_name="mallory")
  assert "display_name" not in env.ddb.users["alice"]


# ---- status fields (AOTY-22) ------------------------------------------------------------


def test_the_finish_is_recorded_before_the_chart_build_starts(h):
  env = Env(h, make_world(5))
  seen = []
  send = env.sqs.send_message

  def spy(**kw):
    if kw.get("QueueUrl") == "q/chart.fifo":
      seen.append(dict(env.ddb.users["alice"]))
    return send(**kw)

  env.sqs.send_message = spy
  env.run()
  (row,) = seen
  assert row["state"] == "done" and row["sync_finished_at"] == NOW and row["display_name"] == "AliCe"


def test_plays_grow_at_checkpoints_and_start_from_the_store(h):
  scrobbles = make_world()
  env = Env(h, scrobbles)
  checkpoints = []
  update = env.ddb.update_item

  def spy(**kw):
    update(**kw)
    p = env.ddb.users.get("alice", {}).get("progress")
    if p:
      checkpoints.append(p["plays"])

  env.ddb.update_item = spy
  env.run()
  assert checkpoints[0] == 0  # a new store
  assert checkpoints == sorted(checkpoints) and len(set(checkpoints)) > 2
  assert checkpoints[-1] == len(scrobbles)
  env.now += 3600
  checkpoints.clear()
  env.run()
  assert checkpoints[0] == len(scrobbles)  # a return sync starts from what's stored, not 0


def test_progress_is_written_after_every_week(h):
  env = Env(h, make_world(20))
  seen = []
  update = env.ddb.update_item

  def spy(**kw):
    update(**kw)
    p = env.ddb.users.get("alice", {}).get("progress")
    if p and (not seen or seen[-1] != p["weeks_done"]):
      seen.append(p["weeks_done"])

  env.ddb.update_item = spy
  env.run()
  assert seen == list(range(48))


# ---- first-visit cover wall (AOTY-24) -----------------------------------------------------


def _recent_calls(fm):
  original = fm.recent_tracks
  fm.recent_pages = []

  def spy(user, frm, page=1, limit=200):
    fm.recent_pages.append(page)
    return original(user, frm, page=page, limit=limit)

  fm.recent_tracks = spy


def test_a_first_sync_writes_the_wall_before_reading_weeks(h):
  scrobbles = make_world(80)
  env = Env(h, scrobbles)
  rows_at_first_week = []
  fm = FakeLastfm(scrobbles)
  chart = fm.weekly_album_chart

  def spy(user, frm, to):
    if not rows_at_first_week:
      rows_at_first_week.append(dict(env.ddb.users["alice"]))
    return chart(user, frm, to)

  fm.weekly_album_chart = spy
  _recent_calls(fm)
  h.sync_user({"username": "alice"}, None, env.deps(fm))
  row = rows_at_first_week[0]
  wall = json.loads(row["preview"])["wall"]
  assert 0 < len(wall) <= core.WALL_N
  newest = max(scrobbles, key=lambda s: s["uts"])
  assert wall[0]["album"] == newest["album"] and wall[0]["art"] == f"https://img/{newest['album']}.jpg"
  assert fm.recent_pages.count(1) == 1  # the harvest reused the wall's page


def test_a_partial_first_sync_doesnt_fetch_the_wall_twice(h):
  env = Env(h, make_world(20))
  env.run(context=Context([900_000] * 5 + [30_000]))
  wall = env.ddb.users["alice"]["preview"]
  fm = FakeLastfm(env.scrobbles)
  _recent_calls(fm)
  assert h.sync_user({"username": "alice"}, None, env.deps(fm)) == "done"
  assert fm.recent_pages[0] == 1 and fm.recent_pages.count(1) == 1  # only the harvest's own
  assert env.ddb.users["alice"]["preview"] == wall


def test_a_return_sync_writes_no_wall(h):
  env = Env(h, make_world(20))
  env.run()
  env.ddb.users["alice"].pop("preview")  # as the chart builder does once a chart ranks albums
  env.now += 3600
  env.run()
  assert "preview" not in env.ddb.users["alice"]


def test_a_failed_wall_page_doesnt_fail_the_sync(h):
  env = Env(h, make_world(20))
  fm = FakeLastfm(env.scrobbles)
  calls = []

  def flaky(user, frm, page=1, limit=200):
    calls.append(page)
    if len(calls) == 1:
      raise lastfm.LastfmError(16, "fake")
    return FakeLastfm(env.scrobbles).recent_tracks(user, frm, page=page, limit=limit)

  fm.recent_tracks = flaky
  assert h.sync_user({"username": "alice"}, None, env.deps(fm)) == "done"
  assert "preview" not in env.ddb.users["alice"]
  assert env.ddb.users["alice"]["last_seen_uts"]  # the harvest still ran


def test_a_terminal_stop_records_the_finish(h):
  env = Env(h, make_world(5))
  env.run(chart_error=lastfm.PRIVATE)
  row = env.ddb.users["alice"]
  assert row["state"] == "private" and row["sync_finished_at"] == NOW


# ---- queue tickets and the measured wait (AOTY-26) ---------------------------------------


def test_starting_a_sync_uses_up_its_queue_ticket_once(h):
  env = Env(h, make_world(5))
  env.ddb.users["alice"] = {"username": "alice", "state": "queued", "queue_ticket": 41}
  env.run()
  assert "queue_ticket" not in env.ddb.users["alice"] and env.ddb.guard["started"] == 1
  env.now += 3600
  env.run()  # no ticket this time (say a direct invoke): nothing counted
  assert env.ddb.guard["started"] == 1


def test_a_clean_first_sync_records_its_time(h):
  env = Env(h, make_world(5))
  env.run()
  assert env.ddb.guard["first_syncs"] == 1 and env.ddb.guard["first_sync_seconds"] >= 1
  env.now += 3600
  env.run()  # a return sync isn't a first sync
  assert env.ddb.guard["first_syncs"] == 1


def test_a_resumed_first_sync_isnt_timed(h):
  env = Env(h, make_world(20))
  assert env.run(context=Context([900_000] * 5 + [30_000]))[0] == "partial"
  assert env.run()[0] == "done"
  assert env.ddb.guard["first_syncs"] == 0  # only the tail would have been timed


def test_counter_trouble_never_fails_a_sync(h):
  class Broken(FakeDDB):
    def update_item(self, TableName, **kw):
      if TableName == "guard":
        raise RuntimeError("DynamoDB down")
      return super().update_item(TableName, **kw)

  env = Env(h, make_world(5), ddb=Broken())
  env.ddb.users["alice"] = {"username": "alice", "state": "queued", "queue_ticket": 3}
  assert env.run()[0] == "done"


# ---- the year from the clock (AOTY-116) ------------------------------------------------------


def test_a_message_with_no_year_syncs_the_default_year_and_says_which(h):
  env = Env(h, make_world(5))
  env.now = calendar.timegm((2027, 1, 31, 23, 59, 0))  # a minute before the default turns over
  info = {}
  h.sync_user({"username": "alice"}, None, env.deps(FakeLastfm(env.scrobbles)), info)
  assert info["year"] == 2026
  assert ("store", "users/alice/2026/weeks.json.gz") in env.s3.objects


def test_a_continuation_carries_the_year_it_started_across_the_cutoff(h, monkeypatch):
  env = Env(h, make_world(5))
  env.now = calendar.timegm((2027, 1, 31, 23, 59, 0))

  def run(msg, ctx, deps, info=None):
    info["year"], info["weeks"] = 2026, 3  # resolved before Feb 1 00:00 UTC
    return "partial"

  monkeypatch.setattr(h, "sync_user", run)
  env.record(msg={"username": "alice"})
  assert json.loads(env.sqs.singles[-1]["MessageBody"]) == {
    "username": "alice",
    "year": 2026,
    "continuation": 1,
  }


# ---- any listening year (AOTY-117) ------------------------------------------------------------

Y2019 = calendar.timegm((2019, 1, 1, 0, 0, 0))


def world_2019(n=30):
  """make_world's scrobbles moved back into 2019, plus a few 2026 ones that must not count."""
  shift = YEAR_START - Y2019
  past = [{**s, "uts": s["uts"] - shift} for s in make_world(n)]
  return past + make_world(3)


def test_a_past_year_is_one_range_under_its_own_fields_and_matches_its_scrobbles(h):
  scrobbles = world_2019()
  env = Env(h, scrobbles)
  result, fm = env.run(msg={"username": "alice", "year": 2019})
  assert result == "done"
  assert fm.chart_calls == [(Y2019, calendar.timegm((2020, 1, 1, 0, 0, 0)))]  # one whole-year range
  store = env.s3.store(year=2019)
  assert store["ranges"] == "year"
  in_2019 = [s for s in scrobbles if s["uts"] < YEAR_START]
  assert core.year_plays(store) == world_totals(in_2019)
  user = env.ddb.users["alice"]
  assert user["state_2019"] == "done" and user["last_synced_at_2019"] == NOW
  assert "state" not in user and "last_synced_at" not in user  # 2026's fields are untouched
  assert user["registered_year"] == 2010
  assert [c["year"] for c in env.lam.charts] == [2019]  # AOTY-119: every year's sync pokes the builder
  assert fm.recent_calls == []  # no cover harvest for a past year's range store


def test_a_settled_past_year_costs_no_last_fm_call(h):
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019})
  result, fm = env.run(msg={"username": "alice", "year": 2019})
  assert result == "done" and fm.chart_calls == [] and fm.calls == 0
  assert env.ddb.users["alice"]["state_2019"] == "done"


def test_a_past_year_inside_the_settle_window_is_fetched_again(h):
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019})
  store = env.s3.store(year=2019)
  bucket = store["weeks"][str(Y2019)]
  bucket["fetched_at"] = bucket["to"] + core.SETTLE - 1  # the positive control
  env.s3.objects[("store", "users/alice/2019/weeks.json.gz")] = gzip.compress(json.dumps(store).encode())
  _, fm = env.run(msg={"username": "alice", "year": 2019})
  assert len(fm.chart_calls) == 1


def test_a_year_before_registration_is_empty_and_settled_without_a_call(h):
  env = Env(h, world_2019())
  env.ddb.users["alice"] = {"username": "alice", "registered_year": 2021, "display_name": "AliCe",
                            "display_name_at": NOW}  # fmt: skip
  result, fm = env.run(msg={"username": "alice", "year": 2019})
  assert result == "done" and fm.chart_calls == [] and getattr(fm, "info_calls", 0) == 0
  assert core.year_plays(env.s3.store(year=2019)) == {}
  assert env.ddb.users["alice"]["state_2019"] == "done"


def test_a_past_year_out_of_time_inside_its_range_keeps_nothing_and_continues(h):
  env = Env(h, world_2019())
  # The loop's check passes, then fetch_range's check before its one call says there's no time.
  result, fm = env.run(msg={"username": "alice", "year": 2019}, context=Context([900_000, 30_000]))
  assert result == "partial" and fm.chart_calls == []
  assert core.year_plays(env.s3.store(year=2019)) == {}


def test_a_past_year_never_writes_the_first_visit_wall_or_uses_the_monthly_full_pass(h):
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019, "full": True})
  user = env.ddb.users["alice"]
  assert "preview" not in user and "last_full_sync_at_2019" not in user


def test_a_failed_past_year_marks_only_its_own_state(h, monkeypatch):
  env = Env(h, make_world(5))
  monkeypatch.setattr(h, "sync_user", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
  env.record(msg={"username": "alice", "year": 2019})
  user = env.ddb.users["alice"]
  assert user["state_2019"] == "retrying" and "state" not in user


# ---- track counts for any year (AOTY-36) -------------------------------------------------------


def key_2019(i):
  return join_key(album_key(f"Artist {i % 37}", f"Album {i:03d}"))


def test_hot_and_cold_messages_both_carry_the_year(h):
  """AOTY-124: a past year's tail is counted in the same write that dates it, so cold names the year too."""
  env = Env(h, world_2019(200))
  env.run(msg={"username": "alice", "year": 2019})
  hot, cold = env.sqs.sent["q/hot"], env.sqs.sent.get("q/cold", [])
  assert hot and cold
  assert all(m["year"] == 2019 and "tracks_only" not in m for m in hot + cold)


def test_a_store_outside_the_hot_years_sends_its_top_cold_too(h):
  """AOTY-163: a 2019 store synced for a 2017/all chart is neither the chart's year nor the default or
  current year, so its top 150 waits in mb-cold behind no one; before, it went to mb-hot and delayed
  every other user's top albums for the length of a history."""
  env = Env(h, world_2019(200))
  env.run(msg={"username": "alice", "year": 2019, "chart": {"year": 2017, "all": True}})
  hot = [m for m in env.sqs.sent.get("q/hot", []) if not m.get("tracks_only")]
  cold = [m for m in env.sqs.sent.get("q/cold", []) if not m.get("tracks_only")]
  assert hot == [] and len(cold) == 200 and all(m["year"] == 2019 for m in cold)


def test_the_charts_own_year_still_sends_its_top_hot(h):
  for chart in ({"year": 2019, "all": False}, {"year": 2019, "all": True}, None):
    env = Env(h, world_2019(200))
    env.run(msg={"username": "alice", "year": 2019, **({"chart": chart} if chart else {})})
    hot = [m for m in env.sqs.sent.get("q/hot", []) if not m.get("tracks_only")]
    assert len(hot) == 150, chart


def test_a_settled_years_top_albums_missing_tracks_are_sent_for_their_count(h):
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019})  # fetches, and dates nothing yet
  env.sqs.sent.clear()
  env.ddb.items[key_2019(1)] = {"year": 2019}  # dated, never looked up: needs a count
  env.ddb.items[key_2019(2)] = {"year": 2019, "tracks": 11}  # has one
  env.ddb.items[key_2019(3)] = {"year": 2019, "tracks": None}  # looked up, nothing found: done
  env.ddb.items[key_2019(4)] = {"year": 1994}  # catalog: can't rank on the 2019 chart
  result, fm = env.run(msg={"username": "alice", "year": 2019})  # settled: no Last.fm
  assert result == "done" and fm.calls == 0
  sent = env.sqs.sent["q/hot"]
  assert [join_key((m["artist_key"], m["title_key"])) for m in sent] == [key_2019(1)]
  assert sent[0]["tracks_only"] is True and sent[0]["year"] == 2019
  assert env.lam.invokes  # the lane is poked
  # Not again within REQUEUE_AFTER.
  env.sqs.sent.clear()
  env.run(msg={"username": "alice", "year": 2019})
  assert "q/hot" not in env.sqs.sent


def sent_keys(msgs):
  return [join_key((m["artist_key"], m["title_key"])) for m in msgs]


def test_a_past_years_tail_past_rank_150_is_sent_cold_for_its_count(h):
  """AOTY-124: an album dated the year at rank ~180 used to never get a count, so it read as a single."""
  env = Env(h, world_2019(200))
  env.run(msg={"username": "alice", "year": 2019})
  env.sqs.sent.clear()
  env.ddb.items[key_2019(1)] = {"year": 2019}  # top 150: hot
  env.ddb.items[key_2019(180)] = {"year": 2019}  # the tail: cold
  env.ddb.items[key_2019(181)] = {"year": 1994}
  env.run(msg={"username": "alice", "year": 2019})
  assert sent_keys(env.sqs.sent["q/hot"]) == [key_2019(1)]
  (tail,) = env.sqs.sent["q/cold"]
  assert sent_keys([tail]) == [key_2019(180)] and tail["tracks_only"] is True and tail["year"] == 2019
  env.sqs.sent.clear()
  env.run(msg={"username": "alice", "year": 2019})
  assert env.sqs.sent == {}  # not again within REQUEUE_AFTER


def test_a_checked_past_year_isnt_re_read_in_full_on_every_sync(h):
  env = Env(h, world_2019(200))
  env.run(msg={"username": "alice", "year": 2019})
  for i in range(200):
    env.ddb.items[key_2019(i)] = {"year": 1994, "tracks": 10} if i % 2 else {"year": 1994}
  env.ddb.items[join_key(album_key("Various Artists", "Album 000"))] = {"year": 1994}  # album 0's real key
  env.run(msg={"username": "alice", "year": 2019})  # reads every key once, and marks them
  before = env.ddb.batch_gets
  env.run(msg={"username": "alice", "year": 2019})
  assert env.ddb.batch_gets == before  # counted or seen as another year: nothing to read
  env.now += 8 * 86400  # past REQUEUE_AFTER: the uncounted ones are read again, the counted never
  env.run(msg={"username": "alice", "year": 2019})
  assert 0 < env.ddb.batch_gets - before <= 2  # ~100 uncounted keys (plus any _queue_for_mb read)


def test_a_since_release_request_still_reads_keys_seen_dated_its_year(h):
  env = Env(h, world_2019(200))
  env.run(msg={"username": "alice", "year": 2019})
  env.ddb.items[key_2019(170)] = {"year": 2017}
  env.run(msg={"username": "alice", "year": 2019})  # checked: seen 2017, not a year looked for
  env.sqs.sent.clear()
  env.run(msg={"username": "alice", "year": 2019, "chart": {"year": 2017, "all": True}})
  (m,) = env.sqs.sent["q/cold"]
  assert sent_keys([m]) == [key_2019(170)] and m["year"] == 2017


def test_a_current_year_store_still_checks_only_its_top_150(h):
  """The control: the lane counts the default and current years' albums from any queue, so their
  tail costs no reads."""
  env = Env(h, make_world(200))
  env.run()
  env.sqs.sent.clear()
  env.ddb.items[join_key(album_key("Artist 12", "Album 012"))] = {"year": 2026}
  env.ddb.items[join_key(album_key("Artist 28", "Album 180"))] = {"year": 2026}
  env.run()
  sent = [m for msgs in env.sqs.sent.values() for m in msgs if m.get("tracks_only")]
  assert sent_keys(sent) == [join_key(album_key("Artist 12", "Album 012"))]


# ---- charts for any year (AOTY-119) ------------------------------------------------------------


def test_the_poke_carries_the_chart_the_request_was_for(h):
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019, "chart": {"year": 2018, "all": True}})
  (poke,) = env.lam.charts
  assert poke["year"] == 2019 and poke["chart"] == {"year": 2018, "all": True}


def test_a_since_release_requests_year_gets_its_track_counts_from_later_stores(h):
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019})
  env.sqs.sent.clear()
  env.ddb.items[key_2019(1)] = {"year": 2017}  # a 2017 album, hot in this 2019 store
  env.run(msg={"username": "alice", "year": 2019, "chart": {"year": 2017, "all": True}})
  (msg,) = env.sqs.sent["q/hot"]
  assert join_key((msg["artist_key"], msg["title_key"])) == key_2019(1) and msg["year"] == 2017
  # Without a since-release request for 2017, it isn't counted (the positive control).
  env2 = Env(h, world_2019())
  env2.run(msg={"username": "alice", "year": 2019})
  env2.sqs.sent.clear()
  env2.ddb.items[key_2019(1)] = {"year": 2017}
  env2.run(msg={"username": "alice", "year": 2019})
  assert "q/hot" not in env2.sqs.sent


# ---- an unchanged settled year (AOTY-151) ---------------------------------------------------------


def settled_2019(h):
  """alice's 2019, fetched once: every later sync of it is settled."""
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019})
  env.sqs.charts = []
  return env


def last_poke(env):
  return env.lam.charts[-1]


def test_an_unchanged_settled_year_pokes_unchanged_and_still_records_its_finish(h, capsys):
  env = settled_2019(h)
  env.now += 60
  result, fm = env.record(msg={"username": "alice", "year": 2019})
  assert result == {"batchItemFailures": []} and fm.calls == 0
  poke = last_poke(env)
  assert poke["unchanged"] is True and poke["year"] == 2019 and poke["requested_at"] == env.now
  assert env.ddb.users["alice"]["sync_finished_at_2019"] == env.now  # cooldown and status as before
  (line,) = _emf_lines(capsys)
  assert line["unchanged"] is True
  # Two in a row: still unchanged (nothing a check records counts).
  env.now += 60
  env.run(msg={"username": "alice", "year": 2019})
  assert last_poke(env)["unchanged"] is True


def test_the_first_sync_and_a_new_pre_registration_store_are_changed(h):
  env = Env(h, world_2019())
  env.run(msg={"username": "alice", "year": 2019})  # fetched: the poke never says unchanged
  assert "unchanged" not in last_poke(env)
  env.ddb.users["alice"].update(registered_year=2021)
  env.run(msg={"username": "alice", "year": 2018})  # settled, but a new store
  assert last_poke(env)["year"] == 2018 and "unchanged" not in last_poke(env)
  env.run(msg={"username": "alice", "year": 2018})  # the control: the same year again
  assert last_poke(env)["unchanged"] is True


def test_a_settled_year_after_an_error_is_changed(h):
  env = settled_2019(h)
  env.ddb.users["alice"]["error_code_2019"] = "RuntimeError"
  env.run(msg={"username": "alice", "year": 2019})
  assert "unchanged" not in last_poke(env)
  assert "error_code_2019" not in env.ddb.users["alice"]
  env.run(msg={"username": "alice", "year": 2019})
  assert last_poke(env)["unchanged"] is True


def test_a_settled_year_with_no_finish_recorded_is_changed(h):
  env = settled_2019(h)
  del env.ddb.users["alice"]["sync_finished_at_2019"]
  env.run(msg={"username": "alice", "year": 2019})
  assert "unchanged" not in last_poke(env)


def test_a_new_display_name_or_registration_year_is_changed(h):
  env = settled_2019(h)
  env.ddb.users["alice"]["display_name_at"] = 0  # due a refresh
  env.run(msg={"username": "alice", "year": 2019}, display_name="ALICE")
  assert "unchanged" not in last_poke(env) and env.ddb.users["alice"]["display_name"] == "ALICE"
  env.ddb.users["alice"]["display_name_at"] = 0
  env.run(msg={"username": "alice", "year": 2019}, display_name="ALICE")  # refreshed, but the same name
  assert last_poke(env)["unchanged"] is True
  env.ddb.users["alice"].update(display_name_at=0, registered_year=2009)
  env.run(msg={"username": "alice", "year": 2019}, display_name="ALICE")
  assert "unchanged" not in last_poke(env) and env.ddb.users["alice"]["registered_year"] == 2010


def test_a_newly_seen_track_count_is_changed_but_a_send_or_a_check_isnt(h):
  env = settled_2019(h)
  env.ddb.items[key_2019(1)] = {"year": 2019}  # dated, no count: sent for one
  env.ddb.items[key_2019(4)] = {"year": 1994}  # checked and marked
  env.run(msg={"username": "alice", "year": 2019})
  assert env.sqs.sent["q/hot"] and last_poke(env)["unchanged"] is True
  env.ddb.items[key_2019(1)] = {"year": 2019, "tracks": 9}  # the lane counted it
  env.now += 8 * 86400  # past REQUEUE_AFTER, so it's checked again
  env.run(msg={"username": "alice", "year": 2019})
  assert "unchanged" not in last_poke(env)
  assert env.s3.store(year=2019)["albums"][key_2019(1)]["counted"] is True
  env.now += 8 * 86400
  env.run(msg={"username": "alice", "year": 2019})  # counted is permanent: never again
  assert last_poke(env)["unchanged"] is True


# ---- the history queue (AOTY-164) ---------------------------------------------------------------

HENV = {**ENV, "SYNC_HISTORY_QUEUE_URL": "q/hist"}
MAIN_ARN, HIST_ARN = "arn:aws:sqs:us-east-1:123:sync", "arn:aws:sqs:us-east-1:123:hist"


def sqs_record(msg, arn, receives=1, sent_s=None):
  rec = {"messageId": "m1", "receiptHandle": "r1", "body": json.dumps(msg), "eventSourceARN": arn,
         "attributes": {"ApproximateReceiveCount": str(receives)}}  # fmt: skip
  if sent_s is not None:
    rec["attributes"]["SentTimestamp"] = str(sent_s * 1000)
  return rec


def test_a_history_continuation_goes_back_to_the_history_queue(h, monkeypatch):
  env = Env(h, make_world(5), env=HENV)
  monkeypatch.setattr(h, "sync_user", _partial(weeks=1))
  h.handler(
    {"Records": [sqs_record({"username": "alice", "year": 2010}, HIST_ARN)]}, None, env.deps(FakeLastfm([]))
  )
  h.handler({"Records": [sqs_record({"username": "alice"}, MAIN_ARN)]}, None, env.deps(FakeLastfm([])))
  assert [s["QueueUrl"] for s in env.sqs.singles] == ["q/hist", "q/sync"]
  assert all(s["MessageGroupId"] == "alice" for s in env.sqs.singles)


def test_a_history_records_visibility_is_changed_on_the_history_queue(h, monkeypatch):
  env = Env(h, make_world(5), env=HENV)
  monkeypatch.setattr(h, "sync_user", _partial(weeks=0))  # no progress: re-received at once
  h.handler(
    {"Records": [sqs_record({"username": "alice", "year": 2010}, HIST_ARN)]}, None, env.deps(FakeLastfm([]))
  )

  def boom(msg, ctx, deps, info=None):
    raise RuntimeError("down")

  monkeypatch.setattr(h, "sync_user", boom)  # a failure: retried after retry_delay
  h.handler(
    {"Records": [sqs_record({"username": "alice", "year": 2010}, HIST_ARN)]}, None, env.deps(FakeLastfm([]))
  )
  assert [(v["QueueUrl"], v["VisibilityTimeout"]) for v in env.sqs.visibility] == [
    ("q/hist", 0),
    ("q/hist", 60),
  ]


class PacedLastfm(FakeLastfm):
  min_interval = 0.5  # lastfm.Client's attribute


def test_history_records_pace_lastfm_slower_and_put_the_pace_back(h, monkeypatch):
  env = Env(h, make_world(5), env=HENV)
  seen = []

  def run(msg, ctx, deps, info=None):
    seen.append(deps.lastfm.min_interval)
    return "done"

  monkeypatch.setattr(h, "sync_user", run)
  fm = PacedLastfm([])
  h.handler({"Records": [sqs_record({"username": "alice", "year": 2010}, HIST_ARN)]}, None, env.deps(fm))
  h.handler({"Records": [sqs_record({"username": "alice"}, MAIN_ARN)]}, None, env.deps(fm))
  assert seen == [h.HISTORY_MIN_INTERVAL, 0.5] and h.HISTORY_MIN_INTERVAL == 1.0
  assert fm.min_interval == 0.5


def test_the_metric_line_names_the_queue_and_the_wait(h, capsys, monkeypatch):
  env = Env(h, make_world(5), env=HENV)
  monkeypatch.setattr(h, "sync_user", lambda msg, ctx, deps, info=None: "done")
  h.handler({"Records": [sqs_record({"username": "alice", "year": 2010}, HIST_ARN, sent_s=NOW - 125)]}, None,
            env.deps(FakeLastfm([])))  # fmt: skip
  h.handler({"Records": [sqs_record({"username": "alice"}, MAIN_ARN)]}, None, env.deps(FakeLastfm([])))
  hist, main = _emf_lines(capsys)
  assert hist["queue"] == "history" and hist["queue_wait_s"] == 125
  assert main["queue"] == "sync" and "queue_wait_s" not in main  # no SentTimestamp, no wait
  names = [m["Name"] for m in hist["_aws"]["CloudWatchMetrics"][0]["Metrics"]]
  assert names == ["SyncsDone", "SyncFailures", "LastfmCalls"]  # plain fields, no new metric


def test_a_history_sync_running_beside_the_users_first_sync_leaves_the_shared_fields_alone(h):
  """Two syncs per user at once: FIFO groups are per queue, so a 2026 sync from the main queue and a
  2010 one from the history queue can run together. The 2010 sync starts first, and the 2026 one runs
  whole inside its Last.fm call. The ticket is the main queue's: the history sync must leave it (and
  the queue's started counter) for the 2026 sync, and neither may undo the other's account fields."""
  env = Env(h, make_world(20), env=HENV)
  env.ddb.users["alice"] = {"username": "alice", "state": "queued", "sync_requested_at": NOW - 5,
                            "state_2010": "queued", "sync_requested_at_2010": NOW - 5, "queue_ticket": 7}  # fmt: skip
  during = {}

  class Interleaved(FakeLastfm):
    def weekly_album_chart(self, user, frm, to):
      if frm < YEAR_START and not during:  # the 2010 sync's one whole-year range call
        during["ticket"] = env.ddb.users["alice"].get("queue_ticket")
        during["started"] = env.ddb.guard["started"]
        main = sqs_record({"username": "alice", "year": 2026}, MAIN_ARN)
        during["main"] = h.handler({"Records": [main]}, None, env.deps(FakeLastfm(env.scrobbles)))
      return super().weekly_album_chart(user, frm, to)

  out = h.handler({"Records": [sqs_record({"username": "alice", "year": 2010}, HIST_ARN)]}, None,
                  env.deps(Interleaved(env.scrobbles)))  # fmt: skip
  assert out == during["main"] == {"batchItemFailures": []}
  assert during["ticket"] == 7 and during["started"] == 0  # the history sync didn't move the line
  row = env.ddb.users["alice"]
  assert "queue_ticket" not in row and env.ddb.guard["started"] == 1  # used once, by the 2026 sync
  assert row["state"] == "done" and row["state_2010"] == "done"
  assert row["preview"] and row["display_name"] == "AliCe" and row["registered_year"] == 2010

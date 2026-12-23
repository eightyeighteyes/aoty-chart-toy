"""The mb lane handler (lambdas/mb/handler.py) against in-memory fakes of SQS, DynamoDB and MusicBrainz."""

import gzip
import importlib.util
import io
import json
from pathlib import Path

import pytest

from common import releaseindex as ri
from common.albumkey import join_key, norm

HANDLER = Path(__file__).resolve().parent.parent / "lambdas" / "mb" / "handler.py"
NOW = 1_795_000_000
ENV = {"ALBUMS_TABLE": "albums", "MB_HOT_URL": "q/hot", "MB_COLD_URL": "q/cold", "MB_FUNCTION": "mb",
       "AOTY_ENV": "test"}  # fmt: skip


@pytest.fixture(scope="module")
def h():
  spec = importlib.util.spec_from_file_location("mb_handler", HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


# ---- fakes ------------------------------------------------------------------------------


class Clock:
  def __init__(self):
    self.t = 0.0

  def __call__(self):
    return self.t


class FakeSQS:
  """Standard queues: a received message is in flight until deleted or released."""

  def __init__(self, page_cap=None):
    self.queues = {"q/hot": [], "q/cold": []}  # [receipt, body, in_flight]
    self.received_from, self.waits, self.n = [], [], 0
    self.page_cap = page_cap  # real SQS often returns fewer than asked

  def send_message(self, **kw):
    """The chart queue (AOTY-144): the lane's pokes. chart_hook (a chart_world's) records them."""
    assert (
      kw["QueueUrl"] == "q/chart.fifo" and kw["MessageGroupId"] == "charts" and kw["MessageDeduplicationId"]
    )
    hook = getattr(self, "chart_hook", None)
    if hook:
      hook(kw)
    else:
      self.charts = getattr(self, "charts", []) + [json.loads(kw["MessageBody"])]

  def send(self, url, body):
    self.n += 1
    self.queues[url].append([f"r{self.n}", json.dumps(body) if isinstance(body, dict) else body, False])

  def receive_message(self, QueueUrl, MaxNumberOfMessages, WaitTimeSeconds):
    self.waits.append(WaitTimeSeconds)
    out = []
    for m in self.queues[QueueUrl]:
      if not m[2] and len(out) < min(MaxNumberOfMessages, self.page_cap or MaxNumberOfMessages):
        m[2] = True
        out.append({"ReceiptHandle": m[0], "Body": m[1]})
    self.received_from += [QueueUrl] * len(out)
    return {"Messages": out} if out else {}

  def delete_message_batch(self, QueueUrl, Entries):
    gone = {e["ReceiptHandle"] for e in Entries}
    self.queues[QueueUrl] = [m for m in self.queues[QueueUrl] if m[0] not in gone]
    return {"Successful": [{"Id": e["Id"]} for e in Entries]}

  def change_message_visibility(self, QueueUrl, ReceiptHandle, VisibilityTimeout):
    for m in self.queues[QueueUrl]:
      if m[0] == ReceiptHandle:
        m[2] = False

  def get_queue_attributes(self, QueueUrl, AttributeNames):
    visible = sum(1 for m in self.queues[QueueUrl] if not m[2])
    return {"Attributes": {"ApproximateNumberOfMessages": str(visible)}}

  def left(self, url):
    return len(self.queues[url])


class FakeDDB:
  def __init__(self, items=None, unprocessed_once=False):
    self.items = dict(items or {})
    self.unprocessed_once = unprocessed_once

  def batch_get_item(self, RequestItems):
    req = RequestItems["albums"]
    self.gets = getattr(self, "gets", []) + [req]
    found = []
    for k in req["Keys"]:
      item = self.items.get((k["artist_key"]["S"], k["title_key"]["S"]))
      if item is not None:
        if "ProjectionExpression" in req:  # honour it: only the attributes it names (AOTY-36)
          names = req.get("ExpressionAttributeNames", {})
          wanted = {names.get(a.strip(), a.strip()) for a in req["ProjectionExpression"].split(",")}
          full = {**item, **k}
          found.append({a: v for a, v in full.items() if a in wanted})
        else:
          found.append({**item, **k})
    return {"Responses": {"albums": found}}

  def batch_write_item(self, RequestItems):
    reqs = RequestItems["albums"]
    if self.unprocessed_once:
      self.unprocessed_once = False
      return {"UnprocessedItems": {"albums": reqs}}
    for r in reqs:
      item = r["PutRequest"]["Item"]
      self.items[(item["artist_key"]["S"], item["title_key"]["S"])] = item
    return {}


class FakeMB:
  """Every album is a 1999 album unless named in `years` (None = MusicBrainz fails, "" = no match)."""

  def __init__(self, clock, years=None, cost=1.0):
    self.clock, self.years, self.cost = clock, years or {}, cost
    self.calls, self.deadlines = [], []

  def search(self, entity, query, limit, deadline=None):
    self.calls.append((entity, query))
    self.deadlines.append(deadline)
    self.clock.t += self.cost
    if deadline is not None and self.clock.t > deadline:
      return None
    results = []
    for title in (
      [p.split('"')[0] for p in query.split('releasegroup:"')[1:]] if entity == "release-group" else []
    ):
      year = self.years.get(title, "1999")
      if year is None:
        return None
      if year == "":
        continue  # MusicBrainz has no match: a confirmed miss
      results.append({"id": f"rg-{title}", "title": title, "first-release-date": year,
                      "primary-type": "Album", "artist-credit": [{"name": "Artist"}]})  # fmt: skip
    if entity == "release":
      for title in [p.split('"')[0] for p in query.split('release:"')[1:]]:
        results.append({"title": title, "status": "Official", "date": "2026", "track-count": 10,
                        "release-group": {"primary-type": "Album"}, "artist-credit": [{"name": "Artist"}]})  # fmt: skip
    return results

  def summary(self):
    return {"requests": len(self.calls), "throttled": 0, "errors": 0, "retry_after_s": 0.0,
            "slept_s": 0.0, "server_s": 0.0, "deadline_stops": 0}  # fmt: skip


class FakeLastfm:
  def album_track_count(self, artist, album):
    return None


class Context:
  def __init__(self, clock, budget_s):
    self.clock, self.end = clock, clock.t + budget_s

  def get_remaining_time_in_millis(self):
    return int((self.end - self.clock.t) * 1000)


def msg(title, artist="Artist"):
  return {
    "artist_key": artist.lower(),
    "title_key": title.lower(),
    "artist": artist,
    "album": title,
    "mbid": "",
  }


class S3Error(Exception):
  def __init__(self, code):
    self.response = {"Error": {"Code": code}}


class FakeS3:
  """A store bucket holding a release index built from `records` (dump release-group dicts)."""

  def __init__(self, records=(), manifest=None, dump="20261121-001001"):
    self.objects, self.gets = {}, []
    shards = {}
    for r in records:
      key = norm(r["title"])
      shards.setdefault(ri.shard_of(key), {}).setdefault(key, []).append(ri.record(r))
    for shard, body in shards.items():
      self.objects[ri.shard_key(dump, shard)] = gzip.compress(json.dumps(body).encode())
    if manifest is None:
      manifest = ri.manifest(dump, built_at=NOW, records=len(records), titles=len(shards), shards=4096)
    if manifest is not False:
      self.objects[ri.MANIFEST_KEY] = json.dumps(manifest).encode()

  def get_object(self, Bucket, Key):
    self.gets.append(Key)
    if Key not in self.objects:
      if Key.endswith(".json.gz"):
        return {"Body": io.BytesIO(gzip.compress(b"{}"))}  # the builder writes every shard
      raise S3Error("NoSuchKey")
    return {"Body": io.BytesIO(self.objects[Key])}


def dump_rg(title, date, type_="Album", artist="Artist"):
  return {"id": f"rg-{title}-{date[:4]}", "title": title, "first-release-date": date, "primary-type": type_,
          "artist-credit": [{"name": artist, "joinphrase": ""}]}  # fmt: skip


def world(h, *, ddb=None, years=None, cost=1.0, page_cap=None, s3=None):
  clock = Clock()
  sqs = FakeSQS(page_cap)
  index = h.Index(s3, "store", clock=lambda: NOW) if s3 is not None else None
  deps = h.Deps(sqs=sqs, ddb=ddb or FakeDDB(), mb=FakeMB(clock, years, cost),
                lastfm_client=FakeLastfm(), env=ENV, index=index, clock=lambda: NOW, mono=clock,
                sleep=lambda s: None)  # fmt: skip
  return deps, sqs, clock


def emf(capsys):
  return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")][-1]


# ---- tests ------------------------------------------------------------------------------


def test_empty_queues_make_no_musicbrainz_request_and_long_poll_both(h, capsys):
  deps, sqs, clock = world(h)
  out = h.handler({}, Context(clock, 900), deps)
  assert out["messages"] == 0 and deps.mb.calls == []
  assert sqs.waits == [h.WAIT_S, h.WAIT_S]  # hot, then cold, each a long poll
  line = emf(capsys)
  assert line["MbRequests"] == 0 and line["Environment"] == "test"
  assert line["HotQueueDepth"] == line["ColdQueueDepth"] == 0
  # An empty run (most scheduled starts, AOTY-58) declares no metric at all (AOTY-170: its zeros were
  # most of the CloudWatch bill), and leaves out the throughput values, so its few seconds of polling
  # don't count as slow lane work (the mb-slow alarm divides by RunSeconds).
  assert "_aws" not in line
  assert "RunSeconds" not in line and "AlbumsPerSecond" not in line


def test_a_run_with_only_resolved_messages_still_reports_throughput(h, capsys):
  item = {"artist_key": {"S": "artist"}, "title_key": {"S": "x"}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "x"): item}))
  sqs.send("q/cold", msg("X"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["already_resolved"] == 1 and deps.mb.calls == []
  line = emf(capsys)
  names = {m["Name"] for m in line["_aws"]["CloudWatchMetrics"][0]["Metrics"]}
  assert "RunSeconds" in names and "RunSeconds" in line and "AlbumsPerSecond" in line  # the rate: a field


def test_resolves_writes_items_and_deletes_messages(h):
  deps, sqs, clock = world(h, years={"New": "2026-02-02"})
  sqs.send("q/cold", msg("Old"))
  sqs.send("q/cold", msg("New"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["resolved"] == 2 and sqs.left("q/cold") == 0
  new = deps.ddb.items[("artist", "new")]
  assert new["year"] == {"N": "2026"} and new["tracks"] == {"N": "10"} and new["rg_mbid"] == {"S": "rg-New"}
  old = deps.ddb.items[("artist", "old")]
  assert old["year"] == {"N": "1999"} and "tracks" not in old


def test_short_receive_pages_still_fill_a_batch_of_twenty(h):
  # Real SQS returned ~4 messages per receive in sandbox; 20 albums must still share one search.
  deps, sqs, clock = world(h, page_cap=3)
  for i in range(40):
    sqs.send("q/cold", msg(f"A{i:02}"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["batches"] == 2
  assert [c[0] for c in deps.mb.calls] == ["release-group", "release-group"]


def test_hot_is_drained_before_cold(h):
  deps, sqs, clock = world(h)
  for i in range(25):
    sqs.send("q/cold", msg(f"C{i}"))
  for i in range(25):
    sqs.send("q/hot", msg(f"H{i}"))
  h.handler({}, Context(clock, 900), deps)
  assert sqs.received_from[:25] == ["q/hot"] * 25
  assert sqs.left("q/hot") == sqs.left("q/cold") == 0


def test_already_resolved_albums_are_deleted_without_a_lookup(h):
  ddb = FakeDDB({("artist", "done"): {"year": {"NULL": True}}})
  deps, sqs, clock = world(h, ddb=ddb)
  sqs.send("q/hot", msg("Done"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["already_resolved"] == 1 and deps.mb.calls == [] and sqs.left("q/hot") == 0


def test_the_same_album_on_both_queues_is_looked_up_once_and_every_message_deleted(h):
  deps, sqs, clock = world(h)
  sqs.send("q/hot", msg("Twice"))
  sqs.send("q/hot", msg("Twice"))
  sqs.send("q/cold", msg("Twice"))
  h.handler({}, Context(clock, 900), deps)
  assert len(deps.mb.calls) == 1
  # The cold copy arrives in a later batch and is deleted as already resolved.
  assert sqs.left("q/hot") == sqs.left("q/cold") == 0


def test_failed_lookups_are_not_written_and_stay_queued(h):
  deps, sqs, clock = world(h, years={"Flaky": None})
  sqs.send("q/hot", msg("Flaky"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["failed"] == 1
  assert ("artist", "flaky") not in deps.ddb.items
  assert sqs.left("q/hot") == 1  # in flight until the visibility timeout, then retried


def test_invalid_messages_are_dropped(h):
  deps, sqs, clock = world(h)
  sqs.send("q/hot", "not json")
  sqs.send("q/hot", {"artist_key": "", "title_key": "x", "artist": "A", "album": "X"})
  out = h.handler({}, Context(clock, 900), deps)
  assert out["invalid"] == 2 and sqs.left("q/hot") == 0 and deps.mb.calls == []


def test_unprocessed_writes_are_retried(h):
  deps, sqs, clock = world(h, ddb=FakeDDB(unprocessed_once=True))
  sqs.send("q/hot", msg("X"))
  h.handler({}, Context(clock, 900), deps)
  assert ("artist", "x") in deps.ddb.items and sqs.left("q/hot") == 0


def test_every_search_gets_the_runs_deadline(h):
  deps, sqs, clock = world(h)
  sqs.send("q/hot", msg("X"))
  h.handler({}, Context(clock, 300), deps)
  assert deps.mb.deadlines == [300 - h.DEADLINE_MARGIN_S]


def test_out_of_time_with_work_left_releases_failures_and_never_invokes_itself(h, capsys):
  # Deadline 80 s (100 - margin); each search costs 45 s. Batch 1 finishes at 45 s. Batch 2's
  # search ends past the deadline, so its 20 albums fail; batch 3 is never received.
  deps, sqs, clock = world(h, cost=45.0)
  deps.env = {**ENV, "CHART_QUEUE_URL": "q/chart.fifo"}
  for i in range(60):
    sqs.send("q/cold", msg(f"A{i:02}"))
  out = h.handler({}, Context(clock, 100), deps)
  assert out["resolved"] == 20 and out["failed"] == 20
  assert out["out_of_time"] and out["work_left"]
  # No self-invoke (AOTY-58): a chain of them was stopped by Lambda's recursive loop detection.
  # The schedule starts the next run. The chart builder is still poked for the albums written.
  # Through the chart queue (AOTY-144), naming the keys written (AOTY-169).
  assert sqs.charts == [{"pending": True, "keys": written_keys(f"A{i:02}" for i in range(20))}]
  assert emf(capsys)["work_left"] is True
  # The failed batch was released (visible again now), not left to a 15-minute timeout.
  assert sqs.get_queue_attributes(QueueUrl="q/cold", AttributeNames=[])["Attributes"] == {
    "ApproximateNumberOfMessages": "40"
  }


def test_out_of_time_with_nothing_left_has_no_work_left(h):
  deps, sqs, clock = world(h)
  out = h.handler({}, Context(clock, 10), deps)
  assert out["out_of_time"] and not out["work_left"] and out["chart_pokes"] == 0
  assert sqs.waits == []  # no time to start: nothing received


def test_index_hits_skip_the_year_search(h, capsys):
  s3 = FakeS3([dump_rg("Old", "1994-05-10"), dump_rg("New", "2026-02-02")])
  deps, sqs, clock = world(h, s3=s3)
  sqs.send("q/cold", msg("Old"))
  sqs.send("q/cold", msg("New"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["index_hits"] == 2 and out["resolved"] == 2
  assert [c[0] for c in deps.mb.calls] == ["release"]  # only New's track count
  assert deps.ddb.items[("artist", "old")]["rg_mbid"] == {"S": "rg-Old-1994"}
  line = emf(capsys)
  assert line["IndexHits"] == 2 and line["IndexErrors"] == 0 and line["IndexAgeHours"] is not None


def test_untrusted_hits_and_misses_go_live(h):
  s3 = FakeS3([dump_rg("Lead", "2025-09-01", "Single")])
  deps, sqs, clock = world(h, s3=s3, years={"Lead": "2026-03-01"})
  sqs.send("q/hot", msg("Lead"))
  sqs.send("q/hot", msg("Unknown"))
  out = h.handler({}, Context(clock, 900), deps)
  assert (out["index_untrusted"], out["index_misses"], out["index_hits"]) == (1, 1, 0)
  assert deps.ddb.items[("artist", "lead")]["year"] == {"N": "2026"}


def test_a_live_miss_stores_the_untrusted_index_answer(h, capsys):
  # AOTY-108: no live match for "Lead", but the index has the single.
  s3 = FakeS3([dump_rg("Lead", "2025-09-01", "Single")])
  deps, sqs, clock = world(h, s3=s3, years={"Lead": ""})
  sqs.send("q/cold", msg("Lead"))
  out = h.handler({}, Context(clock, 900), deps)
  item = deps.ddb.items[("artist", "lead")]
  assert item["year"] == {"N": "2025"} and item["year_source"] == {"S": "index_fallback"}
  assert out["index_fallbacks"] == 1 and out["missed"] == 0
  line = emf(capsys)
  assert line["index_fallbacks"] == 1
  assert "index_fallbacks" not in {m["Name"] for m in line["_aws"]["CloudWatchMetrics"][0]["Metrics"]}


def test_shards_are_cached_across_runs(h):
  s3 = FakeS3([dump_rg("Old", "1994")])
  deps, sqs, clock = world(h, s3=s3)
  sqs.send("q/hot", msg("Old"))
  h.handler({}, Context(clock, 900), deps)
  deps.ddb.items.clear()
  sqs.send("q/hot", msg("Old"))
  h.handler({}, Context(clock, 900), deps)
  shard_gets = [k for k in s3.gets if k.endswith(".json.gz")]
  assert len(shard_gets) == 1 and s3.gets.count(ri.MANIFEST_KEY) == 1  # manifest cached for an hour


def test_an_unusable_manifest_turns_the_index_off_and_counts_an_error(h, capsys):
  bad = ri.manifest("20261121-001001", built_at=NOW, records=1, titles=1, shards=4096) | {"fingerprint": "x"}
  deps, sqs, clock = world(h, s3=FakeS3([dump_rg("Old", "1994")], manifest=bad))
  sqs.send("q/hot", msg("Old"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["index_errors"] == 1 and out["index_hits"] == 0 and deps.mb.calls  # live search
  assert "IndexAgeHours" not in emf(capsys)


def test_no_index_yet_is_not_an_error(h):
  deps, sqs, clock = world(h, s3=FakeS3(manifest=False))
  sqs.send("q/hot", msg("Old"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["index_errors"] == 0 and out["resolved"] == 1


def test_a_broken_shard_goes_live_and_counts_an_error(h):
  class Broken(FakeS3):
    def get_object(self, Bucket, Key):
      if Key.endswith(".json.gz"):
        raise S3Error("SlowDown")
      return super().get_object(Bucket, Key)

  deps, sqs, clock = world(h, s3=Broken([dump_rg("Old", "1994")]))
  sqs.send("q/hot", msg("Old"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["index_errors"] == 1 and out["resolved"] == 1


def stored(year, rg_mbid, tracks=None):
  item = {"artist_key": {"S": "artist"}, "title_key": {"S": "fixed"}, "year": {"N": str(year)},
          "rg_mbid": {"S": rg_mbid}}  # fmt: skip
  if tracks is not None:
    item |= {
      "tracks": {"N": str(tracks)},
      "tracks_type": {"S": "Album"},
      "tracks_source": {"S": "musicbrainz"},
    }
  return item


def test_a_recheck_overwrites_the_item_and_keeps_its_tracks(h):
  ddb = FakeDDB({("artist", "fixed"): stored(2025, "rg-Fixed-2026", tracks=12)})
  deps, sqs, clock = world(h, ddb=ddb, s3=FakeS3([dump_rg("Fixed", "2026-01-03")]))
  sqs.send("q/cold", {**msg("Fixed"), "recheck": True})
  out = h.handler({}, Context(clock, 900), deps)
  assert out["rechecks"] == 1 and out["already_resolved"] == 0 and out["tracks_reused"] == 1
  item = deps.ddb.items[("artist", "fixed")]
  assert item["year"] == {"N": "2026"} and item["tracks"] == {"N": "12"}
  assert deps.mb.calls == [] and sqs.left("q/cold") == 0


def test_a_recheck_flag_on_any_message_for_the_key_counts(h):
  ddb = FakeDDB({("artist", "fixed"): stored(2025, "rg-Fixed-2026", tracks=12)})
  deps, sqs, clock = world(h, ddb=ddb, s3=FakeS3([dump_rg("Fixed", "2026-01-03")]))
  sqs.send("q/cold", msg("Fixed"))  # a plain duplicate from sync arrives first
  sqs.send("q/cold", {**msg("Fixed"), "recheck": True})
  out = h.handler({}, Context(clock, 900), deps)
  assert out["rechecks"] == 1 and deps.ddb.items[("artist", "fixed")]["year"] == {"N": "2026"}
  assert sqs.left("q/cold") == 0


def test_a_non_boolean_recheck_is_ignored(h):
  ddb = FakeDDB({("artist", "fixed"): stored(2025, "rg-Fixed-2026")})
  deps, sqs, clock = world(h, ddb=ddb)
  sqs.send("q/cold", {**msg("Fixed"), "recheck": "yes"})
  out = h.handler({}, Context(clock, 900), deps)
  assert out["already_resolved"] == 1 and out["rechecks"] == 0


def test_to_dynamo_types(h):
  assert h.to_dynamo({"a": "x", "b": 3, "c": None, "d": True}) == {
    "a": {"S": "x"}, "b": {"N": "3"}, "c": {"NULL": True}, "d": {"BOOL": True}
  }  # fmt: skip


# ---- chart builder pokes (AOTY-21) ------------------------------------------------------


class PokeLog:
  def __init__(self, clock, fail_chart=False):
    self.clock, self.fail_chart, self.invokes = clock, fail_chart, []

  def chart_sent(self, kw):
    """A chart queue send (AOTY-144), recorded as a poke with its time."""
    if self.fail_chart:
      raise RuntimeError("SQS down")
    self.invokes.append({"FunctionName": "chart", "Payload": kw["MessageBody"], "t": self.clock.t})

  def charts(self):
    return [kw for kw in self.invokes if kw["FunctionName"] == "chart"]


def written_keys(titles, artist="artist"):
  """The chart builder's keys (join_key) for msg(title)s, sorted as a poke lists them (AOTY-169)."""
  return sorted(join_key((artist, t.lower())) for t in titles)


def chart_world(h, n_albums, cost=10.0, fail_chart=False, ddb=None):
  deps, sqs, clock = world(h, cost=cost, ddb=ddb)
  deps.env = {**ENV, "CHART_QUEUE_URL": "q/chart.fifo"}
  sqs.pokes = PokeLog(clock, fail_chart)
  sqs.chart_hook = sqs.pokes.chart_sent
  for i in range(n_albums):
    sqs.send("q/cold", msg(f"P{i:03}"))
  return deps, sqs, clock


def test_charts_are_poked_after_the_first_batch_then_at_most_once_a_minute(h, capsys):
  deps, sqs, clock = chart_world(h, 200)  # 10 batches, ~20 s each
  out = h.handler({}, Context(clock, 900), deps)
  pokes = sqs.pokes.charts()
  assert out["batches"] == 10 and out["written"] == 200
  # Through the chart queue (AOTY-144), naming the first batch's keys (AOTY-169).
  assert json.loads(pokes[0]["Payload"]) == {
    "pending": True,
    "keys": written_keys(f"P{i:03}" for i in range(20)),
  }
  assert pokes[0]["t"] <= 2 * 10.0 + 1  # right after the first batch's searches
  # Every key written is named once, by the poke after its write.
  named = [k for p in pokes for k in json.loads(p["Payload"]).get("keys", [])]
  assert sorted(named) == written_keys(f"P{i:03}" for i in range(200))
  gaps = [b["t"] - a["t"] for a, b in zip(pokes, pokes[1:-1])]
  assert all(g >= h.CHART_POKE_S for g in gaps)
  assert 2 <= len(pokes) < out["batches"]
  assert pokes[-1]["t"] == clock.t or pokes[-1]["t"] >= pokes[-2]["t"]  # the end-of-run poke
  assert emf(capsys)["chart_pokes"] == len(pokes)


def test_nothing_written_means_no_chart_poke(h):
  ddb = FakeDDB()
  deps, sqs, clock = chart_world(h, 5, ddb=ddb)
  h.handler({}, Context(clock, 900), deps)  # writes the 5
  sqs.pokes.invokes.clear()
  for i in range(5):
    sqs.send("q/cold", msg(f"P{i:03}"))  # already resolved now
  out = h.handler({}, Context(clock, 900), deps)
  assert out["already_resolved"] == 5 and sqs.pokes.charts() == []


def test_a_failed_chart_poke_doesnt_fail_the_run(h):
  deps, sqs, clock = chart_world(h, 25, fail_chart=True)
  out = h.handler({}, Context(clock, 900), deps)
  assert out["written"] == 25 and sqs.left("q/cold") == 0
  assert out["chart_pokes"] == 0


def test_without_a_chart_function_nothing_is_poked(h):
  deps, sqs, clock = world(h)
  sqs.send("q/cold", msg("Solo"))
  out = h.handler({}, Context(clock, 900), deps)
  assert out["written"] == 1 and out["chart_pokes"] == 0


# ---- the poke names the keys written (AOTY-169) ---------------------------------------------------


def test_a_failed_poke_keeps_its_keys_for_the_next_one(h):
  # The builder keeps settled items across runs and evicts the keys a poke names: a key whose poke
  # was never sent would stay stale there, so the next poke carries it too.
  deps, sqs, clock = chart_world(h, 40, cost=1.0)
  sent = []

  def flaky(kw):
    sent.append(json.loads(kw["MessageBody"]))
    if len(sent) == 1:
      raise RuntimeError("SQS down")

  sqs.chart_hook = flaky
  out = h.handler({}, Context(clock, 900), deps)
  assert out["written"] == 40 and out["chart_pokes"] == 1
  assert sent[0].get("keys") == written_keys(f"P{i:03}" for i in range(20))  # failed
  assert sent[-1] == {"pending": True, "keys": written_keys(f"P{i:03}" for i in range(40))}


def test_too_many_keys_for_one_message_flush_the_builders_items(h, monkeypatch):
  monkeypatch.setattr(h, "POKE_KEYS_MAX_BYTES", 100, raising=False)
  deps, sqs, clock = chart_world(h, 20)
  h.handler({}, Context(clock, 900), deps)
  assert [json.loads(p["Payload"]) for p in sqs.pokes.charts()] == [{"pending": True, "flush": True}]


def test_a_run_that_raises_still_pokes_with_the_keys_it_tried_to_write(h):
  # A batch write that fails partway may have written some items: they're named before the write,
  # and the end-of-run poke goes out even though the run raises.
  ddb = FakeDDB()
  write = ddb.batch_write_item
  calls = []

  def failing_second_batch(RequestItems):
    calls.append(1)
    if len(calls) == 2:
      write({"albums": RequestItems["albums"][:1]})  # one item lands, then the write fails
      raise RuntimeError("DynamoDB down")
    return write(RequestItems)

  ddb.batch_write_item = failing_second_batch
  deps, sqs, clock = chart_world(h, 40, cost=100.0, ddb=ddb)
  with pytest.raises(RuntimeError):
    h.handler({}, Context(clock, 900), deps)
  pokes = [json.loads(p["Payload"]) for p in sqs.pokes.charts()]
  assert sorted(k for p in pokes for k in p.get("keys", [])) == written_keys(f"P{i:03}" for i in range(40))


# ---- no invoke grant, no Lambda client (AOTY-167) ------------------------------------------------


def _role_block(text, name, after):
  """The statements of one function's role in functions.tf: from `name = [` to the next role `after`."""
  return text.split(f"\n    {name} = [")[1].split(f"\n    {after} = [")[0]


def test_the_mb_role_has_no_invoke_grant_while_syncs_still_grants_mb(h):
  fn = (Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "functions.tf").read_text()
  sync, mb = _role_block(fn, "sync", "mb"), _role_block(fn, "mb", "chart")
  # Positive control: the same slicing finds sync's poke grant and, for chart, card's, so an empty or
  # mis-sliced block can't make the mb assertion pass.
  assert "lambda:InvokeFunction" in sync and 'function:${local.prefix}-mb"' in sync
  chart = fn.split("\n    chart = [")[1].split("\n    ]\n")[0]
  assert "lambda:InvokeFunction" in chart and 'function:${local.prefix}-card"' in chart
  assert "sqs:SendMessage" in mb and "dynamodb:BatchWriteItem" in mb  # it is the mb block
  assert "lambda:InvokeFunction" not in mb, "mb invokes nothing (AOTY-58 removed its self-invoke)"


def test_mb_deps_has_no_lambda_client(h):
  with pytest.raises(TypeError):
    h.Deps(sqs=None, ddb=None, lambda_=None, mb=None, lastfm_client=None, env={})
  deps = h.Deps(sqs=None, ddb=None, mb=None, lastfm_client=None, env={})
  assert not hasattr(deps, "lambda_")


# ---- track counts for any year (AOTY-36) -------------------------------------------------------


def test_a_hot_album_dated_its_hot_year_gets_tracks_and_a_cold_one_doesnt(h):
  deps, sqs, clock = world(h, years={"Hot": "2019-04-01", "Cold": "2019-04-01"})
  sqs.send("q/hot", {**msg("Hot"), "year": 2019})
  sqs.send("q/cold", msg("Cold"))
  h.handler({}, Context(clock, 900), deps)
  assert deps.ddb.items[("artist", "hot")]["tracks"] == {"N": "10"}
  assert "tracks" not in deps.ddb.items[("artist", "cold")]  # the long tail waits for the dump pass


def test_a_stored_hot_album_without_tracks_gets_only_its_count(h):
  item = {
    **stored(2019, "rg-Fixed-2019"),
    "year_source": {"S": "index_fallback"},
    "looked_up_at": {"N": "111"},
  }
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "fixed"): item}))
  sqs.send("q/hot", {**msg("Fixed"), "year": 2019, "tracks_only": True})
  out = h.handler({}, Context(clock, 900), deps)
  written = deps.ddb.items[("artist", "fixed")]
  assert written["tracks"] == {"N": "10"} and written["year"] == {"N": "2019"}
  assert written["year_source"] == {"S": "index_fallback"} and written["looked_up_at"] == {"N": "111"}
  assert [c[0] for c in deps.mb.calls] == ["release"]  # no year search
  assert out["tracks_only"] == 1 and sqs.left("q/hot") == 0


def test_a_hot_message_for_an_album_dated_another_year_or_counted_is_just_deleted(h):
  ddb = FakeDDB({("artist", "cat"): {**stored(1994, "rg-c"), "title_key": {"S": "cat"}},
                 ("artist", "done"): {**stored(2019, "rg-d", tracks=9), "title_key": {"S": "done"}}})  # fmt: skip
  deps, sqs, clock = world(h, ddb=ddb)
  sqs.send("q/hot", {**msg("Cat"), "year": 2019})
  sqs.send("q/hot", {**msg("Done"), "year": 2019, "tracks_only": True})
  out = h.handler({}, Context(clock, 900), deps)
  assert deps.mb.calls == [] and out["already_resolved"] == 2 and sqs.left("q/hot") == 0


def test_a_null_count_is_done_and_never_looked_up_again(h):
  item = {**stored(2019, "rg-n"), "title_key": {"S": "nul"}, "tracks": {"NULL": True}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "nul"): item}))
  sqs.send("q/hot", {**msg("Nul"), "year": 2019, "tracks_only": True})
  h.handler({}, Context(clock, 900), deps)
  assert deps.mb.calls == [] and sqs.left("q/hot") == 0


def test_a_past_years_hot_album_is_counted_live_and_a_cold_one_waits_for_the_dump(h):
  """AOTY-141 (was AOTY-124's "cold is counted like hot"): a year's top 150 comes hot and is counted
  live; its cold tail is dated but left to the release dump's count."""
  deps, sqs, clock = world(h, years={"Top": "2019-04-01", "Tail": "2019-04-01", "Cat": "1994-04-01"})
  sqs.send("q/hot", {**msg("Top"), "year": 2019})
  h.handler({}, Context(clock, 900), deps)
  sqs.send("q/cold", {**msg("Tail"), "year": 2019})
  sqs.send("q/cold", {**msg("Cat"), "year": 2019})
  h.handler({}, Context(clock, 900), deps)
  assert deps.ddb.items[("artist", "top")]["tracks"] == {"N": "10"}
  assert deps.ddb.items[("artist", "tail")]["year"] == {"N": "2019"}
  assert (
    "tracks" not in deps.ddb.items[("artist", "tail")] and "tracks" not in deps.ddb.items[("artist", "cat")]
  )


def test_the_default_years_cold_album_is_still_counted_live(h):
  deps, sqs, clock = world(h, years={"Now": "2026-04-01"})
  sqs.send("q/cold", {**msg("Now"), "year": 2026})
  h.handler({}, Context(clock, 900), deps)
  assert deps.ddb.items[("artist", "now")]["tracks"] == {"N": "10"}


def test_a_cold_count_the_dump_never_gave_goes_live_after_three_days(h, capsys):
  """The bound (AOTY-141): sync's weekly re-send of a cold album still uncounted, once its item is 3
  days old, gets the live lookup; a fresher one is left to the dump and counted as deferred."""
  fresh = {**stored(2019, "rg-f"), "title_key": {"S": "fresh"}, "looked_up_at": {"N": str(NOW - 3600)}}
  old = {**stored(2019, "rg-o"), "title_key": {"S": "old"}, "looked_up_at": {"N": str(NOW - 4 * 86400)}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "fresh"): fresh, ("artist", "old"): old}))
  sqs.send("q/cold", {**msg("Fresh"), "year": 2019, "tracks_only": True})
  sqs.send("q/cold", {**msg("Old"), "year": 2019, "tracks_only": True})
  out = h.handler({}, Context(clock, 900), deps)
  assert "tracks" in deps.ddb.items[("artist", "old")] and "tracks" not in deps.ddb.items[("artist", "fresh")]
  assert out["tracks_deferred"] == 1 and sqs.left("q/cold") == 0
  assert emf(capsys)["tracks_deferred"] == 1


def test_a_cold_track_only_message_gets_only_the_count(h):
  item = {**stored(2019, "rg-t"), "title_key": {"S": "tail"}, "looked_up_at": {"N": "111"}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "tail"): item}))
  sqs.send("q/cold", {**msg("Tail"), "year": 2019, "tracks_only": True})
  out = h.handler({}, Context(clock, 900), deps)
  written = deps.ddb.items[("artist", "tail")]
  assert written["tracks"] == {"N": "10"} and written["looked_up_at"] == {"N": "111"}
  assert [c[0] for c in deps.mb.calls] == ["release"] and out["tracks_only"] == 1
  assert sqs.left("q/cold") == 0


def test_two_messages_with_different_years_count_the_dated_one(h):
  item = {**stored(2019, "rg-t"), "title_key": {"S": "tail"}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "tail"): item}))
  sqs.send("q/hot", {**msg("Tail"), "year": 2024, "tracks_only": True})  # another user's 2024 store
  sqs.send("q/cold", {**msg("Tail"), "year": 2019, "tracks_only": True})
  h.handler({}, Context(clock, 900), deps)
  assert deps.ddb.items[("artist", "tail")]["tracks"] == {"N": "10"}
  assert sqs.left("q/hot") == 0 and sqs.left("q/cold") == 0


# ---- track counts from the release dump (AOTY-125) -----------------------------------------------


def dump_msg(title, rg, tracks=11, type_="Album"):
  return {**msg(title), "dump_tracks": {"rg_mbid": rg, "tracks": tracks, "type": type_}}


def test_a_dump_count_is_written_with_no_musicbrainz_request(h, capsys):
  item = {**stored(2019, "rg-t"), "title_key": {"S": "tail"}, "looked_up_at": {"N": "111"}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "tail"): item}))
  deps.env = {**ENV, "CHART_QUEUE_URL": "q/chart.fifo"}
  sqs.send("q/cold", dump_msg("Tail", "rg-t", tracks=11, type_="EP"))
  out = h.handler({}, Context(clock, 900), deps)
  written = deps.ddb.items[("artist", "tail")]
  assert written["tracks"] == {"N": "11"} and written["tracks_type"] == {"S": "EP"}
  assert written["tracks_source"] == {"S": "dump"} and written["looked_up_at"] == {"N": "111"}
  assert written["year"] == {"N": "2019"} and deps.mb.calls == [] and sqs.left("q/cold") == 0
  assert out["dump_tracks"] == 1 and out["written"] == 1
  # The pending pass is poked, through the chart queue, with the key written (AOTY-169).
  assert sqs.charts == [{"pending": True, "keys": written_keys(["Tail"])}]
  line = emf(capsys)
  assert line["dump_tracks"] == 1 and "RunSeconds" in line


def test_a_dump_count_never_replaces_a_count_or_lands_on_another_release_group(h):
  ddb = FakeDDB({
    ("artist", "done"): {**stored(2019, "rg-d", tracks=9), "title_key": {"S": "done"}},
    ("artist", "moved"): {**stored(2019, "rg-new"), "title_key": {"S": "moved"}},
    ("artist", "nul"): {**stored(2019, "rg-n"), "title_key": {"S": "nul"}, "tracks": {"NULL": True}},
  })  # fmt: skip
  before = {k: dict(v) for k, v in ddb.items.items()}
  deps, sqs, clock = world(h, ddb=ddb)
  for title, rg in (("Done", "rg-d"), ("Moved", "rg-old"), ("Nul", "rg-n"), ("Nothing", "rg-x")):
    sqs.send("q/cold", dump_msg(title, rg))
  out = h.handler({}, Context(clock, 900), deps)
  assert deps.ddb.items == before and deps.mb.calls == [] and sqs.left("q/cold") == 0
  assert out["dump_tracks"] == 0 and out["dump_skipped"] == 4


def test_a_key_with_a_sync_message_in_the_same_batch_takes_the_usual_path(h):
  deps, sqs, clock = world(h, years={"Both": "2019-04-01"})
  sqs.send("q/cold", dump_msg("Both", "rg-Both"))
  sqs.send("q/cold", {**msg("Both"), "year": 2019})
  h.handler({}, Context(clock, 900), deps)
  item = deps.ddb.items[("artist", "both")]
  # A past year's cold album takes no live count now (AOTY-141): the dump's answer in the same batch
  # is used, for the release group the lane just matched.
  assert item["tracks"] == {"N": "11"} and item["tracks_source"] == {"S": "dump"}
  assert sqs.left("q/cold") == 0


@pytest.mark.parametrize("bad", [{"rg_mbid": "rg", "tracks": 0}, {"rg_mbid": "", "tracks": 3},
                                 {"rg_mbid": "rg", "tracks": True}, {"tracks": 3}, "x"])  # fmt: skip
def test_a_malformed_dump_payload_is_an_ordinary_message(h, bad):
  item = {**stored(2019, "rg"), "title_key": {"S": "odd"}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "odd"): item}))
  sqs.send("q/cold", {**msg("Odd"), "dump_tracks": bad})
  out = h.handler({}, Context(clock, 900), deps)
  assert out["already_resolved"] == 1 and "tracks" not in deps.ddb.items[("artist", "odd")]


def test_a_failed_track_only_lookup_leaves_the_item_and_the_message(h):
  item = {**stored(2019, "rg-f"), "title_key": {"S": "gone"}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "gone"): item}))
  deps.mb.search = lambda entity, query, limit, deadline=None: None  # MusicBrainz down
  sqs.send("q/hot", {**msg("Gone"), "year": 2019, "tracks_only": True})
  h.handler({}, Context(clock, 900), deps)
  assert deps.ddb.items[("artist", "gone")] == item and sqs.left("q/hot") == 1


def test_a_past_years_miss_costs_no_musicbrainz_request_and_is_counted(h, capsys):
  """AOTY-138, end to end in the lane: a sync's message naming 2019 (its store's listening year), the
  index readable and missing it: stored as a final miss, no search. The same miss named for the
  default year still searches (the control)."""
  s3 = FakeS3([dump_rg("Old", "1994-05-10")])
  deps, sqs, clock = world(h, s3=s3)
  sqs.send("q/cold", msg("Gone") | {"year": 2019})
  out = h.handler({}, Context(clock, 900), deps)
  assert deps.mb.calls == []
  item = deps.ddb.items[("artist", "gone")]
  assert item["year"] == {"NULL": True} and item["year_source"] == {"S": "index_miss"}
  assert out["index_final_misses"] == 1
  line = emf(capsys)
  assert line["index_final_misses"] == 1 and line["index_old_trusted"] == 0
  assert "index_final_misses" not in {m["Name"] for m in line["_aws"]["CloudWatchMetrics"][0]["Metrics"]}
  # AOTY-163: the plain field that takes index-only answers out of the live rate (infra/README.md, mb-slow)
  assert line["index_only"] == 1 and line["AlbumsResolved"] + line["AlbumsMissed"] >= line["index_only"]
  assert "index_only" not in {m["Name"] for m in line["_aws"]["CloudWatchMetrics"][0]["Metrics"]}

  deps, sqs, clock = world(h, s3=s3)
  sqs.send("q/cold", msg("Gone") | {"year": 2026})
  h.handler({}, Context(clock, 900), deps)
  assert deps.mb.calls  # the default year's miss still goes live


def test_a_deferred_cold_count_takes_the_dumps_answer_in_the_same_batch(h):
  item = {**stored(2019, "rg-t"), "title_key": {"S": "tail"}, "looked_up_at": {"N": str(NOW - 3600)}}
  deps, sqs, clock = world(h, ddb=FakeDDB({("artist", "tail"): item}))
  sqs.send("q/cold", {**msg("Tail"), "year": 2019, "tracks_only": True})
  sqs.send("q/cold", dump_msg("Tail", "rg-t", tracks=9))
  h.handler({}, Context(clock, 900), deps)
  written = deps.ddb.items[("artist", "tail")]
  assert written["tracks"] == {"N": "9"} and written["tracks_source"] == {"S": "dump"}
  assert deps.mb.calls == [] and sqs.left("q/cold") == 0

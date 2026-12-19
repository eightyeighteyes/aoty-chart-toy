"""Track counts from the release dump (jobs/index/tracks.py, AOTY-125), then through the real mb lane.

A small real release.tar.xz is served through a fake HTTP (which can drop mid-stream), with fakes of
S3, DynamoDB and SQS shared by the job and the mb handler.
"""

import importlib.util
import io
import json
import random
import tarfile
from pathlib import Path

import pytest

import tracks
from common import dynamo

NOW = 1_797_595_200
DUMP = "20261216-001001"
ENV = {"AOTY_ENV": "test", "STORE_BUCKET": "store", "ALBUMS_TABLE": "albums", "MB_COLD_URL": "q/cold",
       "MB_HOT_URL": "q/hot", "MB_FUNCTION": "mb", "CHART_QUEUE_URL": "q/chart.fifo"}  # fmt: skip


def release(rg, title, *, status="Official", date="2019-03-01", media=(10,), type_="Album", artist="Artist",
            pad=0):  # fmt: skip
  return {
    "id": f"rel-{rg}-{title}-{date}-{status}",
    "title": title,
    "status": status,
    "date": date,
    "artist-credit": [{"name": artist, "joinphrase": "", "artist": {"id": "a-1", "name": artist}}],
    # The release group comes after other nested objects, as in the real dump, and has its own
    # nested artist credit with ids of their own.
    "label-info": [{"label": {"id": "label-1", "name": "L"}}],
    "release-group": {
      "aliases": [],
      "artist-credit": [{"artist": {"id": "a-1"}}],
      "id": rg,
      "primary-type": type_,
      "title": title,
    },  # fmt: skip
    "media": [
      {"position": i + 1, "track-count": n, "tracks": [{"id": f"t{j}"} for j in range(n or 0)]}
      for i, n in enumerate(media)
    ],  # fmt: skip
    "annotation": random.Random(f"{rg}{title}").randbytes(pad).hex(),  # incompressible bulk
  }


DUMP_RELEASES = [
  # rg-tail: a bootleg (more tracks, earlier) loses to the Official; a later Official reissue loses
  # on date; a two-disc deluxe in the same group loses on title (exact title first).
  release("rg-tail", "Tail", status="Bootleg", date="2019-01-01", media=(14,)),
  release("rg-tail", "Tail", date="2019-03-01", media=(6, 5)),  # 11 over two media: the pick
  release("rg-tail", "Tail", date="2021-06-01", media=(12,)),
  release("rg-tail", "Tail (Deluxe)", date="2019-02-01", media=(11, 9)),
  # rg-empty: no medium has a count: never sent, so a 0 is never stored.
  release("rg-empty", "Empty", media=(None,)),
  release("rg-other", "Nobody Wants This", media=(8,)),
  # Parity sample: rg-agree matches the live count; rg-ep the live search typed differently.
  release("rg-agree", "Agree", media=(9,)),
  release("rg-ep", "Ep", media=(5,), type_="EP"),
] + [release(f"rg-pad{i}", f"Pad {i}", pad=2000) for i in range(30)]  # enough bytes for drops mid-stream


def tar_xz(releases):
  body = "".join(json.dumps(r) + "\n" for r in releases).encode()
  out = io.BytesIO()
  with tarfile.open(fileobj=out, mode="w:xz") as tar:
    for name, data in (("mbdump/README", b"hi"), ("mbdump/release", body)):
      info = tarfile.TarInfo(name)
      info.size = len(data)
      tar.addfile(info, io.BytesIO(data))
  return out.getvalue()


class Resp:
  def __init__(self, data, start, drop_at=None, status=None):
    self.data, self.pos, self.drop_at = data, start, drop_at
    self.status = status or (206 if start else 200)
    self.headers = {"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"} if start else {}

  def read(self, n):
    if self.drop_at is not None and self.pos >= self.drop_at:
      raise ConnectionResetError("dropped")
    end = self.pos + n if self.drop_at is None else min(self.pos + n, self.drop_at)
    chunk = self.data[self.pos : end]
    self.pos += len(chunk)
    return chunk

  def close(self):
    pass


class FakeHTTP:
  """Serves the archive from any offset; `drops` are byte offsets where a connection dies."""

  def __init__(self, data, drops=(), bad_resume=False):
    self.data, self.drops, self.bad_resume, self.opens = data, list(drops), bad_resume, []

  def __call__(self, url, user_agent, start=0, timeout=60):
    assert url.endswith(f"/{DUMP}/release.tar.xz")
    self.opens.append(start)
    drop = next((d for d in self.drops if d > start), None)
    return Resp(self.data, start, drop, status=200 if (start and self.bad_resume) else None)


class NoSuchKey(Exception):
  response = {"Error": {"Code": "NoSuchKey"}}


class AWS:
  def __init__(self, items):
    self.albums = {(it["artist_key"], it["title_key"]): dynamo.to_item(it) for it in items}
    self.objects, self.queues, self.n, self.invokes = {}, {"q/hot": [], "q/cold": []}, 0, []

  def scan(self, TableName, ProjectionExpression, ExpressionAttributeNames, ExclusiveStartKey=None, **kw):
    names = {ExpressionAttributeNames.get(a.strip(), a.strip()) for a in ProjectionExpression.split(",")}
    rows = [{a: v for a, v in it.items() if a in names} for it in self.albums.values()]
    # Two pages, to exercise LastEvaluatedKey.
    if ExclusiveStartKey is None and len(rows) > 1:
      return {"Items": rows[:1], "LastEvaluatedKey": {"page": {"S": "2"}}}
    return {"Items": rows[1:] if ExclusiveStartKey else rows}

  def batch_get_item(self, RequestItems):
    ((table, req),) = RequestItems.items()
    hits = [self.albums[(k["artist_key"]["S"], k["title_key"]["S"])] for k in req["Keys"]
            if (k["artist_key"]["S"], k["title_key"]["S"]) in self.albums]  # fmt: skip
    if "ProjectionExpression" in req:
      hits = [{"artist_key": h["artist_key"], "title_key": h["title_key"]} for h in hits]
    return {"Responses": {table: hits}}

  def batch_write_item(self, RequestItems):
    for r in RequestItems["albums"]:
      item = r["PutRequest"]["Item"]
      self.albums[(item["artist_key"]["S"], item["title_key"]["S"])] = item
    return {}

  def get_object(self, Bucket, Key):
    if (Bucket, Key) not in self.objects:
      raise NoSuchKey()
    body = self.objects[(Bucket, Key)]
    return {"Body": io.BytesIO(body)}

  def put_object(self, Bucket, Key, Body, **kw):
    self.objects[(Bucket, Key)] = Body

  def send_message_batch(self, QueueUrl, Entries):
    for e in Entries:
      self.n += 1
      self.queues[QueueUrl].append([f"r{self.n}", e["MessageBody"], False])
    return {"Successful": [{"Id": e["Id"]} for e in Entries]}

  def receive_message(self, QueueUrl, MaxNumberOfMessages, WaitTimeSeconds=0):
    out = []
    for m in self.queues[QueueUrl]:
      if not m[2] and len(out) < MaxNumberOfMessages:
        m[2] = True
        out.append({"ReceiptHandle": m[0], "Body": m[1]})
    return {"Messages": out} if out else {}

  def delete_message_batch(self, QueueUrl, Entries):
    gone = {e["ReceiptHandle"] for e in Entries}
    self.queues[QueueUrl] = [m for m in self.queues[QueueUrl] if m[0] not in gone]
    return {"Successful": []}

  def get_queue_attributes(self, QueueUrl, AttributeNames):
    return {"Attributes": {"ApproximateNumberOfMessages": str(len(self.queues[QueueUrl]))}}

  def invoke(self, **kw):
    self.invokes.append(kw)

  def send_message(self, **kw):  # the chart queue (AOTY-144): recorded as the chart's
    self.invokes.append({"FunctionName": "chart", "Payload": kw["MessageBody"]})

  def item(self, title):
    return dynamo.from_item(self.albums[("artist", title.lower())])

  def sent(self):
    return [json.loads(m[1]) for m in self.queues["q/cold"]]


def item(title, rg, year=2019, **extra):
  return {"artist_key": "artist", "title_key": title.lower(), "artist": "Artist", "album": title, "year": year,
          "rg_mbid": rg, "primary_type": "Album", "lastfm_mbid": None, "looked_up_at": NOW - 86400, **extra}  # fmt: skip


def counted(title, rg, n, type_="Album"):
  return item(title, rg, tracks=n, tracks_type=type_, tracks_source="musicbrainz")


def world(items=None, releases=DUMP_RELEASES, **http_kw):
  aws = AWS(items if items is not None else [
    item("Tail", "rg-tail"),
    item("Empty", "rg-empty"),
    item("Fresh", "rg-not-in-dump"),
    item("Undated", "rg-x", year=None),
    counted("Agree", "rg-agree", 9),
    counted("Ep", "rg-ep", 7, "Album"),
  ])  # fmt: skip
  http = FakeHTTP(tar_xz(releases), **http_kw)
  deps = tracks.Deps(s3=aws, ddb=aws, sqs=aws, env=ENV, user_agent="test", latest_dump=lambda ua: DUMP,
                     http=http, clock=lambda: NOW)  # fmt: skip
  return aws, deps, http


# ---- the job ----------------------------------------------------------------------------------


def test_the_pick_is_pick_releases_and_counts_sum_the_media():
  aws, deps, _ = world()
  out = tracks.run(deps)
  (msg,) = aws.sent()
  assert (msg["title_key"], msg["album"], msg["mbid"]) == ("tail", "Tail", "")
  assert msg["dump_tracks"] == {"rg_mbid": "rg-tail", "tracks": 11, "type": "Album"}
  assert "year" not in msg  # so the lane never treats it as a track-only or first lookup
  assert out["sent"] == 1 and out["wanted_items"] == 3 and out["groups_found"] == 4


def test_a_group_with_no_counted_release_sends_nothing():
  aws, deps, _ = world()
  tracks.run(deps)
  assert all(m["title_key"] != "empty" for m in aws.sent())


def test_parity_compares_same_type_pairs_in_groups_the_dump_has():
  aws, deps, _ = world()
  out = tracks.run(deps)
  assert (out["parity_compared"], out["parity_agree"], out["parity_other_type"]) == (1, 1, 1)
  assert out["parity_failed"] is False


def test_under_the_parity_floor_nothing_is_sent(monkeypatch):
  monkeypatch.setattr(tracks, "PARITY_MIN", 4)
  items = [item("Tail", "rg-tail")] + [counted(f"Pad {i}", f"rg-pad{i}", 99) for i in range(3)]
  items.append(counted("Agree", "rg-agree", 9))
  aws, deps, _ = world(items)
  out = tracks.run(deps)
  assert out["parity_compared"] == 4 and out["parity_agree"] == 1 and out["parity_failed"] is True
  assert out["sent"] == 0 and aws.sent() == []
  # Recorded, so the same dump isn't streamed again for the same answer.
  assert json.loads(aws.objects[("store", "tracks/state.json")])["parity_failed"] is True


def test_a_done_dump_is_skipped_and_the_state_is_written_last():
  aws, deps, http = world()
  tracks.run(deps)
  state = json.loads(aws.objects[("store", "tracks/state.json")])
  assert state["dump"] == DUMP and state["sent"] == 1
  opens = len(http.opens)
  assert tracks.run(deps) == {"skipped": True, "dump": DUMP} and len(http.opens) == opens


def test_a_failed_send_or_stream_writes_no_state():
  aws, deps, _ = world(drops=range(2000, 2010))  # every connection dies a byte later: out of resumes
  aws.objects.pop(("store", "tracks/state.json"), None)
  with pytest.raises(RuntimeError, match="dropped"):
    tracks.run(deps)
  assert ("store", "tracks/state.json") not in aws.objects


def test_nothing_wanted_streams_nothing():
  aws, deps, http = world([counted("Agree", "rg-agree", 9)])
  out = tracks.run(deps)
  assert http.opens == [] and out["sent"] == 0


# ---- the resuming reader ----------------------------------------------------------------------


def test_the_stream_resumes_after_drops_and_reads_the_same():
  aws, deps, http = world(drops=[3000, 9000])
  out = tracks.run(deps)
  assert out["resumes"] == 2 and http.opens[0] == 0 and http.opens[1:] == [3000, 9000]
  assert out["sent"] == 1 and aws.sent()[0]["dump_tracks"]["tracks"] == 11


def test_a_resume_that_isnt_a_206_from_the_offset_fails():
  aws, deps, _ = world(drops=[3000], bad_resume=True)
  with pytest.raises(RuntimeError, match="not 206"):
    tracks.run(deps)


def test_the_archive_is_big_enough_for_the_drop_tests():
  assert len(tar_xz(DUMP_RELEASES)) > 20_000


def test_release_group_id_reads_only_its_object():
  line = json.dumps(release("rg-z", "Z")).encode()
  assert tracks.release_group_id(line) == "rg-z"
  assert tracks.release_group_id(b'{"id": "x"}') is None


# ---- end to end: the job, then the mb lane ----------------------------------------------------


@pytest.fixture(scope="module")
def mb_handler():
  path = Path(__file__).resolve().parent.parent / "lambdas" / "mb" / "handler.py"
  spec = importlib.util.spec_from_file_location("dump_mb_handler", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


class NoMB:
  calls = 0

  def search(self, *a, **kw):
    NoMB.calls += 1
    return []

  def summary(self):
    return {"requests": 0, "throttled": 0, "errors": 0, "retry_after_s": 0.0, "slept_s": 0.0, "server_s": 0.0,
            "deadline_stops": 0}  # fmt: skip


class Ctx:
  def get_remaining_time_in_millis(self):
    return 900_000


def test_the_lane_writes_the_dump_count_with_no_musicbrainz_request(mb_handler):
  """Positive control: on the code before AOTY-125 the lane deletes these messages as resolved
  (their items exist) and writes nothing, so the item has no count."""
  aws, deps, _ = world()
  tracks.run(deps)
  NoMB.calls = 0
  mb_deps = mb_handler.Deps(sqs=aws, ddb=aws, lambda_=aws, mb=NoMB(), lastfm_client=None, env=ENV,
                            clock=lambda: NOW, mono=lambda: 0.0, sleep=lambda s: None)  # fmt: skip
  mb_handler.handler({}, Ctx(), mb_deps)
  tail = aws.item("Tail")
  assert (tail["tracks"], tail["tracks_type"], tail["tracks_source"]) == (11, "Album", "dump")
  assert tail["year"] == 2019 and tail["looked_up_at"] == NOW - 86400
  assert "tracks" not in aws.item("Empty") and NoMB.calls == 0 and aws.queues["q/cold"] == []
  assert any(kw["FunctionName"] == "chart" for kw in aws.invokes)  # charts waiting on it rebuild

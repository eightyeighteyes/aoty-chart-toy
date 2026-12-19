"""AOTY-124 end to end: a past year's album past rank 150 gets a track count and ranks. AOTY-132: the
same for a group's chart of that year, which no member's user chart stands behind.

The real sync, mb and chart handlers, joined through one small in-memory AWS (DynamoDB, S3, SQS,
Lambda invokes routed by hand) and a fake MusicBrainz. Before AOTY-124 sync only re-sent a past
year's top 150 for a count, and the lane only counted hot albums, so an album dated the year at rank
180 read as a single (no count) and never reached the chart, which said nothing about it.
"""

import calendar
import gzip
import importlib.util
import json
import re
from pathlib import Path

import pytest

import sync_core
from common import dynamo
from common.albumkey import album_key, join_key, split_key

ROOT = Path(__file__).resolve().parent.parent / "lambdas"
NOW = calendar.timegm((2026, 12, 18, 12, 0, 0))
YEAR = 2019
ENV = {
  "AOTY_ENV": "test",
  "USERS_TABLE": "users",
  "ALBUMS_TABLE": "albums",
  "GUARD_TABLE": "guard",
  "GROUPS_TABLE": "groups",
  "STORE_BUCKET": "store",
  "SITE_BUCKET": "site",
  "SITE_PREFIX": "toys/aoty-test/",
  "BASE_PATH": "/toys/aoty-test/",
  "PUBLIC_ORIGIN": "https://kamp.fm",
  "SYNC_QUEUE_URL": "q/sync",
  "MB_HOT_URL": "q/hot",
  "MB_COLD_URL": "q/cold",
  "MB_FUNCTION": "mb",
  "CHART_FUNCTION": "chart",
  "CHART_QUEUE_URL": "q/chart.fifo",  # chart requests go through its queue (AOTY-144)
}


def load(name, path):
  spec = importlib.util.spec_from_file_location(name, path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


@pytest.fixture(scope="module")
def handlers():
  return (
    load("e2e_sync_handler", ROOT / "sync" / "handler.py"),
    load("e2e_mb_handler", ROOT / "mb" / "handler.py"),
    load("e2e_chart_handler", ROOT / "chart" / "handler.py"),
  )


# ---- one small AWS ----------------------------------------------------------------------------


def py(av):
  """An attribute value as Python, maps and lists included (dynamo.from_item drops them)."""
  ((t, v),) = av.items()
  if t == "M":
    return {k: py(x) for k, x in v.items()}
  if t == "L":
    return [py(x) for x in v]
  if t == "NULL":
    return None
  if t == "N":
    return int(v) if v.lstrip("-").isdigit() else float(v)
  return v


class NoSuchKey(Exception):
  response = {"Error": {"Code": "NoSuchKey"}}


class ConditionFailed(Exception):
  response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class AWS:
  def __init__(self):
    self.users, self.albums, self.objects = {}, {}, {}
    self.groups = {}  # (pk, sk) -> plain item (AOTY-132)
    self.queues = {"q/hot": [], "q/cold": []}  # [receipt, body, in flight]
    self.invokes, self.n = [], 0

  # DynamoDB
  def get_item(self, TableName, Key, **kw):
    row = self.users.get(Key["username"]["S"]) if TableName == "users" else None
    if not row:
      return {}
    return {"Item": dynamo.to_item({k: v for k, v in row.items() if isinstance(v, int | str)})}

  def update_item(self, TableName, Key, UpdateExpression, ExpressionAttributeValues=None,
                  ExpressionAttributeNames=None, ConditionExpression=None, **kw):  # fmt: skip
    names, values = ExpressionAttributeNames or {}, ExpressionAttributeValues or {}
    if TableName == "groups":  # the chart builder's meta writes, and the api's create claim (AOTY-136)
      row = self.groups.get((Key["pk"]["S"], Key["sk"]["S"]))
      if row is None:
        raise ConditionFailed()
      if ConditionExpression != "attribute_exists(pk)":
        assert "window_create_at" in ConditionExpression  # groups_store.CLAIM_CREATE
        if row.get("window_create_at", py(values[":cut"])) > py(values[":cut"]):
          raise ConditionFailed()
    elif TableName != "users":
      return {}  # the guard table's counters
    else:
      row = self.users.setdefault(Key["username"]["S"], {"username": Key["username"]["S"]})
    sets, _, removes = UpdateExpression.removeprefix("SET ").partition(" REMOVE ")
    for part in sets.split(", "):
      name, value = part.split(" = ")
      row[names.get(name, name)] = py(values[value])
    for name in filter(None, removes.split(", ")):
      row.pop(names.get(name, name), None)
    return {}

  def batch_get_item(self, RequestItems):
    ((table, req),) = RequestItems.items()
    assert table == "albums" and len(req["Keys"]) <= 100
    names = req.get("ExpressionAttributeNames", {})
    wanted = None
    if "ProjectionExpression" in req:
      wanted = {names.get(a.strip(), a.strip()) for a in req["ProjectionExpression"].split(",")}
    hits = []
    for k in req["Keys"]:
      item = self.albums.get((k["artist_key"]["S"], k["title_key"]["S"]))
      if item is not None:
        hits.append({a: v for a, v in item.items() if wanted is None or a in wanted})
    return {"Responses": {table: hits}, "UnprocessedKeys": {}}

  def batch_write_item(self, RequestItems):
    for r in RequestItems["albums"]:
      item = r["PutRequest"]["Item"]
      self.albums[(item["artist_key"]["S"], item["title_key"]["S"])] = item
    return {}

  def query(self, TableName, IndexName=None, **kw):
    if TableName == "users" and IndexName == "pending":  # the sparse pending GSI (AOTY-127)
      rows = [r for r in self.users.values() if r.get("pending_gsi") == "1"]
      return {"Items": [dynamo.to_item({"username": r["username"]}) for r in rows]}
    assert TableName == "groups"
    v = {k: py(x) for k, x in (kw.get("ExpressionAttributeValues") or {}).items()}
    if IndexName == "pending":  # the groups table's (AOTY-132): KEYS_ONLY
      rows = [{"pk": r["pk"], "sk": r["sk"]} for r in self.groups.values() if r.get("pending_gsi") == "1"]
    elif IndexName == "by_member":
      rows = [{"pk": r["pk"], "sk": r["sk"]} for r in self.groups.values() if r.get("username") == v[":u"]]
    else:
      assert IndexName is None and kw.get("ConsistentRead")
      rows = [r for (p, _), r in sorted(self.groups.items()) if p == v[":pk"]]
    return {"Items": [dynamo.to_item(r) for r in rows]}

  def scan(self, TableName, FilterExpression, ProjectionExpression, ExpressionAttributeValues, **kw):
    # Only the chart builder's one-time GSI migration Scans (AOTY-127).
    rows = [
      r
      for r in self.users.values()
      if (r.get("pending_charts") or 0) > 0 or (r.get("chart_pending") or 0) > 0
    ]
    return {"Items": [dynamo.to_item({"username": r["username"]}) for r in rows]}

  # S3
  def get_object(self, Bucket, Key):
    if (Bucket, Key) not in self.objects:
      raise NoSuchKey()
    body = self.objects[(Bucket, Key)]

    class Body:
      def read(self):
        return body

    return {"Body": Body()}

  def put_object(self, Bucket, Key, Body, **kw):
    self.objects[(Bucket, Key)] = Body if isinstance(Body, bytes) else Body.encode()

  def delete_object(self, Bucket, Key):
    self.objects.pop((Bucket, Key), None)

  def list_objects_v2(self, Bucket, Prefix, **kw):
    return {"Contents": [{"Key": k} for b, k in sorted(self.objects) if b == Bucket and k.startswith(Prefix)]}

  # SQS
  def send_message_batch(self, QueueUrl, Entries):
    for e in Entries:
      self.n += 1
      self.queues[QueueUrl].append([f"r{self.n}", e["MessageBody"], False])
    return {"Successful": [{"Id": e["Id"]} for e in Entries], "Failed": []}

  def receive_message(self, QueueUrl, MaxNumberOfMessages, WaitTimeSeconds=0, **kw):
    out = []
    for m in self.queues[QueueUrl]:
      if not m[2] and len(out) < MaxNumberOfMessages:
        m[2] = True
        out.append({"ReceiptHandle": m[0], "Body": m[1]})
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
    return {
      "Attributes": {"ApproximateNumberOfMessages": str(sum(1 for m in self.queues[QueueUrl] if not m[2]))}
    }

  # Lambda
  def invoke(self, FunctionName, InvocationType, Payload):
    self.invokes.append((FunctionName, json.loads(Payload)))

  # The chart queue (AOTY-144): its requests join the same list, as the chart's, for take("chart").
  def send_message(self, QueueUrl, MessageBody, MessageGroupId=None, MessageDeduplicationId=None, **kw):
    assert QueueUrl == "q/chart.fifo" and MessageGroupId == "charts" and MessageDeduplicationId
    self.invokes.append(("chart", json.loads(MessageBody)))

  def take(self, name):
    out = [p for f, p in self.invokes if f == name]
    self.invokes = [(f, p) for f, p in self.invokes if f != name]
    return out

  def messages(self, url):
    return [json.loads(m[1]) for m in self.queues[url]]


class Clock:
  def __init__(self):
    self.t = 0.0

  def __call__(self):
    return self.t


class Context:
  def __init__(self, clock, budget_s=900):
    self.clock, self.end = clock, clock.t + budget_s

  def get_remaining_time_in_millis(self):
    return int((self.end - self.clock.t) * 1000)


class FakeMB:
  """Release-group searches answer `years` (title -> date); release searches have 10 tracks."""

  def __init__(self, clock, years):
    self.clock, self.years, self.calls = clock, years, []

  def search(self, entity, query, limit, deadline=None):
    self.calls.append(entity)
    self.clock.t += 1
    out = []
    if entity == "release-group":
      for artist, title in re.findall(r'artist:"([^"]*)" AND releasegroup:"([^"]*)"', query):
        out.append({"id": f"rg-{title}", "title": title, "first-release-date": self.years.get(title, "1994"),
                    "primary-type": "Album", "artist-credit": [{"name": artist}]})  # fmt: skip
    else:
      for artist, title in re.findall(r'artist:"([^"]*)" AND release:"([^"]*)"', query):
        out.append({"title": title, "status": "Official", "date": "2019-03-01", "track-count": 10,
                    "release-group": {"primary-type": "Album"}, "artist-credit": [{"name": artist}]})  # fmt: skip
    return out

  def summary(self):
    return {"requests": len(self.calls), "throttled": 0, "errors": 0, "retry_after_s": 0.0, "slept_s": 0.0,
            "server_s": 0.0, "deadline_stops": 0}  # fmt: skip


class NoLastfm:
  calls = 0

  def album_track_count(self, artist, album):
    return None

  def album_image(self, artist, album):
    return ""


# ---- the world --------------------------------------------------------------------------------


def name(i):
  return f"Artist {i % 37}", f"Album {i:03d}"


def key(i):
  return join_key(album_key(*name(i)))


def album_item(i, year, tracks=None, counted=True):
  a, t = split_key(key(i))
  item = {"artist_key": {"S": a}, "title_key": {"S": t}, "year": {"N": str(year)}, "rg_mbid": {"S": f"rg-{i}"},
          "primary_type": {"S": "Album"}, "looked_up_at": {"N": str(NOW - 86400)}}  # fmt: skip
  if counted:
    item |= {
      "tracks": {"N": str(tracks or 10)},
      "tracks_type": {"S": "Album"},
      "tracks_source": {"S": "musicbrainz"},
    }
  return item


def world(n_albums, dated):
  """A settled 2019 store of n_albums (album i has n_albums - i plays), every album with an item:
  1994 and counted, except `dated` {i: counted?}, which are dated 2019."""
  aws = AWS()
  store = sync_core.new_store(YEAR)
  sync_core.empty_year(store, NOW)  # one whole-year range, fetched and settled
  (week,) = store["weeks"].values()
  for i in range(n_albums):
    week["plays"][key(i)] = n_albums - i
    artist, album = name(i)
    store["albums"][key(i)] = {"artist": artist, "album": album, "mbid": "", "image": "", "resolved": True}
    counted = dated.get(i, True)
    aws.albums[split_key(key(i))] = album_item(i, YEAR if i in dated else 1994, counted=counted)
  aws.objects[("store", f"users/alice/{YEAR}/weeks.json.gz")] = gzip.compress(json.dumps(store).encode())
  aws.users["alice"] = {"username": "alice", "display_name": "alice", "display_name_at": NOW,
                        "registered_year": 2010, "last_synced_at": NOW - 86400}  # fmt: skip
  return aws


def chart_of(aws):
  return json.loads(aws.objects[("site", f"toys/aoty-test/data/users/alice/{YEAR}/chart.json")])


def ranked(chart):
  return [chart["albums"][i]["album"] for i, _ in chart["rankings"]["album"]]


def run_line(handlers, aws):
  """A visit's sync of 2019, its chart build, the mb lane, then the chart's pending pass.
  Returns (chart after the sync's build, chart after the lane drained)."""
  sync_h, mb_h, chart_h = handlers
  sync_deps = sync_h.Deps(s3=aws, ddb=aws, sqs=aws, lambda_=aws, lastfm_client=NoLastfm(), env=ENV,
                          clock=lambda: NOW, sleep=lambda s: None)  # fmt: skip
  assert sync_h.sync_user({"username": "alice", "year": YEAR, "chart": {"year": YEAR, "all": False}}, None,
                          sync_deps) == "done"  # fmt: skip
  chart_deps = chart_h.Deps(
    s3=aws, ddb=aws, env=ENV, clock=lambda: NOW, mono=lambda: 0.0, sleep=lambda s: None
  )
  for poke in aws.take("chart"):
    chart_h.handler(poke, None, chart_deps)
  before = chart_of(aws)

  clock = Clock()
  mb_deps = mb_h.Deps(sqs=aws, ddb=aws, lambda_=aws, mb=FakeMB(clock, {}), lastfm_client=NoLastfm(), env=ENV,
                      clock=lambda: NOW, mono=clock, sleep=lambda s: None)  # fmt: skip
  aws.take("mb")
  mb_h.handler({}, Context(clock), mb_deps)
  for poke in aws.take("chart"):
    chart_h.handler(poke, None, chart_deps)
  return before, chart_of(aws)


def dump_answer(handlers, aws, i, tracks=10, at=NOW):
  """The release dump task's answer for album i (AOTY-125's mb-cold message), through the lane, then
  the chart builder's pokes, at clock `at` (AOTY-141: past years' cold counts come this way)."""
  _, mb_h, chart_h = handlers
  a, t = split_key(key(i))
  artist, album = name(i)
  aws.send_message_batch("q/cold", [{"Id": "d", "MessageBody": json.dumps({
    "artist_key": a, "title_key": t, "artist": artist, "album": album, "mbid": "",
    "dump_tracks": {"rg_mbid": f"rg-{i}", "tracks": tracks, "type": "Album"}})}])  # fmt: skip
  clock = Clock()
  mb_deps = mb_h.Deps(sqs=aws, ddb=aws, lambda_=aws, mb=FakeMB(clock, {}), lastfm_client=NoLastfm(), env=ENV,
                      clock=lambda: at, mono=clock, sleep=lambda s: None)  # fmt: skip
  aws.take("mb")
  mb_h.handler({}, Context(clock), mb_deps)
  chart_deps = chart_h.Deps(
    s3=aws, ddb=aws, env=ENV, clock=lambda: at, mono=lambda: 0.0, sleep=lambda s: None
  )
  for poke in aws.take("chart") or [{"pending": True}]:
    chart_h.handler(poke, None, chart_deps)


# ---- tests ------------------------------------------------------------------------------------


def test_an_album_dated_the_year_past_rank_150_gets_a_count_and_ranks(handlers):
  aws = world(200, {1: True, 3: False, 180: False})  # 3 (top 150) and 180 (the tail) never counted
  before, after = run_line(handlers, aws)

  # The sync's chart: the uncounted ones read as singles. It's "still checking" its top (3); 180, in
  # the tail, waits quietly (AOTY-141).
  assert ranked(before) == ["Album 001"]
  assert before["pending_top"] == 1 and before["pending"] == 2
  # The lane counted 3 live (it came hot); 180 came cold and waits for the release dump's count.
  assert all(not aws.queues[q] for q in aws.queues)
  assert "tracks" not in aws.albums[split_key(key(180))]
  assert ranked(after) == ["Album 001", "Album 003"]
  assert after["pending_top"] == 0 and after["pending"] == 1
  # The dump task's answer reaches the chart through the lane; the cold change waits its floor (AOTY-139).
  chart_h = handlers[2]
  dump_answer(handlers, aws, 180, at=NOW + chart_h.PENDING_COLD_S + 1)
  final = chart_of(aws)
  assert aws.albums[split_key(key(180))]["tracks_source"] == {"S": "dump"}
  assert ranked(final) == ["Album 001", "Album 003", "Album 180"]
  assert final["pending_top"] == 0 and final["pending"] == 0
  assert aws.users["alice"]["chart_pending_2019"] == 0  # a year's own field (common/yearfields)


def test_the_tail_goes_cold_and_the_top_goes_hot(handlers):
  sync_h, _, _ = handlers
  aws = world(200, {3: False, 180: False})
  deps = sync_h.Deps(s3=aws, ddb=aws, sqs=aws, lambda_=aws, lastfm_client=NoLastfm(), env=ENV,
                     clock=lambda: NOW, sleep=lambda s: None)  # fmt: skip
  sync_h.sync_user({"username": "alice", "year": YEAR}, None, deps)
  assert [(m["title_key"], m["year"], m["tracks_only"]) for m in aws.messages("q/hot")] == [
    ("album 003", 2019, True)
  ]
  assert [(m["title_key"], m["year"], m["tracks_only"]) for m in aws.messages("q/cold")] == [
    ("album 180", 2019, True)
  ]


def test_a_store_of_150_or_fewer_sends_what_it_always_did(handlers):
  """The control (passes on the code before AOTY-124 too): within the top 150, the uncounted album
  is sent hot for its count, nothing goes cold, and it ranks once counted."""
  sync_h, _, _ = handlers
  aws = world(150, {1: True, 3: False})
  deps = sync_h.Deps(s3=aws, ddb=aws, sqs=aws, lambda_=aws, lastfm_client=NoLastfm(), env=ENV,
                     clock=lambda: NOW, sleep=lambda s: None)  # fmt: skip
  sync_h.sync_user({"username": "alice", "year": YEAR}, None, deps)
  assert [m["title_key"] for m in aws.messages("q/hot")] == ["album 003"] and aws.messages("q/cold") == []


def test_a_landed_count_reaches_the_chart_without_another_sync(handlers):
  """Before AOTY-124 a chart with nothing undated had pending 0, so the pending pass never looked at
  it again: even a top-150 album's count waited for the user's next sync to show."""
  aws = world(150, {1: True, 3: False})
  _, after = run_line(handlers, aws)
  assert ranked(after) == ["Album 001", "Album 003"]


def test_a_group_chart_of_the_year_fills_in_when_its_counts_land(handlers):
  """AOTY-132: a group visit's sync makes no user chart (AOTY-122's origin: group), so no member chart
  is pending, and before this the group's 2019 chart never rebuilt: its uncounted albums waited for a
  member's next sync. Now the group's own pending pass rebuilds it once the lane counts them."""
  sync_h, mb_h, chart_h = handlers
  aws = world(200, {1: True, 3: False, 180: False})
  aws.groups[("group#crew", "meta")] = {"pk": "group#crew", "sk": "meta", "name": "crew", "owner": "alice",
                                         "member_count": 1}  # fmt: skip
  aws.groups[("group#crew", "member#alice")] = {"pk": "group#crew", "sk": "member#alice", "username": "alice"}
  sync_deps = sync_h.Deps(s3=aws, ddb=aws, sqs=aws, lambda_=aws, lastfm_client=NoLastfm(), env=ENV,
                          clock=lambda: NOW, sleep=lambda s: None)  # fmt: skip
  visit = {"year": YEAR, "all": False, "origin": "group"}
  assert sync_h.sync_user({"username": "alice", "year": YEAR, "chart": visit}, None, sync_deps) == "done"
  chart_deps = chart_h.Deps(
    s3=aws, ddb=aws, env=ENV, clock=lambda: NOW, mono=lambda: 0.0, sleep=lambda s: None
  )
  for poke in aws.take("chart"):
    chart_h.handler(poke, None, chart_deps)
  assert ("site", f"toys/aoty-test/data/users/alice/{YEAR}/chart.json") not in aws.objects  # no user chart
  chart_h.handler(
    {"group": "crew", "chart": {"year": YEAR}}, None, chart_deps
  )  # a window build, sent by hand
  path = ("site", f"toys/aoty-test/data/groups/crew/{YEAR}/chart.json")
  before = json.loads(aws.objects[path])
  assert [before["albums"][i]["album"] for i, _ in before["rankings"]["album"]] == ["Album 001"]
  assert before["pending_top"] == 1 and before["pending"] == 2  # 3 in the top, 180 in the tail

  clock = Clock()
  mb_deps = mb_h.Deps(sqs=aws, ddb=aws, lambda_=aws, mb=FakeMB(clock, {}), lastfm_client=NoLastfm(), env=ENV,
                      clock=lambda: NOW, mono=clock, sleep=lambda s: None)  # fmt: skip
  aws.take("mb")
  mb_h.handler({}, Context(clock), mb_deps)
  pokes = aws.take("chart")
  assert pokes  # the lane's pending poke
  for poke in pokes:
    chart_h.handler(poke, None, chart_deps)
  after = json.loads(aws.objects[path])
  assert [after["albums"][i]["album"] for i, _ in after["rankings"]["album"]] == ["Album 001", "Album 003"]
  assert after["pending_top"] == 0 and after["pending"] == 1  # 180 waits for the dump (AOTY-141)
  dump_answer(handlers, aws, 180, at=NOW + chart_h.GROUP_PENDING_MIN_S + 1)
  final = json.loads(aws.objects[path])
  assert [final["albums"][i]["album"] for i, _ in final["rankings"]["album"]] == ["Album 001", "Album 003",
                                                                                    "Album 180"]  # fmt: skip
  assert final["pending_top"] == 0 and final["pending"] == 0
  assert "pending_gsi" not in aws.groups[("group#crew", "meta")]


def test_a_group_visit_to_a_new_window_gets_its_chart(handlers):
  """AOTY-136: a visit to the group's 2019 page queues members' syncs (origin: group), which only rebuild
  windows already indexed. Before this nothing created the window, so the page said "making this
  group's chart" for good. The api's own create (_create_window, the real code, through its create
  claim) asks the chart builder, which builds it; the members' syncs then keep it fresh."""
  sync_h, mb_h, chart_h = handlers
  api_h = load("e2e_api_handler", ROOT / "api" / "handler.py")
  aws = world(200, {1: True, 3: False})
  aws.groups[("group#crew", "meta")] = {"pk": "group#crew", "sk": "meta", "name": "crew", "owner": "alice",
                                         "member_count": 1}  # fmt: skip
  aws.groups[("group#crew", "member#alice")] = {"pk": "group#crew", "sk": "member#alice", "username": "alice"}
  sync_deps = sync_h.Deps(s3=aws, ddb=aws, sqs=aws, lambda_=aws, lastfm_client=NoLastfm(), env=ENV,
                          clock=lambda: NOW, sleep=lambda s: None)  # fmt: skip
  chart_deps = chart_h.Deps(
    s3=aws, ddb=aws, env=ENV, clock=lambda: NOW, mono=lambda: 0.0, sleep=lambda s: None
  )
  api_deps = api_h.Deps(ddb=aws, sqs=aws, env=ENV, lam=aws, clock=lambda: NOW)
  path = ("site", f"toys/aoty-test/data/groups/crew/{YEAR}/chart.json")

  # The visit: the members' syncs (as request_sync queues them), then the window's create.
  visit = {"year": YEAR, "all": False, "origin": "group"}
  assert sync_h.sync_user({"username": "alice", "year": YEAR, "chart": visit}, None, sync_deps) == "done"
  for poke in aws.take("chart"):
    chart_h.handler(poke, None, chart_deps)
  assert path not in aws.objects  # the members' syncs alone never make the window
  meta, _ = api_h.groups_store.load(api_deps, "crew")
  assert api_h._create_window(api_deps, "crew", meta, YEAR, False, NOW) is True
  for poke in aws.take("chart"):
    chart_h.handler(poke, None, chart_deps)
  chart = json.loads(aws.objects[path])
  assert [chart["albums"][i]["album"] for i, _ in chart["rankings"]["album"]] == ["Album 001"]

  # Indexed now: a second visit asks for nothing, and the lane's counts reach it through the pass.
  meta, _ = api_h.groups_store.load(api_deps, "crew")
  assert api_h._create_window(api_deps, "crew", meta, YEAR, False, NOW + 120) is False
  clock = Clock()
  mb_deps = mb_h.Deps(sqs=aws, ddb=aws, lambda_=aws, mb=FakeMB(clock, {}), lastfm_client=NoLastfm(), env=ENV,
                      clock=lambda: NOW, mono=clock, sleep=lambda s: None)  # fmt: skip
  aws.take("mb")
  mb_h.handler({}, Context(clock), mb_deps)
  for poke in aws.take("chart"):
    chart_h.handler(poke, None, chart_deps)
  chart = json.loads(aws.objects[path])
  assert [chart["albums"][i]["album"] for i, _ in chart["rankings"]["album"]] == ["Album 001", "Album 003"]

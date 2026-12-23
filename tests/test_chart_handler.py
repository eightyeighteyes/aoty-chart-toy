"""The chart builder handler (lambdas/chart/handler.py) against in-memory fakes of S3 and DynamoDB."""

import calendar
import gzip
import importlib.util
import json
import re
import threading
from pathlib import Path

import pytest

import sync_core
from common import dynamo
from common.albumkey import album_key, join_key, split_key

HANDLER = Path(__file__).resolve().parent.parent / "lambdas" / "chart" / "handler.py"
NOW = calendar.timegm((2026, 11, 22, 12, 0, 0))
ENV = {
  "AOTY_ENV": "test",
  "USERS_TABLE": "users",
  "ALBUMS_TABLE": "albums",
  "GROUPS_TABLE": "groups",
  "STORE_BUCKET": "store",
  "SITE_BUCKET": "site",
  "SITE_PREFIX": "toys/aoty-test/",
  "BASE_PATH": "/toys/aoty-test/",
  "PUBLIC_ORIGIN": "https://kamp.fm",
}
# The default year's (NOW is in 2026) chart and its link preview page: nothing yearless is written (no
# chart.json since AOTY-126, no og.html or og.png since AOTY-173; kamp-site's bare-path bots read these).
CHART = ("site", "toys/aoty-test/data/users/alice/2026/chart.json")
OG = ("site", "toys/aoty-test/data/users/alice/2026/og.html")
LEGACY_CHART = ("site", "toys/aoty-test/data/users/alice/chart.json")  # never written (AOTY-126)
OG_META = {"ContentType": "text/html; charset=utf-8", "CacheControl": "max-age=300"}
PENDING = ("store", "users/alice/2026/chart_pending.json")


@pytest.fixture(scope="module")
def h():
  spec = importlib.util.spec_from_file_location("chart_handler", HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def key(artist, album):
  return join_key(album_key(artist, album))


class FakeS3:
  class NoSuchKey(Exception):
    response = {"Error": {"Code": "NoSuchKey"}}

  def __init__(self):
    self.objects, self.meta = {}, {}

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
    self.meta[(Bucket, Key)] = kw

  def delete_object(self, Bucket, Key):
    self.objects.pop((Bucket, Key), None)

  def put_store(self, plays, username="alice", year=2026):
    store = sync_core.new_store(year)
    store["weeks"]["1767225600"] = {
      "to": 0,
      "fetched_at": NOW,
      "plays": {key(*a): n for a, n in plays.items()},
    }
    for a in plays:
      store["albums"][key(*a)] = {"artist": a[0], "album": a[1], "mbid": "", "image": ""}
    self.objects[("store", f"users/{username}/{year}/weeks.json.gz")] = gzip.compress(
      json.dumps(store).encode()
    )

  def json(self, loc):
    return json.loads(self.objects[loc])

  def list_objects_v2(self, Bucket, Prefix):
    return {"Contents": [{"Key": k} for b, k in sorted(self.objects) if b == Bucket and k.startswith(Prefix)]}


class ConditionFailed(Exception):
  response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeDDB:
  def __init__(self, unprocessed_once=False):
    self.users, self.albums = {}, {}
    self.groups = {}  # (pk, sk) -> plain item (AOTY-48)
    self.unprocessed_once, self.batch_gets, self.projections = unprocessed_once, 0, []
    # Every albums key answered, in order (AOTY-150: count keys, not calls), and a hook called before
    # each BatchGetItem, to change the table in the middle of a run.
    self.requested, self.before_get = [], None

  def add_group(self, slug, members, name=None, **meta):
    pk = f"group#{slug}"
    self.groups[(pk, "meta")] = {"pk": pk, "sk": "meta", "name": name or slug, "owner": members[0] if members else "x",
                                 "member_count": len(members), **meta}  # fmt: skip
    for m in members:
      self.groups[(pk, f"member#{m}")] = {"pk": pk, "sk": f"member#{m}", "username": m}

  def query(self, TableName, KeyConditionExpression, ExpressionAttributeValues, IndexName=None, **kw):
    if TableName == "users":
      # The sparse pending GSI (AOTY-127): only rows carrying the key, as the string "1".
      assert IndexName == "pending" and KeyConditionExpression == "#k = :p"
      assert kw["ExpressionAttributeNames"] == {"#k": "pending_gsi"} and ExpressionAttributeValues == {
        ":p": {"S": "1"}
      }
      self.pending_queries = getattr(self, "pending_queries", 0) + 1
      rows = [{"username": r["username"]} for r in self.users.values() if r.get("pending_gsi") == "1"]
      return {"Items": [dynamo.to_item(r) for r in rows]}
    assert TableName == "groups"
    v = dynamo.from_item(ExpressionAttributeValues)
    if IndexName == "by_member":
      assert KeyConditionExpression == "username = :u"
      rows = [{"pk": it["pk"], "sk": it["sk"], "username": it["username"]}
              for it in self.groups.values() if it.get("username") == v[":u"]]  # fmt: skip
    elif IndexName == "pending":
      # The groups table's sparse pending GSI (AOTY-132): KEYS_ONLY, metas carrying the key as "1".
      assert KeyConditionExpression == "#k = :p" and kw["ExpressionAttributeNames"] == {"#k": "pending_gsi"}
      assert v == {":p": "1"}
      self.group_pending_queries = getattr(self, "group_pending_queries", 0) + 1
      rows = [{"pk": it["pk"], "sk": it["sk"]} for it in self.groups.values() if it.get("pending_gsi") == "1"]
    else:
      assert IndexName is None and KeyConditionExpression == "pk = :pk" and kw.get("ConsistentRead")
      rows = [it for (p, _), it in sorted(self.groups.items()) if p == v[":pk"]]
    return {"Items": [dynamo.to_item(r) for r in rows]}

  def add_album(self, artist, album, **fields):
    a, t = album_key(artist, album)
    self.albums[join_key((a, t))] = {"artist_key": a, "title_key": t, "year": 2026, "tracks": 10,
                                     "tracks_type": "Album", "rg_mbid": "rg", **fields}  # fmt: skip

  def get_item(self, TableName, Key):
    row = self.users.get(Key["username"]["S"])
    return {"Item": dynamo.to_item(row)} if row else {}

  def update_item(
    self, TableName, Key, UpdateExpression, ExpressionAttributeValues, ExpressionAttributeNames=None,
    ConditionExpression=None,
  ):  # fmt: skip
    if TableName == "groups":
      assert ConditionExpression == "attribute_exists(pk)"
      assert UpdateExpression in (
        "SET chart_read_at = :r", "SET chart_read_at = :r, chart_built_at = :t",
        # the group's chart index (AOTY-122), with the pending mark (AOTY-132)
        "SET charts = :c, #k = :p", "SET charts = :c REMOVE #k",
      )  # fmt: skip
      key = (Key["pk"]["S"], Key["sk"]["S"])
      if key not in self.groups:
        raise ConditionFailed()
      names = ExpressionAttributeNames or {}
      sets, _, removes = UpdateExpression.removeprefix("SET ").partition(" REMOVE ")
      for part in sets.split(", "):
        field, value = part.split(" = ")
        if names.get(field) == "pending_gsi":
          assert ExpressionAttributeValues[value] == {"S": "1"}  # a GSI key of another type fails the write
        self.groups[key][names.get(field, field)] = dynamo.from_item({"v": ExpressionAttributeValues[value]})[
          "v"
        ]
      for field in filter(None, removes.split(", ")):
        self.groups[key].pop(names.get(field, field), None)
      return
    if ConditionExpression == "pending_charts > :zero OR chart_pending > :zero":  # the GSI migration
      assert UpdateExpression == "SET #k = :p" and ExpressionAttributeNames == {"#k": "pending_gsi"}
      assert ExpressionAttributeValues[":p"] == {"S": "1"}
      row = self.users.get(Key["username"]["S"])
      if not row or not ((row.get("pending_charts") or 0) > 0 or (row.get("chart_pending") or 0) > 0):
        raise ConditionFailed()
      row["pending_gsi"] = "1"
      return
    row = self.users.setdefault(Key["username"]["S"], {"username": Key["username"]["S"]})
    if ConditionExpression is not None:  # only the earliest_year floor's (AOTY-116)
      assert UpdateExpression == "SET earliest_year = :y"
      assert ConditionExpression == "attribute_not_exists(earliest_year) OR earliest_year > :y"
      y = int(ExpressionAttributeValues[":y"]["N"])
      if "earliest_year" in row and not row["earliest_year"] > y:
        raise ConditionFailed()
      row["earliest_year"] = y
      return
    sets, _, removes = UpdateExpression.removeprefix("SET ").partition(" REMOVE ")
    for part in sets.split(", "):
      name, value = part.split(" = ")
      if ExpressionAttributeNames[name] == "pending_gsi":
        # A GSI key of any other type fails the whole write in DynamoDB (AOTY-127).
        assert ExpressionAttributeValues[value] == {"S": "1"}
      row[ExpressionAttributeNames[name]] = dynamo.from_item({"v": ExpressionAttributeValues[value]})["v"]
    for name in filter(None, removes.split(", ")):
      row.pop(ExpressionAttributeNames[name], None)

  def batch_get_item(self, RequestItems):
    self.batch_gets += 1
    ((table, req),) = RequestItems.items()
    assert table == "albums" and len(req["Keys"]) <= 100
    self.projections.append(req.get("ProjectionExpression"))
    if self.before_get:
      self.before_get(self)
    if self.unprocessed_once:
      self.unprocessed_once = False
      return {"Responses": {table: []}, "UnprocessedKeys": RequestItems}
    self.requested += [join_key((k["artist_key"]["S"], k["title_key"]["S"])) for k in req["Keys"]]
    # As DynamoDB: only the attributes the projection names, so a build reading one it left out fails.
    names = req.get("ExpressionAttributeNames", {})
    wanted = None
    if "ProjectionExpression" in req:
      wanted = {names.get(a.strip(), a.strip()) for a in req["ProjectionExpression"].split(",")}
    hits = []
    for k in req["Keys"]:
      item = self.albums.get(join_key((k["artist_key"]["S"], k["title_key"]["S"])))
      if item:
        hits.append({a: v for a, v in dynamo.to_item(item).items() if wanted is None or a in wanted})
    return {"Responses": {table: hits}, "UnprocessedKeys": {}}


class FakeLastfm:
  """album.getInfo covers: `images` maps album title to URL ("" = none); `fail` raises."""

  def __init__(self, images=None, fail=(), mono=None, cost=0.5):
    self.images, self.fail, self.calls = images or {}, set(fail), []
    self.mono, self.cost = mono, cost

  def album_image(self, artist, album):
    self.calls.append(album)
    if self.mono is not None:
      self.mono.t += self.cost
    if album in self.fail:
      from common import lastfm

      raise lastfm.LastfmError(8, "operation failed")
    return self.images.get(album, "")


class Mono:
  def __init__(self):
    self.t = 0.0

  def __call__(self):
    return self.t


def counts(out):
  """A run's build counts, without its item counters (AOTY-150)."""
  return {k: out[k] for k in ("built", "skipped", "failed", "checked")}


class Deps:
  def __init__(self, s3, ddb, clock=NOW, lastfm_client=None, mono=None):
    self.s3, self.ddb, self.env, self.lastfm = s3, ddb, ENV, lastfm_client
    self.clock, self.mono, self.sleep = (lambda: clock), (mono or (lambda: 0.0)), (lambda s: None)


@pytest.fixture
def world():
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", "Known"): 9, ("B", "Waiting"): 4, ("C", "Old"): 20})
  ddb.add_album("A", "Known")
  ddb.add_album("C", "Old", year=1999)
  ddb.users["alice"] = {"username": "alice", "display_name": "AliCe"}
  return s3, ddb


def test_a_sync_event_writes_the_chart_with_no_cache(h, world):
  s3, ddb = world
  out = h.handler({"username": "Alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  assert out["built"] == 1 and out["failed"] == 0
  chart = s3.json(CHART)
  assert chart["display_name"] == "AliCe" and chart["username"] == "alice"
  assert [chart["albums"][i]["album"] for i, _ in chart["rankings"]["album"]] == ["Known"]
  assert chart["pending"] == 1
  assert s3.meta[CHART] == {"ContentType": "application/json", "CacheControl": "no-cache"}
  assert s3.json(PENDING) == {"keys": [key("B", "Waiting")], "tracks": [], "top": [key("B", "Waiting")]}
  assert ddb.users["alice"]["chart_built_at"] == NOW
  assert ddb.users["alice"]["chart_pending"] == 1


# ---- link previews (AOTY-85) ----------------------------------------------------------------


def test_a_build_writes_the_link_preview_page_beside_the_chart(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  page = s3.objects[OG].decode()
  assert s3.meta[OG] == OG_META
  assert '<meta property="og:title" content="AliCe&#x27;s albums of the year 2026">' in page
  assert '<meta property="og:description" content="#1 so far: Known by A">' in page
  # The per-year page's canonical URL, which a bare user/<name> link's bot now gets too (AOTY-173).
  assert '<meta property="og:url" content="https://kamp.fm/toys/aoty-test/user/AliCe/2026">' in page


def test_an_empty_first_chart_still_gets_a_preview_page(h):
  # Written on every build, so a known user's link never meets a 403.
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("B", "Waiting"): 4})
  ddb.users["alice"] = {"username": "alice"}
  h.handler({"username": "alice", "requested_at": NOW}, None, Deps(s3, ddb))
  assert s3.json(CHART)["rankings"]["album"] == []
  assert "the 2026 albums alice adored" in s3.objects[OG].decode()


def test_a_failed_preview_write_never_fails_the_build(h, world, capsys):
  s3, ddb = world
  put = s3.put_object

  def flaky(Bucket, Key, Body, **kw):
    if Key.endswith("og.html"):
      raise RuntimeError("S3 hiccup")
    put(Bucket, Key, Body, **kw)

  s3.put_object = flaky
  out = h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  assert out["built"] == 1 and out["failed"] == 0 and out["og_failed"] == 1
  assert CHART in s3.objects and OG not in s3.objects
  assert ddb.users["alice"]["chart_built_at"] == NOW
  line = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")][-1]
  assert line["og_failed"] == 1


# ---- preview cards (AOTY-91) ----------------------------------------------------------------

PNG = ("site", "toys/aoty-test/data/users/alice/2026/og.png")


class FakeCardLambda:
  """The card Lambda, answering each synchronous invoke with `answer` (or raising `error`)."""

  def __init__(self, answer=None, error=None, function_error=None):
    self.answer, self.error, self.function_error, self.calls = answer, error, function_error, []

  def invoke(self, FunctionName, InvocationType, Payload):
    self.calls.append({"fn": FunctionName, "type": InvocationType, "payload": json.loads(Payload)})
    if self.error:
      raise self.error
    body = json.dumps(self.answer).encode()
    out = {"Payload": type("Body", (), {"read": lambda self: body})()}
    if self.function_error:
      out["FunctionError"] = self.function_error
    return out


def with_card(deps, card):
  deps.env = {**ENV, "CARD_FUNCTION": "kamp-aoty-test-card"}
  deps.lambda_ = card
  return deps


def drawn(key=PNG[1]):
  return {"ok": True, "key": key, "generated_at": NOW, "cover": True}


def test_a_build_asks_the_card_lambda_and_its_preview_shows_the_card(h, world):
  s3, ddb = world
  card = FakeCardLambda(drawn())
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, with_card(Deps(s3, ddb), card))
  (call,) = card.calls
  assert call["fn"] == "kamp-aoty-test-card" and call["type"] == "RequestResponse"
  assert call["payload"]["key"] == PNG[1] and call["payload"]["chart"] == s3.json(CHART)
  page = s3.objects[OG].decode()
  version = s3.json(CHART)["generated_at"].replace(":", "%3A")  # the build, URL-encoded
  url = f"https://kamp.fm/{PNG[1]}?v={version}"
  assert f'<meta property="og:image" content="{url}">' in page
  assert '<meta name="twitter:card" content="summary_large_image">' in page


@pytest.mark.parametrize("card, failed", [
  (FakeCardLambda({"ok": False, "reason": "glyphs"}), 0),  # by design: no fonts for that text
  (FakeCardLambda({"ok": False, "reason": "empty"}), 0),  # by design: nothing ranks yet
  (FakeCardLambda({"ok": False, "reason": "error"}), 1),
  (FakeCardLambda({"errorMessage": "boom"}, function_error="Unhandled"), 1),  # a crash, or the placeholder
  (FakeCardLambda(error=TimeoutError("read timeout")), 1),
  (FakeCardLambda({"ok": True, "placeholder": "kamp-aoty-test-card"}), 1),  # never deployed: no key
  (FakeCardLambda(drawn(key="toys/aoty-test/data/users/bob/og.png")), 1),  # someone else's card
])  # fmt: skip
def test_without_a_card_the_preview_keeps_the_bare_cover_and_the_build_succeeds(h, world, card, failed):
  s3, ddb = world
  out = h.handler({"username": "alice", "requested_at": NOW - 5}, None, with_card(Deps(s3, ddb), card))
  assert out["built"] == 1 and out["failed"] == 0 and out.get("card_failed", 0) == failed
  page = s3.objects[OG].decode()
  assert "og.png" not in page and '<meta name="twitter:card" content="summary">' in page


def test_no_card_lambda_configured_means_no_call(h, world):
  s3, ddb = world
  deps = Deps(s3, ddb)
  deps.lambda_ = FakeCardLambda(drawn())  # a client, but no CARD_FUNCTION: tests, older envs
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, deps)
  assert deps.lambda_.calls == [] and "og.png" not in s3.objects[OG].decode()


def test_a_chart_too_big_for_the_payload_gets_no_card(h, world, monkeypatch):
  s3, ddb = world
  monkeypatch.setattr(h, "CARD_PAYLOAD_MAX", 10)
  card = FakeCardLambda(drawn())
  out = h.handler({"username": "alice", "requested_at": NOW - 5}, None, with_card(Deps(s3, ddb), card))
  assert card.calls == [] and out["card_failed"] == 1 and out["built"] == 1


def test_a_restyle_redraws_the_card_in_the_new_theme(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  ddb.users["alice"]["theme"] = "beach-house"
  card = FakeCardLambda(drawn())
  h.handler({"username": "alice", "restyle": True}, None, with_card(Deps(s3, ddb), card))
  (call,) = card.calls
  assert call["payload"]["chart"]["theme"] == "beach-house"
  assert "og.png" in s3.objects[OG].decode()
  card.calls.clear()
  h.handler({"username": "alice", "restyle": True}, None, with_card(Deps(s3, ddb), card))  # nothing changed
  assert card.calls == []


# ---- page themes (AOTY-65) ------------------------------------------------------------------


def test_a_build_carries_the_owners_theme(h, world):
  s3, ddb = world
  ddb.users["alice"]["theme"] = "beach-house"
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  assert s3.json(CHART)["theme"] == "beach-house"


def test_restyle_copies_the_rows_theme_into_the_published_chart_without_a_build(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  built = s3.json(CHART)
  assert "theme" not in built
  ddb.users["alice"]["theme"] = "golden-smog"
  # The event's own fields never matter: only the row's theme is copied.
  out = h.handler(
    {"username": "alice", "restyle": True, "theme": "kamp"}, None, Deps(s3, ddb, clock=NOW + 60)
  )
  assert out == {"built": 1, "skipped": 0, "failed": 0, "checked": 0}
  chart = s3.json(CHART)
  assert chart == {**built, "theme": "golden-smog"}  # nothing else changed: no rebuild
  assert s3.meta[CHART]["CacheControl"] == "no-cache"
  assert ddb.users["alice"]["chart_built_at"] == NOW  # not a build


def test_restyle_back_to_the_default_removes_the_theme(h, world):
  s3, ddb = world
  ddb.users["alice"]["theme"] = "kamp"
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  ddb.users["alice"]["theme"] = "poster"
  h.handler({"username": "alice", "restyle": True}, None, Deps(s3, ddb))
  assert "theme" not in s3.json(CHART)


def test_a_repeated_or_late_restyle_changes_nothing(h, world):
  s3, ddb = world
  ddb.users["alice"]["theme"] = "kamp"
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  out = h.handler({"username": "alice", "restyle": True}, None, Deps(s3, ddb))
  assert out["built"] == 0 and out["skipped"] == 1 and out["failed"] == 0


def test_restyle_with_no_chart_yet_is_a_no_op(h, world):
  s3, ddb = world
  ddb.users["alice"]["theme"] = "kamp"  # signed in and picked, but no chart built yet
  out = h.handler({"username": "alice", "restyle": True}, None, Deps(s3, ddb))
  assert out["skipped"] == 1 and out["failed"] == 0 and CHART not in s3.objects


def test_an_unknown_theme_on_the_row_is_never_published(h, world):
  s3, ddb = world
  ddb.users["alice"]["theme"] = "</style><script>"
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  assert "theme" not in s3.json(CHART)


# ---- page backgrounds (AOTY-96) -------------------------------------------------------------


def test_a_build_carries_the_pages_background_and_only_an_engine(h, world):
  s3, ddb = world
  for i, (stored, shown) in enumerate((("borealis", "borealis"), ("none", None), ("gone", None))):
    ddb.users["alice"]["background"] = stored
    h.handler(
      {"username": "alice", "requested_at": NOW + 10 * i}, None, Deps(s3, ddb, clock=NOW + 10 * i + 5)
    )
    assert s3.json(CHART).get("background") == shown, stored


def test_a_background_restyle_copies_it_but_never_redraws_the_card(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  built = s3.json(CHART)
  ddb.users["alice"]["background"] = "borealis"
  card = FakeCardLambda(drawn())
  out = h.handler({"username": "alice", "restyle": True}, None, with_card(Deps(s3, ddb), card))
  assert out["built"] == 1
  assert s3.json(CHART) == {**built, "background": "borealis"}  # nothing rebuilt
  assert card.calls == []  # the card never shows a background
  ddb.users["alice"]["background"] = "none"
  h.handler({"username": "alice", "restyle": True}, None, Deps(s3, ddb))
  assert "background" not in s3.json(CHART)


def test_a_group_restyle_copies_the_metas_background(h):
  s3, ddb = group_world()
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  group_meta(ddb)["background"] = "borealis"
  h.handler({"group": GROUP, "restyle": True}, None, Deps(s3, ddb, clock=NOW + 60))
  assert s3.json(GROUP_CHART)["background"] == "borealis"
  group_meta(ddb)["background"] = "none"
  h.handler({"group": GROUP}, None, Deps(s3, ddb, clock=NOW + 120))
  h.handler({"group": GROUP, "restyle": True}, None, Deps(s3, ddb, clock=NOW + 180))
  assert "background" not in s3.json(GROUP_CHART)


def test_restyle_never_builds_the_users_groups(h):
  s3, ddb = group_world()
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  group_before = s3.objects.get(GROUP_CHART)
  ddb.users["alice"]["theme"] = "kamp"
  h.handler({"username": "alice", "restyle": True}, None, Deps(s3, ddb, clock=NOW + 60))
  assert s3.objects.get(GROUP_CHART) == group_before


def test_a_repeat_sync_event_is_skipped(h, world):
  s3, ddb = world
  ddb.users["alice"]["chart_built_at"] = NOW - 1
  out = h.handler({"username": "alice", "requested_at": NOW - 10}, None, Deps(s3, ddb))
  assert out == {"built": 0, "skipped": 1, "failed": 0, "checked": 0}
  assert CHART not in s3.objects


def test_a_newer_request_rebuilds(h, world):
  s3, ddb = world
  ddb.users["alice"]["chart_built_at"] = NOW - 100
  assert h.handler({"username": "alice", "requested_at": NOW - 10}, None, Deps(s3, ddb))["built"] == 1


def test_no_store_means_no_chart(h):
  s3, ddb = FakeS3(), FakeDDB()
  out = h.handler({"username": "bob", "requested_at": NOW}, None, Deps(s3, ddb))
  assert out["skipped"] == 1 and s3.objects == {}


@pytest.mark.parametrize("name", ["", "../etc", "a b", "-lead", ".lead", None])
def test_invalid_usernames_are_dropped(h, name):
  s3 = FakeS3()
  out = h.handler({"username": name}, None, Deps(s3, FakeDDB()))
  assert out["skipped"] == 1 and s3.objects == {}


def test_a_name_starting_with_an_underscore_gets_a_chart(h, world):
  # AOTY-80: older Last.fm accounts such as "_korps_" start with "_".
  s3, ddb = world
  s3.put_store({("Z", "Zed"): 3}, username="_korps_")
  ddb.users["_korps_"] = {"username": "_korps_"}
  out = h.handler({"username": "_korps_", "requested_at": NOW}, None, Deps(s3, ddb))
  assert out["built"] == 1


def test_builds_fetch_only_the_item_fields_they_read(h, world):
  # A 21-member group build reads ~31k items; the unused attributes were most of its parse time.
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW}, None, Deps(s3, ddb))
  assert ddb.projections and all(p for p in ddb.projections)
  assert set(h.ITEM_FIELDS) == {"artist_key", "title_key", "year", "tracks", "tracks_type", "rg_mbid"}


def test_pending_pass_rebuilds_only_users_with_newly_resolved_albums(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb, clock=NOW - 3))
  s3.put_store({("Z", "Zed"): 3}, username="zoe")
  ddb.users["zoe"] = {"username": "zoe"}
  h.handler({"username": "zoe", "requested_at": NOW - 5}, None, Deps(s3, ddb, clock=NOW - 3))

  # Nothing resolved yet: both are checked, neither rebuilt.
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert counts(out) == {"built": 0, "skipped": 2, "failed": 0, "checked": 2}

  # The mb lane answers alice's pending album: only alice is rebuilt, from the item the check read
  # (whole items since AOTY-150, so the rebuild reuses it).
  ddb.add_album("B", "Waiting", tracks=4)
  ddb.requested.clear()
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert counts(out) == {"built": 1, "skipped": 1, "failed": 0, "checked": 2}
  assert ddb.requested.count(key("B", "Waiting")) == 1 and out["items_reused"] >= 1
  chart = s3.json(CHART)
  assert chart["pending"] == 0 and len(chart["rankings"]["album"]) == 2
  assert ddb.users["alice"]["chart_pending"] == 0

  # Settled: alice drops out of the pending scan.
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert out["checked"] == 1


def test_a_chart_waiting_on_a_track_count_rebuilds_only_once_it_lands(h, world):
  """AOTY-124: a dated album with no count is pending ("still checking"), and the pending pass waits
  for its count, not for an item it already has (that would rebuild on every mb poke)."""
  s3, ddb = world
  ddb.add_album("B", "Waiting")
  del ddb.albums[key("B", "Waiting")]["tracks"]  # dated, never counted
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb, clock=NOW - 3))
  chart = s3.json(CHART)
  assert [chart["albums"][i]["album"] for i, _ in chart["rankings"]["album"]] == ["Known"]
  assert chart["pending"] == 1 and chart["pending_top"] == 1
  assert s3.json(PENDING) == {"keys": [], "tracks": [key("B", "Waiting")], "top": [key("B", "Waiting")]}
  assert ddb.users["alice"]["chart_pending"] == 1

  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert out["built"] == 0 and out["checked"] == 1  # the item is there, but no count yet

  ddb.albums[key("B", "Waiting")]["tracks"] = 4
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert out["built"] == 1
  chart = s3.json(CHART)
  assert len(chart["rankings"]["album"]) == 2 and chart["pending"] == chart["pending_top"] == 0


def test_a_pending_file_from_before_counting_keys_still_reads(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb, clock=NOW - 3))
  s3.objects[PENDING] = json.dumps({"keys": [key("B", "Waiting")]}).encode()
  ddb.add_album("B", "Waiting")
  assert h.handler({"pending": True}, None, Deps(s3, ddb))["built"] == 1


def test_a_failing_user_doesnt_stop_the_pending_pass(h, world):
  s3, ddb = world
  ddb.users["broken"] = {"username": "broken", "chart_pending": 2, "pending_gsi": "1"}
  s3.objects[("store", "users/broken/2026/weeks.json.gz")] = b"not gzip"
  ddb.users["alice"].update(chart_pending=1, pending_gsi="1")  # no chart_pending.json yet: rebuild
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert out["failed"] == 1 and out["built"] == 1


def test_unprocessed_keys_are_retried(h, world):
  s3, _ = world
  ddb = FakeDDB(unprocessed_once=True)
  ddb.add_album("A", "Known")
  out = h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert out["built"] == 1 and ddb.batch_gets == 2
  assert s3.json(CHART)["rankings"]["album"]


def test_batch_gets_are_split_in_hundreds(h):
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", f"Album {i}"): i + 1 for i in range(250)})
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert ddb.batch_gets == 3


def test_one_emf_line_per_run(h, world, capsys):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  (line,) = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
  assert line["Environment"] == "test"
  # One metric, the chart-failures alarm's (AOTY-170); the rest are plain fields under the same names.
  assert {m["Name"] for m in line["_aws"]["CloudWatchMetrics"][0]["Metrics"]} == {"ChartFailures"}
  assert line["ChartsBuilt"] == 1 and line["ChartFailures"] == 0
  assert {"ChartsSkipped", "ChartSeconds", "CoverLookups", "LastfmCalls"} <= set(line)


def test_logs_never_name_the_user(h, world, caplog):
  s3, ddb = world
  with caplog.at_level("INFO"):
    h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert caplog.records and not any("alice" in r.getMessage() for r in caplog.records)


def test_keys_round_trip_through_the_table(h, world):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert all(split_key(k) for k in s3.json(PENDING)["keys"])


# ---- album.getInfo covers ---------------------------------------------------------------

COVERS = ("store", "users/alice/chart_covers.json")  # one cache per user since AOTY-119
LFM = "https://lastfm-img.freetls.fastly.net/i/u/300x300/{}.jpg"


def art_of(s3, album):
  return next(a for a in s3.json(CHART)["albums"] if a["album"] == album)


def test_shown_albums_without_a_scrobble_cover_get_album_getinfos(h, world):
  s3, ddb = world
  ddb.add_album("B", "Waiting")
  fm = FakeLastfm({"Known": LFM.format("k")})
  out = h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert sorted(fm.calls) == ["Known", "Waiting"]  # both shown, neither had a scrobble image
  assert out["covers"] == 2
  known = art_of(s3, "Known")
  assert known["art"] == "https://lastfm.freetls.fastly.net/i/u/300x300/k.jpg"  # CSP-allowed host
  assert known["fallbacks"][-1].startswith("https://coverartarchive.org/")  # CAA stays last
  assert art_of(s3, "Waiting")["art"].startswith("https://coverartarchive.org/")  # no Last.fm cover
  cache = s3.json(COVERS)["covers"]
  assert {c["url"] for c in cache.values()} == {LFM.format("k"), ""}


def test_cached_answers_arent_looked_up_again(h, world):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=FakeLastfm({"Known": LFM.format("k")})))
  fm = FakeLastfm()
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert fm.calls == []
  assert art_of(s3, "Known")["art"].endswith("/k.jpg")


def test_no_cover_is_retried_after_a_month(h, world):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=FakeLastfm()))
  fm = FakeLastfm({"Known": LFM.format("later")})
  h.handler({"username": "alice"}, None, Deps(s3, ddb, clock=NOW + 86400, lastfm_client=fm))
  assert fm.calls == []
  h.handler({"username": "alice"}, None, Deps(s3, ddb, clock=NOW + 31 * 86400, lastfm_client=fm))
  assert fm.calls == ["Known"] and art_of(s3, "Known")["art"].endswith("/later.jpg")


def test_a_failed_lookup_isnt_cached_and_doesnt_fail_the_build(h, world):
  s3, ddb = world
  out = h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=FakeLastfm(fail={"Known"})))
  assert out["built"] == 1 and out["failed"] == 0
  assert COVERS not in s3.objects
  fm = FakeLastfm({"Known": LFM.format("k")})
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert fm.calls == ["Known"]


def test_scrobble_covers_need_no_lookup(h, world):
  s3, ddb = world
  store = json.loads(gzip.decompress(s3.objects[("store", "users/alice/2026/weeks.json.gz")]))
  store["albums"][key("A", "Known")]["image"] = LFM.format("scrobbled")
  s3.objects[("store", "users/alice/2026/weeks.json.gz")] = gzip.compress(json.dumps(store).encode())
  fm = FakeLastfm()
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert fm.calls == []


class SlowLastfm:
  """Thread-safe album_image that blocks until `gate` callers are in flight (or a timeout), and
  records the peak overlap and the order lookups started in."""

  def __init__(self, gate, fail=()):
    self.lock, self.fail = threading.Lock(), set(fail)
    self.active = self.peak = 0
    self.started = []
    self.barrier = threading.Barrier(gate) if gate > 1 else None

  def album_image(self, artist, album):
    with self.lock:
      self.active += 1
      self.peak = max(self.peak, self.active)
      self.started.append(album)
    try:
      if self.barrier is not None:
        try:
          self.barrier.wait(timeout=2)
        except threading.BrokenBarrierError:
          pass  # a partial final group
      if album in self.fail:
        raise RuntimeError("boom")
      return LFM.format(album.replace(" ", "_"))
    finally:
      with self.lock:
        self.active -= 1


def _many(n=9):
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", f"Album {i:03d}"): 300 - i for i in range(n)})
  for i in range(n):
    ddb.add_album("A", f"Album {i:03d}")
  return s3, ddb


def test_cover_lookups_overlap_up_to_the_pool_size_and_keep_chart_order(h):
  s3, ddb = _many(9)
  fm = SlowLastfm(gate=3)
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert fm.peak == h.COVER_WORKERS == 3  # the barrier holds each lookup until 3 are in flight
  assert sorted(fm.started) == [f"Album {i:03d}" for i in range(9)]
  assert fm.started[:3] == sorted(fm.started[:3]) == [f"Album {i:03d}" for i in range(3)]  # top first
  covers = json.loads(s3.objects[COVERS])["covers"]
  assert len(covers) == 9 and all(v["url"] for v in covers.values())


def test_one_worker_never_overlaps_the_positive_control(h, monkeypatch):
  monkeypatch.setattr(h, "COVER_WORKERS", 1)
  s3, ddb = _many(9)
  fm = SlowLastfm(gate=1)
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert fm.peak == 1
  assert fm.started == [f"Album {i:03d}" for i in range(9)]  # strict chart order


def test_a_raising_lookup_in_the_pool_isnt_cached_and_the_rest_are(h):
  s3, ddb = _many(6)
  fm = SlowLastfm(gate=1, fail=["Album 001"])
  out = h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert out["built"] == 1 and out["failed"] == 0
  covers = json.loads(s3.objects[COVERS])["covers"]
  assert len(covers) == 5 and key("A", "Album 001") not in covers


class LockedMono:
  """A monotonic clock that only the test advances, safe to read from threads."""

  def __init__(self):
    self.lock, self.t = threading.Lock(), 0.0

  def __call__(self):
    with self.lock:
      return self.t


def test_threaded_budget_blocks_submits_past_stop_at(h):
  s3, ddb = _many(40)
  mono = LockedMono()
  mono_calls = []

  class Fm:
    def album_image(self, artist, album):
      with mono.lock:
        mono.t += 40.0  # the first lookups burn the 90 s budget at once
        mono_calls.append(album)
      return ""

  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=Fm(), mono=mono))
  # 3 submitted at t=0; once any finishes the clock is 40+, and a third finish passes 90: nothing
  # new is submitted at or past stop_at, so far fewer than 40 ran.
  assert 3 <= len(mono_calls) <= 3 + 3 and len(mono_calls) < 40


def test_lookups_stop_at_the_time_budget_and_continue_next_build(h, monkeypatch):
  monkeypatch.setattr(h, "COVER_WORKERS", 1)  # exact accounting needs one lookup at a time
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", f"Album {i:03d}"): 300 - i for i in range(200)})
  for i in range(200):
    ddb.add_album("A", f"Album {i:03d}")
  mono = Mono()
  fm = FakeLastfm(mono=mono, cost=1.0)
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm, mono=mono))
  first = len(fm.calls)
  assert first == h.COVER_BUDGET_S  # one lookup per second of budget
  assert fm.calls[0] == "Album 000"  # chart order: the top first
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm, mono=mono))
  assert len(fm.calls) > first and fm.calls[first] == f"Album {first:03d}"


# ---- status fields (AOTY-22) ------------------------------------------------------------


def test_the_users_row_gets_the_status_fields(h, world):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  row = ddb.users["alice"]
  # The store has Known (9, 2026), Waiting (4, no item yet) and Old (20, 1999).
  assert (row["chart_plays"], row["chart_albums"], row["chart_hits"], row["chart_pending"]) == (33, 3, 1, 1)


def test_the_first_visit_wall_is_removed_once_the_chart_ranks_albums(h, world):
  s3, ddb = world
  ddb.users["alice"]["preview"] = '{"wall":[]}'
  ddb.albums.pop(key("A", "Known"))  # nothing from 2026 known yet: the chart ranks nothing
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert ddb.users["alice"]["preview"] == '{"wall":[]}'
  ddb.add_album("A", "Known")
  h.handler({"username": "alice", "requested_at": NOW + 1}, None, Deps(s3, ddb, clock=NOW + 2))
  assert "preview" not in ddb.users["alice"]


def test_chart_plays_is_the_same_sum_sync_reports(h, world):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  store = json.loads(gzip.decompress(s3.objects[("store", "users/alice/2026/weeks.json.gz")]))
  assert ddb.users["alice"]["chart_plays"] == sum(sync_core.year_plays(store).values())


# ---- groups (AOTY-50; in the groups table since AOTY-48) ---------------------------------

GROUP = "the-server"  # a slug, as common/groups.py makes
GROUP_CHART = ("site", f"toys/aoty-test/data/groups/{GROUP}/2026/chart.json")  # no yearless one (AOTY-126)
GROUP_OG = ("site", f"toys/aoty-test/data/groups/{GROUP}/2026/og.html")  # nor a yearless one (AOTY-173)


def group_world(**meta):
  s3, ddb = FakeS3(), FakeDDB()
  ddb.add_group(GROUP, ["alice", "bob", "carol", "dave", "eve"], name="the server", **meta)
  s3.put_store({("A", "Shared"): 5, ("B", "Mine"): 50}, username="alice")
  s3.put_store({("A", "Shared"): 1}, username="bob")
  s3.put_store({("A", "Shared"): 2}, username="carol")
  ddb.add_album("A", "Shared")
  ddb.add_album("B", "Mine")
  for u in ("alice", "bob", "carol"):
    ddb.users[u] = {"username": u, "state": "done", "sync_finished_at": NOW - 60, "chart_built_at": NOW - 30}
  ddb.users["dave"] = {"username": "dave", "state": "syncing"}  # a first sync: waiting
  ddb.users["eve"] = {"username": "eve", "state": "private"}
  return s3, ddb


def test_a_group_event_writes_the_group_chart_with_m0s_rules(h):
  s3, ddb = group_world()
  out = h.handler({"group": GROUP}, None, Deps(s3, ddb))
  assert out["built"] == 1 and out["failed"] == 0
  chart = s3.json(GROUP_CHART)
  assert s3.meta[GROUP_CHART]["CacheControl"] == "no-cache"
  assert chart["kind"] == "group" and chart["name"] == "the server"
  assert chart["members"] == ["alice", "bob", "carol"]
  assert (chart["waiting"], chart["unavailable"]) == (1, 1)
  names = [chart["albums"][i]["album"] for i, _ in chart["rankings"]["listener"]]
  assert names == ["Shared", "Mine"]  # 3 listeners beat 50 plays from one
  shared = chart["albums"][chart["rankings"]["listener"][0][0]]
  assert shared["listeners"] == 3 and shared["by"] == {"0": 5, "1": 1, "2": 2}
  assert [chart["albums"][i]["album"] for i, _ in chart["rankings"]["weighted"]] == ["Shared"]  # 3+ only
  # By Play: album plays first, so Mine's 50 plays from one listener lead (AOTY-63).
  assert [chart["albums"][i]["album"] for i, _ in chart["rankings"]["album"]] == ["Mine", "Shared"]
  assert set(chart["rankings"]) == {"listener", "album", "weighted"}
  # Its link preview page (AOTY-85) names the group and its By Listener #1.
  page = s3.objects[GROUP_OG].decode()
  assert s3.meta[GROUP_OG] == OG_META
  assert '<meta property="og:title" content="the server · albums of the year 2026">' in page
  assert '<meta property="og:description" content="#1 so far: Shared by A">' in page
  assert f'<meta property="og:url" content="https://kamp.fm/toys/aoty-test/group/{GROUP}/2026">' in page


def test_a_members_sync_rebuilds_their_groups(h):
  s3, ddb = group_world()
  h.handler({"username": "bob", "requested_at": NOW}, None, Deps(s3, ddb))
  assert GROUP_CHART in s3.objects


def test_a_renames_leftover_member_items_build_nothing(h):
  """AOTY-161: a rename whose clean-up failed leaves member items at the old slug with no meta. by_member
  still lists the old slug for a member's sync (_member_groups), and _group_charts finds no meta and
  stops: no chart, no meta recreated, nothing failed. Control: the same sync with the meta in place
  writes the chart (test_a_members_sync_rebuilds_their_groups)."""
  s3, ddb = group_world()
  del ddb.groups[(f"group#{GROUP}", "meta")]
  assert h._member_groups(Deps(s3, ddb), "bob") == [GROUP]  # the leftover is still indexed
  out = h.handler({"username": "bob", "requested_at": NOW}, None, Deps(s3, ddb))
  assert out["failed"] == 0
  assert not [k for k in s3.objects if "/groups/" in k[1]]
  assert (f"group#{GROUP}", "meta") not in ddb.groups


def test_an_unknown_or_malformed_group_is_skipped(h):
  s3, ddb = group_world()
  assert h.handler({"group": "zzzzzzzzzzzzzzzzzzzzzzzzzz"}, None, Deps(s3, ddb))["skipped"] == 1
  assert h.handler({"group": "../users"}, None, Deps(s3, ddb))["skipped"] == 1
  assert GROUP_CHART not in s3.objects


def test_the_pending_pass_rebuilds_each_group_of_a_rebuilt_member_once(h):
  s3, ddb = group_world()
  s3.put_store({("A", "Shared"): 5, ("C", "Later"): 9}, username="alice")
  s3.put_store({("A", "Shared"): 1, ("C", "Later"): 2}, username="bob")
  for u in ("alice", "bob"):
    h.handler({"username": u}, None, Deps(s3, ddb))  # pending: "Later" isn't dated yet
  del s3.objects[GROUP_CHART]
  puts = []
  real_put = s3.put_object
  s3.put_object = lambda **kw: (puts.append(kw["Key"]), real_put(**kw))[1]

  ddb.add_album("C", "Later")  # the mb lane dates it
  h.handler({"pending": True}, None, Deps(s3, ddb))
  assert puts.count(GROUP_CHART[1]) == 1  # both members rebuilt, the group once
  chart = s3.json(GROUP_CHART)
  assert "Later" in [chart["albums"][i]["album"] for i, _ in chart["rankings"]["listener"]]


def test_a_group_build_is_skipped_once_its_chart_covers_the_request(h):
  s3, ddb = group_world(chart_requested_at=NOW - 10, chart_built_at=NOW - 10)
  out = h.handler({"group": GROUP, "requested_at": NOW - 10}, None, Deps(s3, ddb))
  assert out["skipped"] == 1 and GROUP_CHART not in s3.objects
  out = h.handler({"group": GROUP, "requested_at": NOW}, None, Deps(s3, ddb))
  assert out["built"] == 1 and GROUP_CHART in s3.objects


def test_a_group_build_stamps_the_request_it_read_not_its_end(h):
  s3, ddb = group_world(chart_requested_at=NOW - 30)
  meta = ddb.groups[(f"group#{GROUP}", "meta")]
  real_put = s3.put_object

  def change_mid_build(**kw):  # a member change lands while the build runs
    meta["chart_requested_at"] = NOW - 5
    return real_put(**kw)

  s3.put_object = change_mid_build
  h.handler({"group": GROUP, "requested_at": NOW - 30}, None, Deps(s3, ddb))
  assert meta["chart_built_at"] == NOW - 30
  s3.put_object = real_put
  assert h.handler({"group": GROUP, "requested_at": NOW - 5}, None, Deps(s3, ddb))["built"] == 1


def group_puts(s3, ddb):
  """Record put keys; and make every member's chart older than their sync, so it builds."""
  for row in ddb.users.values():
    row["chart_built_at"] = NOW - 120
  puts, real_put = [], s3.put_object
  s3.put_object = lambda **kw: (puts.append(kw["Key"]), real_put(**kw))[1]
  return puts


def test_a_burst_of_member_syncs_builds_the_group_once_it_has_read_them(h):
  """AOTY-55: a visit syncs every member; once a group build read their finished syncs, each
  member's own build after it doesn't rebuild the group again."""
  s3, ddb = group_world()
  puts = group_puts(s3, ddb)
  for u in ("alice", "bob", "carol"):  # every sync finished at NOW - 60; builds run at NOW
    h.handler({"username": u, "requested_at": NOW - 60}, None, Deps(s3, ddb))
  assert puts.count(GROUP_CHART[1]) == 1
  assert ddb.groups[(f"group#{GROUP}", "meta")]["chart_read_at"] == NOW * 1000


def test_the_metric_line_counts_group_builds_and_coalesced_ones(h, capsys):
  """AOTY-53: plain fields, not metric names, so the load test and the dashboard can see coalescing."""
  s3, ddb = group_world()
  group_puts(s3, ddb)
  for u in ("alice", "bob", "carol"):
    h.handler({"username": u, "requested_at": NOW - 60}, None, Deps(s3, ddb))
  lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
  assert [(x["groups_built"], x["groups_coalesced"]) for x in lines] == [(1, 0), (0, 1), (0, 1)]
  assert lines[0]["group_members_max"] == 5 and lines[0]["group_seconds_max"] >= 0
  assert lines[1]["group_members_max"] == 0
  names = {m["Name"] for m in lines[0]["_aws"]["CloudWatchMetrics"][0]["Metrics"]}
  assert not any(n.startswith("Group") for n in names)
  # An api request its chart already covers is coalesced too.
  meta = ddb.groups[(f"group#{GROUP}", "meta")]
  meta["chart_requested_at"] = meta["chart_built_at"] = NOW
  h.handler({"group": GROUP, "requested_at": NOW}, None, Deps(s3, ddb))
  (line,) = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
  assert (line["groups_built"], line["groups_coalesced"]) == (0, 1)


def test_a_group_read_in_the_same_second_as_a_sync_finished_rebuilds(h):
  s3, ddb = group_world(chart_read_at=(NOW - 60) * 1000 + 999)  # read in bob's finishing second
  puts = group_puts(s3, ddb)
  h.handler({"username": "bob", "requested_at": NOW - 60}, None, Deps(s3, ddb))
  assert puts.count(GROUP_CHART[1]) == 1
  s3, ddb = group_world(chart_read_at=(NOW - 59) * 1000)  # the next second: already has it
  puts = group_puts(s3, ddb)
  h.handler({"username": "bob", "requested_at": NOW - 60}, None, Deps(s3, ddb))
  assert GROUP_CHART[1] not in puts


def test_api_and_pending_group_builds_ignore_the_read_stamp(h):
  s3, ddb = group_world(chart_read_at=NOW * 1000, chart_requested_at=NOW, chart_built_at=NOW - 10)
  assert h.handler({"group": GROUP, "requested_at": NOW}, None, Deps(s3, ddb))["built"] == 1
  assert h.handler({"group": GROUP}, None, Deps(s3, ddb))["built"] == 1


def test_a_removed_member_drops_out_of_the_group_chart(h):
  s3, ddb = group_world()
  del ddb.groups[(f"group#{GROUP}", "member#alice")]
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  chart = s3.json(GROUP_CHART)
  assert chart["members"] == ["bob", "carol"]
  assert [chart["albums"][i]["album"] for i, _ in chart["rankings"]["listener"]] == ["Shared"]


def test_a_deleted_groups_chart_is_removed_unless_the_slug_is_back(h):
  s3, ddb = group_world()
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  ddb.groups.clear()
  assert GROUP_OG in s3.objects
  group_png = ("site", GROUP_OG[1].replace("og.html", "og.png"))
  s3.objects[group_png] = b"png"  # its card (AOTY-91)
  assert h.handler({"group": GROUP, "deleted": True}, None, Deps(s3, ddb))["built"] == 1
  assert GROUP_CHART not in s3.objects and GROUP_OG not in s3.objects  # the preview goes too (AOTY-85)
  assert group_png not in s3.objects  # and its card
  ddb.add_group(GROUP, ["bob"], name="again")  # re-created before the delete event ran
  h.handler({"group": GROUP, "deleted": True}, None, Deps(s3, ddb))
  assert s3.json(GROUP_CHART)["name"] == "again"
  assert "again · albums of the year 2026" in s3.objects[GROUP_OG].decode()


def test_a_build_for_a_group_deleted_mid_build_doesnt_recreate_its_meta(h):
  s3, ddb = group_world(chart_requested_at=NOW)
  real_put = s3.put_object

  def delete_mid_build(**kw):
    ddb.groups.clear()
    return real_put(**kw)

  s3.put_object = delete_mid_build
  assert h.handler({"group": GROUP}, None, Deps(s3, ddb))["failed"] == 0
  assert ddb.groups == {}


# ---- group themes (AOTY-76) -----------------------------------------------------------------


def group_meta(ddb):
  return ddb.groups[(f"group#{GROUP}", "meta")]


def test_a_group_build_carries_the_owners_theme(h):
  s3, ddb = group_world(theme="lavender-diamond")
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  assert s3.json(GROUP_CHART)["theme"] == "lavender-diamond"


def test_a_group_restyle_copies_the_metas_theme_without_a_build(h):
  s3, ddb = group_world()
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  built = s3.json(GROUP_CHART)
  read_at = group_meta(ddb).get("chart_read_at")
  group_meta(ddb)["theme"] = "gabbie"
  out = h.handler({"group": GROUP, "restyle": True, "theme": "kamp"}, None, Deps(s3, ddb, clock=NOW + 60))
  assert out == {"built": 1, "skipped": 0, "failed": 0, "checked": 0}
  assert s3.json(GROUP_CHART) == {
    **built,
    "theme": "gabbie",
  }  # the meta's, never the event's; nothing rebuilt
  assert group_meta(ddb).get("chart_read_at") == read_at  # no build read the stores
  group_meta(ddb)["theme"] = "poster"
  h.handler({"group": GROUP, "restyle": True}, None, Deps(s3, ddb))
  assert "theme" not in s3.json(GROUP_CHART)


def test_a_group_restyle_with_nothing_to_restyle_is_a_no_op(h):
  s3, ddb = group_world(theme="kamp")  # never built: no chart_built_at
  out = h.handler({"group": GROUP, "restyle": True}, None, Deps(s3, ddb))
  assert out["skipped"] == 1 and out["failed"] == 0 and GROUP_CHART not in s3.objects
  out = h.handler({"group": "gone", "restyle": True}, None, Deps(s3, ddb))  # deleted, or moved by a rename
  assert out["skipped"] == 1 and out["failed"] == 0


def test_a_group_restyle_reads_access_denied_as_no_chart(h):
  # The chart role has no s3:ListBucket on the site bucket, so a missing chart answers 403.
  s3, ddb = group_world(theme="kamp", chart_built_at=NOW - 60)

  class Denied(Exception):
    response = {"Error": {"Code": "AccessDenied"}}

  real = s3.get_object

  def get_object(Bucket, Key):
    if (Bucket, Key) == GROUP_CHART:
      raise Denied()
    return real(Bucket=Bucket, Key=Key)

  s3.get_object = get_object
  out = h.handler({"group": GROUP, "restyle": True}, None, Deps(s3, ddb))
  assert out["skipped"] == 1 and out["failed"] == 0


# ---- the year from the clock and earliest_year (AOTY-116) ----------------------------------

JAN_2027 = calendar.timegm((2027, 1, 15, 12, 0, 0))
FEB_2027 = calendar.timegm((2027, 2, 2, 12, 0, 0))


@pytest.mark.parametrize("clock, year", [(JAN_2027, 2026), (FEB_2027, 2027)])
def test_an_event_with_no_year_builds_the_default_years_chart(h, clock, year):
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", "Known"): 9}, year=year)
  ddb.add_album("A", "Known", year=year)
  ddb.users["alice"] = {"username": "alice"}
  assert h.handler({"username": "alice"}, None, Deps(s3, ddb, clock=clock))["built"] == 1
  assert s3.json(path(year))["year"] == year
  # An event's own year wins over the default, at its own path (AOTY-119); the default year's og.html
  # (what kamp-site's bare-path bots read, AOTY-173) stays the default year's.
  s3.put_store({("A", "Known"): 9}, year=2020)
  ddb.add_album("A", "Known", year=2020)
  h.handler({"username": "alice", "year": 2020}, None, Deps(s3, ddb, clock=clock))
  assert s3.json(path(2020))["year"] == 2020
  assert f"albums of the year {year}" in s3.objects[path(year, name="og.html")].decode()
  assert "albums of the year 2020" in s3.objects[path(2020, name="og.html")].decode()


def test_a_build_keeps_the_earliest_dated_year_on_the_row_and_in_the_chart(h, world):
  s3, ddb = world  # Known is 2026, Old is 1999, Waiting has no item
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert ddb.users["alice"]["earliest_year"] == 1999
  assert s3.json(CHART)["earliest_year"] == 1999


def test_earliest_year_is_only_ever_lowered_and_the_chart_publishes_the_lower(h, world):
  s3, ddb = world
  ddb.users["alice"]["earliest_year"] = 1967  # found by an earlier build
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert ddb.users["alice"]["earliest_year"] == 1967  # 1999 never raises it
  assert s3.json(CHART)["earliest_year"] == 1967


def test_out_of_range_years_never_move_the_floor(h, world):
  s3, ddb = world
  ddb.add_album("B", "Waiting", year=1066)  # a bad match
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert ddb.users["alice"]["earliest_year"] == 1999


def test_nothing_dated_means_no_floor(h):
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("B", "Waiting"): 4})
  ddb.users["alice"] = {"username": "alice"}
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert "earliest_year" not in ddb.users["alice"]
  assert "earliest_year" not in s3.json(CHART)


def test_a_group_chart_carries_its_members_earliest_year(h):
  s3, ddb = group_world()
  ddb.users["carol"]["earliest_year"] = 1958  # from carol's own builds
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  assert s3.json(GROUP_CHART)["earliest_year"] == 1958


def test_a_members_past_year_build_leaves_their_groups_alone(h):
  # AOTY-119: a group has one chart, the default year's, until AOTY-122; a 2020 build must not
  # overwrite it.
  s3, ddb = group_world()
  s3.put_store({("A", "Shared"): 3}, username="bob", year=2020)
  h.handler({"username": "bob", "year": 2020, "requested_at": NOW}, None, Deps(s3, ddb))
  assert GROUP_CHART not in s3.objects
  h.handler({"username": "bob", "requested_at": NOW + 1}, None, Deps(s3, ddb))
  assert s3.json(GROUP_CHART)["year"] == 2026


def test_a_years_chart_fields_are_its_own_and_its_pending_pass_finds_them(h):
  # AOTY-117: per-year row fields. After Feb 1 2027 the default year's are suffixed _2027.
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", "Known"): 9, ("B", "Waiting"): 4}, year=2027)
  ddb.add_album("A", "Known", year=2027)
  ddb.users["alice"] = {"username": "alice", "chart_built_at": 1, "chart_pending": 0}  # 2026's
  h.handler({"username": "alice"}, None, Deps(s3, ddb, clock=FEB_2027))
  row = ddb.users["alice"]
  assert row["chart_built_at_2027"] == FEB_2027 and row["chart_pending_2027"] == 1
  assert (row["chart_built_at"], row["chart_pending"]) == (1, 0)  # 2026's untouched
  ddb.add_album("B", "Waiting", year=2027)
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=FEB_2027 + 60))
  assert out["built"] == 1 and ddb.users["alice"]["chart_pending_2027"] == 0


# ---- any release year, either window (AOTY-119) ------------------------------------------------


def path(year, all_=False, name="chart.json"):
  return ("site", f"toys/aoty-test/data/users/alice/{year}/{'all/' if all_ else ''}{name}")


def history_world():
  """A 2020 album played in 2019 (before release), 2020 and 2026; the row has synced all three."""
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", "X"): 50}, year=2019)
  s3.put_store({("A", "X"): 4}, year=2020)
  s3.put_store({("A", "X"): 6, ("B", "Now"): 9})
  ddb.add_album("A", "X", year=2020)
  ddb.add_album("B", "Now")
  ddb.users["alice"] = {"username": "alice", "registered_year": 2019, "last_synced_at": NOW - 99,
                        "last_synced_at_2019": NOW - 99, "last_synced_at_2020": NOW - 99}  # fmt: skip
  return s3, ddb


def test_listened_and_since_release_charts_count_the_right_years(h):
  s3, ddb = history_world()
  h.handler({"username": "alice", "year": 2020}, None, Deps(s3, ddb))
  h.handler({"username": "alice", "year": 2020, "chart": {"year": 2020, "all": True}}, None, Deps(s3, ddb))
  listened, since = s3.json(path(2020)), s3.json(path(2020, True))
  # The positive control: 2019's 50 plays (before release) count in neither; 2026's 6 only since release.
  assert (listened["all"], listened["albums"][0]["plays"]) == (False, 4)
  assert (since["all"], since["albums"][0]["plays"], since["years"]) == (
    True,
    10,
    [2020, 2021, 2022, 2023, 2024, 2025, 2026],
  )
  assert since["waiting_years"] == [2021, 2022, 2023, 2024, 2025]  # never synced: the page waits on them
  assert (
    path(2020, True, "og.html") in s3.objects
    and "/user/alice/2020/all" in s3.objects[path(2020, True, "og.html")].decode()
  )
  index = json.loads(s3.objects[("store", "users/alice/charts.json")])
  assert {(c["year"], c["all"]) for c in index["charts"]} == {(2020, False), (2020, True)}
  assert ddb.users["alice"]["pending_charts"] == 0 and ddb.users["alice"]["all_built_at_2020"] == NOW


def test_a_since_release_chart_writes_the_windows_own_album_totals(h):
  # AOTY-146: the window status reads the window chart's totals, never a listened year's. Merged 2020..2026
  # stores: three albums, one dated 2020 (B "Now" is 2026's), C undated (pending).
  s3, ddb = history_world()
  s3.put_store({("A", "X"): 4, ("C", "Unknown"): 3}, year=2020)
  h.handler({"username": "alice", "year": 2020, "chart": {"year": 2020, "all": True}}, None, Deps(s3, ddb))
  row = ddb.users["alice"]
  assert (row["all_albums_2020"], row["all_hits_2020"]) == (3, 1)
  index = json.loads(s3.objects[("store", "users/alice/charts.json")])
  entry = next(c for c in index["charts"] if (c["year"], c["all"]) == (2020, True))
  assert row["all_pending_2020"] == entry["pending"] >= 1
  assert "chart_albums_2020" not in row and "chart_albums" not in row  # no listened field touched


def test_a_since_release_chart_doesnt_wait_on_the_in_between_years_tops(h):
  """AOTY-163: sync sends an in-between year's top (here 2022's, for a 2020/all chart) to mb-cold, so
  pending_top mustn't wait on it, or the page says "still checking" for hours. The chart's own year's
  top still counts."""
  s3, ddb = history_world()
  s3.put_store({("A", "X"): 4, ("C", "Undated2020"): 3}, year=2020)
  s3.put_store({("D", "Undated2022"): 40}, year=2022)
  ddb.users["alice"]["last_synced_at_2022"] = NOW - 99
  h.handler({"username": "alice", "year": 2020, "chart": {"year": 2020, "all": True}}, None, Deps(s3, ddb))
  since = s3.json(path(2020, True))
  assert since["pending"] == 2 and since["pending_top"] == 1  # 2020's undated album only


def test_a_since_release_group_chart_doesnt_wait_on_the_in_between_years_tops(h):
  s3, ddb = group_history_world()
  s3.put_store({("E", "Undated2022"): 40}, username="alice", year=2022)
  s3.put_store({("F", "Undated2020"): 2}, username="bob", year=2020)
  h.handler({"group": GROUP, "chart": {"year": 2020, "all": True}}, None, Deps(s3, ddb))
  since = s3.json(gpath(2020, True))
  assert since["pending_top"] == 1  # bob's 2020 top, not alice's 2022 one


def test_a_sync_of_a_year_rebuilds_the_charts_that_read_it_and_never_creates_others(h):
  s3, ddb = history_world()
  for chart in ({"year": 2020}, {"year": 2020, "all": True}):
    h.handler({"username": "alice", "year": 2020, "chart": chart}, None, Deps(s3, ddb))
  before = {k: v for k, v in s3.objects.items() if k[0] == "site"}
  ddb.users["alice"]["sync_finished_at"] = NOW + 10  # 2026 just synced
  h.handler({"username": "alice", "year": 2026, "requested_at": NOW + 5}, None, Deps(s3, ddb, clock=NOW + 20))
  assert s3.objects[path(2020, True)] != before[path(2020, True)]  # reads 2026: rebuilt
  assert s3.objects[path(2020)] == before[path(2020)]  # doesn't: untouched
  assert path(2026) in s3.objects and LEGACY_CHART not in s3.objects  # the requested default chart alone
  assert path(2019) not in s3.objects  # nobody asked for 2019


def test_a_chart_that_already_read_the_finished_sync_is_skipped(h):
  s3, ddb = history_world()
  ddb.users["alice"]["sync_finished_at_2020"] = NOW - 50
  ev = {"username": "alice", "year": 2020, "chart": {"year": 2020}}
  assert h.handler(ev, None, Deps(s3, ddb))["built"] == 1
  assert h.handler(ev, None, Deps(s3, ddb, clock=NOW + 30))["skipped"] == 1  # read after the finish


def test_the_apis_create_makes_a_chart_only_once(h):
  s3, ddb = history_world()
  ev = {"username": "alice", "chart": {"year": 2020, "all": True}, "create": True}
  assert h.handler(ev, None, Deps(s3, ddb))["built"] == 1
  assert h.handler(ev, None, Deps(s3, ddb, clock=NOW + 60))["skipped"] == 1


def test_out_of_time_dependents_are_marked_stale_and_the_pending_pass_builds_them(h):
  s3, ddb = history_world()
  for chart in ({"year": 2020, "all": True}, {"year": 2026}):
    h.handler({"username": "alice", "year": 2026, "chart": chart}, None, Deps(s3, ddb))

  class Short:
    def get_remaining_time_in_millis(self):
      return 1_000

  ddb.users["alice"]["sync_finished_at"] = NOW + 10
  h.handler({"username": "alice", "year": 2026}, Short(), Deps(s3, ddb, clock=NOW + 20))
  index = {
    (c["year"], c["all"]): c for c in json.loads(s3.objects[("store", "users/alice/charts.json")])["charts"]
  }
  assert index[(2020, True)].get("stale") is True and ddb.users["alice"]["pending_charts"] == 1
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 40))
  index = {
    (c["year"], c["all"]): c for c in json.loads(s3.objects[("store", "users/alice/charts.json")])["charts"]
  }
  assert (
    out["built"] >= 1 and not index[(2020, True)].get("stale") and ddb.users["alice"]["pending_charts"] == 0
  )


def test_a_restyle_reaches_every_chart(h):
  s3, ddb = history_world()
  for chart in ({"year": 2020}, {"year": 2020, "all": True}, {"year": 2026}):
    h.handler({"username": "alice", "year": 2020, "chart": chart}, None, Deps(s3, ddb))
  ddb.users["alice"]["theme"] = "beach-house"
  h.handler({"username": "alice", "restyle": True}, None, Deps(s3, ddb))
  for key in (path(2020), path(2020, True), path(2026)):
    assert s3.json(key)["theme"] == "beach-house", key
  assert LEGACY_CHART not in s3.objects  # AOTY-126: no legacy chart.json to restyle or recreate


def test_only_the_default_listened_chart_removes_the_first_visit_wall(h):
  s3, ddb = history_world()
  ddb.users["alice"]["preview"] = '{"wall":[]}'
  h.handler({"username": "alice", "year": 2020}, None, Deps(s3, ddb))
  assert "preview" in ddb.users["alice"]
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert "preview" not in ddb.users["alice"]


# ---- group charts for any year and window (AOTY-122) -------------------------------------------

FIXTURE = Path(__file__).resolve().parent.parent / "web/test/fixtures/group_since_release.json"


def gpath(year=None, all_=False, name="chart.json"):
  window = f"{year}/{'all/' if all_ else ''}" if year else ""
  return ("site", f"toys/aoty-test/data/groups/{GROUP}/{window}{name}")


def group_history_world():
  """alice (registered 2019) and bob (2020) in one group; 2020 albums played 2019, 2020 and 2026."""
  s3, ddb = FakeS3(), FakeDDB()
  ddb.add_group(GROUP, ["alice", "bob"], name="the server")
  s3.put_store({("A", "X"): 50}, username="alice", year=2019)
  s3.put_store({("A", "X"): 4, ("B", "Y"): 3, ("C", "Z"): 1}, username="alice", year=2020)
  s3.put_store({("A", "X"): 6, ("B", "Y"): 30, ("D", "Now"): 9}, username="alice")
  s3.put_store({("A", "X"): 1, ("C", "Z"): 7}, username="bob", year=2020)
  s3.put_store({("B", "Y"): 2}, username="bob")
  ddb.add_album("A", "X", year=2020, tracks=10)
  ddb.add_album("B", "Y", year=2020, tracks=12)
  ddb.add_album("C", "Z", year=2020, tracks=4)
  ddb.add_album("D", "Now")
  for u, reg in (("alice", 2019), ("bob", 2020)):
    row = {"username": u, "registered_year": reg, "state": "done", "last_synced_at": NOW - 99,
           "sync_finished_at": NOW - 90}  # fmt: skip
    for y in range(reg, 2026):
      row |= {f"state_{y}": "done", f"last_synced_at_{y}": NOW - 99, f"sync_finished_at_{y}": NOW - 90}
    ddb.users[u] = row
  return s3, ddb


def _names(chart, ranking):
  return [chart["albums"][i]["album"] for i, _ in chart["rankings"][ranking]]


def test_group_charts_for_a_year_and_since_release_sum_the_right_years(h):
  s3, ddb = group_history_world()
  for chart in ({"year": 2020}, {"year": 2020, "all": True}):
    assert h.handler({"group": GROUP, "chart": chart}, None, Deps(s3, ddb))["built"] == 1
  listened, since = s3.json(gpath(2020)), s3.json(gpath(2020, True))

  def plays(c, name):
    album = next(a for a in c["albums"] if a["album"] == name)
    return {c["members"][int(k)]: v for k, v in album["by"].items()}

  # The positive control: alice's 2019 plays (before release) count in neither; 2026's only since release.
  assert plays(listened, "X") == {"alice": 4, "bob": 1} and plays(since, "X") == {"alice": 10, "bob": 1}
  assert plays(since, "Y") == {"alice": 33, "bob": 2} and "Now" not in _names(since, "album")
  assert (listened["all"], since["all"], since["year"]) == (False, True, 2020)
  assert f"/group/{GROUP}/2020/all" in s3.objects[gpath(2020, True, "og.html")].decode()
  assert gpath() not in s3.objects and gpath(name="og.html") not in s3.objects  # nothing yearless
  index = json.loads(ddb.groups[(f"group#{GROUP}", "meta")]["charts"])
  assert {(c["year"], c["all"]) for c in index} == {(2020, False), (2020, True)}


def test_a_members_view_of_a_since_release_group_chart_is_their_own_chart(h):
  """Positive control (plan item 7), checked here and by web/test/group.test.mjs: the member re-rank
  of a group_core chart equals that member's own chart_core since-release order, over the same
  summed plays. This test builds both from the stores and keeps the committed fixture equal; the
  node test runs group.js's rows() on it. AOTY_REGEN=1 rewrites the fixture."""
  import os

  s3, ddb = group_history_world()
  h.handler({"group": GROUP, "chart": {"year": 2020, "all": True}}, None, Deps(s3, ddb))
  h.handler({"username": "alice", "year": 2020, "chart": {"year": 2020, "all": True}}, None, Deps(s3, ddb))
  group, own = s3.json(gpath(2020, True)), s3.json(path(2020, True))
  fixture = {"group": group, "member": "alice", "expected": _names(own, "album")}
  assert fixture["expected"] == ["Y", "X", "Z"]  # 33/12, 10/10, 1/4: tie-free
  if os.environ.get("AOTY_REGEN"):
    FIXTURE.write_text(json.dumps(fixture, indent=1, sort_keys=True) + "\n")
  committed = json.loads(FIXTURE.read_text())
  assert committed["expected"] == fixture["expected"]
  assert committed["group"]["albums"] == group["albums"] and committed["group"]["members"] == group["members"]


def test_a_members_sync_rebuilds_the_group_charts_that_read_its_year(h):
  s3, ddb = group_history_world()
  for chart in ({"year": 2020}, {"year": 2020, "all": True}):
    h.handler({"group": GROUP, "chart": chart}, None, Deps(s3, ddb))
  before = dict(s3.objects)
  ddb.users["bob"]["sync_finished_at"] = NOW + 10  # bob's 2026 just synced
  h.handler({"username": "bob", "year": 2026, "requested_at": NOW + 5}, None, Deps(s3, ddb, clock=NOW + 20))
  assert s3.objects[gpath(2020, True)] != before[gpath(2020, True)]  # reads 2026: rebuilt
  assert s3.objects[gpath(2020)] == before[gpath(2020)]  # doesn't: untouched
  # The default chart and its og.html; nothing yearless (AOTY-126, AOTY-173).
  assert gpath(2026) in s3.objects and gpath(2026, name="og.html") in s3.objects
  assert gpath() not in s3.objects and gpath(name="og.html") not in s3.objects


def test_a_group_visits_member_sync_never_makes_a_user_chart(h):
  s3, ddb = group_history_world()
  ev = {
    "username": "bob",
    "year": 2020,
    "requested_at": NOW,
    "chart": {"year": 2020, "all": True, "origin": "group"},
  }
  h.handler(ev, None, Deps(s3, ddb))
  assert not any(k[1].startswith("toys/aoty-test/data/users/bob/") for k in s3.objects)
  assert gpath(2020, True) not in s3.objects  # nor a group chart nobody built


def test_rebuild_all_and_restyle_reach_every_group_chart(h):
  s3, ddb = group_history_world()
  for chart in ({"year": 2020}, {"year": 2020, "all": True}):
    h.handler({"group": GROUP, "chart": chart}, None, Deps(s3, ddb))
  for k in (gpath(2020), gpath(2020, True)):
    del s3.objects[k]
  h.handler({"group": GROUP, "rebuild": "all"}, None, Deps(s3, ddb))
  assert gpath(2020) in s3.objects and gpath(2020, True) in s3.objects and gpath(2026) in s3.objects
  ddb.groups[(f"group#{GROUP}", "meta")]["theme"] = "kamp"
  h.handler({"group": GROUP, "restyle": True}, None, Deps(s3, ddb))
  assert all(s3.json(k).get("theme") == "kamp" for k in (gpath(2020), gpath(2020, True), gpath(2026)))
  assert gpath() not in s3.objects  # AOTY-126


def test_deleting_a_group_removes_every_years_files(h):
  s3, ddb = group_history_world()
  for chart in ({"year": 2020}, {"year": 2020, "all": True}, {"year": 2026}):
    h.handler({"group": GROUP, "chart": chart}, None, Deps(s3, ddb))
  charts = [{"year": 2020, "all": False}, {"year": 2020, "all": True}]
  for k in [k for k in ddb.groups if k[0] == f"group#{GROUP}"]:
    del ddb.groups[k]
  h.handler({"group": GROUP, "deleted": True, "charts": charts}, None, Deps(s3, ddb))
  assert not any(k[1].startswith(f"toys/aoty-test/data/groups/{GROUP}/") for k in s3.objects)


# ---- the pending GSI (AOTY-127) ---------------------------------------------------------------


def test_only_rows_on_the_index_are_looked_at(h, world):
  s3, ddb = world
  ddb.users["alice"]["chart_pending"] = 1  # pending, but not on the index (no pending_gsi): not checked
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert out["checked"] == 0


def test_the_key_is_set_while_charts_wait_and_removed_when_they_settle(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb, clock=NOW - 3))
  assert ddb.users["alice"]["pending_charts"] == 1 and ddb.users["alice"]["pending_gsi"] == "1"
  ddb.add_album("B", "Waiting", tracks=4)
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert out["built"] == 1 and out["checked"] == 1
  assert ddb.users["alice"]["pending_charts"] == 0 and "pending_gsi" not in ddb.users["alice"]


def test_terraform_declares_the_index_the_handler_queries(h):
  """The handler's names and tables.tf's must agree: a mismatch only shows in a deployed Lambda."""
  tf = (Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "tables.tf").read_text()
  users = " ".join(tf.split('resource "aws_dynamodb_table" "users"')[1].split('\nresource "')[0].split())
  assert f'attribute {{ name = "{h.PENDING_KEY}" type = "S" }}' in users
  assert re.search(
    rf'global_secondary_index {{ name = "{h.PENDING_INDEX}" projection_type = "KEYS_ONLY" '
    rf'key_schema {{ attribute_name = "{h.PENDING_KEY}" key_type = "HASH" }} }}',
    users,
  )


# ---- the group pending pass (AOTY-132) ---------------------------------------------------------


def gpending(year, all_=False):
  window = f"{year}/{'all/' if all_ else ''}"
  return ("store", f"groups/{GROUP}/{window}chart_pending.json")


def gmeta(ddb):
  return ddb.groups[(f"group#{GROUP}", "meta")]


def waiting_group_world(h):
  """group_history_world's group with its 2020 chart built (the visit path), waiting on alice's
  undated "W". Neither member has a user chart of 2020: only the group's own pending can rebuild it."""
  s3, ddb = group_history_world()
  s3.put_store({("A", "X"): 4, ("B", "Y"): 3, ("C", "Z"): 1, ("E", "W"): 40}, username="alice", year=2020)
  assert h.handler({"group": GROUP, "chart": {"year": 2020}}, None, Deps(s3, ddb))["built"] == 1
  return s3, ddb


def test_a_group_chart_waiting_on_albums_is_marked_with_its_pending_file(h):
  s3, ddb = waiting_group_world(h)
  saved = json.loads(s3.objects[gpending(2020)])
  assert saved == {"keys": [key("E", "W")], "tracks": [], "top": [key("E", "W")]}
  assert gmeta(ddb)["pending_gsi"] == "1"
  entry = {(c["year"], c["all"]): c for c in json.loads(gmeta(ddb)["charts"])}[(2020, False)]
  assert entry["pending"] == 1
  assert s3.json(gpath(2020))["pending_top"] == 1


def test_the_group_pass_rebuilds_a_chart_once_its_album_is_dated_and_then_unmarks_it(h):
  s3, ddb = waiting_group_world(h)
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 10))
  assert out["built"] == 0 and ddb.group_pending_queries == 1  # nothing landed: nothing rebuilt
  ddb.add_album("E", "W", year=2020, tracks=8)
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 20))
  assert out["built"] == 1
  assert "W" in _names(s3.json(gpath(2020)), "listener")
  assert "pending_gsi" not in gmeta(ddb)  # nothing waits any more
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 30))["built"] == 0


def test_the_group_pass_rebuilds_once_a_counting_albums_track_count_lands(h):
  s3, ddb = group_history_world()
  s3.put_store({("A", "X"): 4, ("E", "W"): 40}, username="alice", year=2020)
  ddb.add_album("E", "W", year=2020)
  del ddb.albums[key("E", "W")]["tracks"]  # dated 2020, never counted (AOTY-124)
  h.handler({"group": GROUP, "chart": {"year": 2020}}, None, Deps(s3, ddb))
  assert json.loads(s3.objects[gpending(2020)])["tracks"] == [key("E", "W")]
  assert "W" not in _names(s3.json(gpath(2020)), "listener")  # no count reads as a single
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 10))["built"] == 0
  ddb.albums[key("E", "W")]["tracks"] = 8
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 20))["built"] == 1
  assert "W" in _names(s3.json(gpath(2020)), "listener")


def test_a_cold_tail_change_waits_until_the_chart_is_five_minutes_old(h):
  s3, ddb = waiting_group_world(h)
  pending = json.loads(s3.objects[gpending(2020)])
  s3.objects[gpending(2020)] = json.dumps({**pending, "top": []}).encode()  # W: past every top 150
  ddb.add_album("E", "W", year=2020, tracks=8)
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60))["built"] == 0
  assert gmeta(ddb)["pending_gsi"] == "1"  # still waiting
  late = NOW + h.GROUP_PENDING_MIN_S + 1
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=late))["built"] == 1


def test_a_stale_group_chart_is_rebuilt_by_the_pass(h):
  s3, ddb = group_history_world()
  h.handler({"group": GROUP, "chart": {"year": 2020, "all": True}}, None, Deps(s3, ddb))
  charts = json.loads(gmeta(ddb)["charts"])
  for c in charts:
    c["stale"] = True
  h._save_group_index(Deps(s3, ddb), GROUP, {(c["year"], c["all"]): {k: v for k, v in c.items()
                                                                     if k not in ("year", "all")} for c in charts})  # fmt: skip
  assert gmeta(ddb)["pending_gsi"] == "1"
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 5))["built"] == 1
  assert not any(c.get("stale") for c in json.loads(gmeta(ddb)["charts"]))
  assert "pending_gsi" not in gmeta(ddb)


def test_a_group_marked_with_nothing_waiting_is_unmarked(h):
  s3, ddb = group_world()
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  gmeta(ddb)["pending_gsi"] = "1"  # e.g. a meta from a rollback
  assert h.handler({"pending": True}, None, Deps(s3, ddb))["built"] == 0
  assert "pending_gsi" not in gmeta(ddb)


def test_the_group_pass_counts_its_builds_in_the_metric_line(h, capsys):
  s3, ddb = waiting_group_world(h)
  ddb.add_album("E", "W", year=2020, tracks=8)
  capsys.readouterr()
  h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 20))
  line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
  assert line["groups_pending_built"] == 1 and "groups_pending_built" not in json.dumps(line["_aws"])


def test_terraform_declares_the_groups_pending_index(h):
  tf = (Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "tables.tf").read_text()
  groups = " ".join(tf.split('resource "aws_dynamodb_table" "groups"')[1].split('\nresource "')[0].split())
  assert f'attribute {{ name = "{h.PENDING_KEY}" type = "S" }}' in groups
  assert re.search(
    rf'global_secondary_index {{ name = "{h.GROUP_PENDING_INDEX}" projection_type = "KEYS_ONLY" '
    rf'key_schema {{ attribute_name = "{h.PENDING_KEY}" key_type = "HASH" }} }}',
    groups,
  )
  fn = (Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "functions.tf").read_text()
  assert '"${aws_s3_bucket.store.arn}/groups/*/chart_pending.json"' in fn


# ---- a visit's create (AOTY-136) ---------------------------------------------------------------


def test_a_create_builds_a_window_the_group_hasnt_got_and_skips_one_it_has(h):
  s3, ddb = group_history_world()
  out = h.handler({"group": GROUP, "chart": {"year": 2020, "all": True}, "create": True}, None, Deps(s3, ddb))
  assert out["built"] == 1 and gpath(2020, True) in s3.objects
  assert (2020, True) in h._group_index(gmeta(ddb))
  before = s3.objects[gpath(2020, True)]
  out = h.handler({"group": GROUP, "chart": {"year": 2020, "all": True}, "create": True}, None,
                  Deps(s3, ddb, clock=NOW + 60))  # fmt: skip
  assert out == {**out, "built": 0, "skipped": 1} and s3.objects[gpath(2020, True)] == before
  # A create for a group deleted since the visit does nothing.
  assert (
    h.handler({"group": "gone-group", "chart": {"year": 2020}, "create": True}, None, Deps(s3, ddb))["built"]
    == 0
  )


def test_a_created_window_is_then_kept_fresh_by_its_members_syncs(h):
  s3, ddb = group_history_world()
  h.handler({"group": GROUP, "chart": {"year": 2020}, "create": True}, None, Deps(s3, ddb))
  read = json.loads(gmeta(ddb)["charts"])[0]["read_at"]
  ddb.users["bob"]["sync_finished_at_2020"] = NOW + 10  # bob's 2020 synced again
  h.handler({"username": "bob", "year": 2020, "requested_at": NOW + 5}, None, Deps(s3, ddb, clock=NOW + 20))
  assert json.loads(gmeta(ddb)["charts"])[0]["read_at"] > read


# ---- the pending pass's rate (AOTY-139) ----------------------------------------------------------


def _cold(s3, loc):
  """Make every pending key cold (past the chart's top), as a since-release chart's tail is."""
  s3.objects[loc] = json.dumps({**s3.json(loc), "top": []}).encode()


def test_a_cold_tail_landing_waits_for_the_floor_a_top_one_doesnt(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))  # waiting on "Waiting"
  _cold(s3, PENDING)
  ddb.add_album("B", "Waiting")
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60))
  assert out["built"] == 0 and out["pending_deferred"] == 1
  assert ddb.users["alice"]["pending_gsi"] == "1"  # still marked: a later pass comes back
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + h.PENDING_COLD_S + 1))
  assert out["built"] == 1 and "Waiting" in [a["album"] for a in s3.json(CHART)["albums"]]


def test_a_top_landing_or_a_file_from_before_rebuilds_at_once(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  assert s3.json(PENDING)["top"] == [key("B", "Waiting")]  # in the top 150
  ddb.add_album("B", "Waiting")
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60))["built"] == 1
  # A pending file from before AOTY-139 (no "top") counts every key as top.
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", "Known"): 9, ("B", "Waiting"): 4})
  ddb.add_album("A", "Known")
  ddb.users["alice"] = {"username": "alice"}
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  s3.objects[PENDING] = json.dumps({"keys": [key("B", "Waiting")], "tracks": []}).encode()
  ddb.add_album("B", "Waiting")
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60))["built"] == 1


def test_a_deferred_chart_reads_only_its_top_keys(h, world):
  s3, ddb = world
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb))
  _cold(s3, PENDING)
  before = ddb.batch_gets
  h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60))
  assert ddb.batch_gets == before  # nothing in top: no lookups at all


def _member_rebuilt_with_group(h, group_cold):
  """alice's 2026 chart and the group's both wait on alice's "New"; then the lane dates it."""
  s3, ddb = group_world()
  s3.put_store({("A", "Shared"): 5, ("B", "Mine"): 50, ("N", "New"): 7}, username="alice")
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  if group_cold:
    _cold(s3, gpending(2026))
  ddb.add_album("N", "New")
  return s3, ddb


def test_a_rebuilt_members_marked_group_is_left_to_the_group_pass(h):
  s3, ddb = _member_rebuilt_with_group(h, group_cold=True)
  assert gmeta(ddb)["pending_gsi"] == "1"
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60))
  assert out["built"] == 1 and out.get("groups_built", 0) == 0  # alice's chart; the group's cold change waits
  assert out["pending_deferred"] == 1
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + h.GROUP_PENDING_MIN_S + 1))
  assert out.get("groups_built", 0) == 1


def test_a_settled_group_isnt_rebuilt_but_a_legacy_one_is(h):
  s3, ddb = group_world()
  s3.put_store({("A", "Shared"): 5, ("B", "Mine"): 50, ("N", "New"): 7}, username="alice")
  h.handler({"username": "alice"}, None, Deps(s3, ddb))  # alice waits on "New"
  ddb.add_album("N", "New")
  h.handler({"group": GROUP}, None, Deps(s3, ddb))  # the group, built after: waits on nothing
  assert "pending_gsi" not in gmeta(ddb)
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60)).get("groups_built", 0) == 0
  # The same with a group whose index predates AOTY-132 (empty): its charts are rebuilt as before.
  s3, ddb = group_world()
  s3.put_store({("A", "Shared"): 5, ("B", "Mine"): 50, ("N", "New"): 7}, username="alice")
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  ddb.add_album("N", "New")
  assert h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60)).get("groups_built", 0) == 1


# ---- the run's item cache (AOTY-150) ---------------------------------------------------------

SECOND = "second-group"
SECOND_CHART = ("site", f"toys/aoty-test/data/groups/{SECOND}/2026/chart.json")
SECOND_PENDING = ("store", f"groups/{SECOND}/2026/chart_pending.json")


def two_groups_world():
  """alice in two groups: the server, and one with frank, whose one album no one else played. alice's
  "New" has no albums item yet."""
  s3, ddb = group_world()
  s3.put_store({("A", "Shared"): 5, ("B", "Mine"): 50, ("N", "New"): 7}, username="alice")
  ddb.add_group(SECOND, ["alice", "frank"])
  s3.put_store({("F", "Frank's"): 3, ("A", "Shared"): 1}, username="frank")
  ddb.add_album("F", "Frank's")
  ddb.users["frank"] = {"username": "frank", "state": "done", "sync_finished_at": NOW - 60}
  return s3, ddb


def test_a_member_run_fetches_each_albums_key_once(h, capsys):
  s3, ddb = two_groups_world()
  out = h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert out["built"] == 3 and out["groups_built"] == 2  # alice's chart and both groups'
  assert sorted(ddb.requested) == sorted(set(ddb.requested))  # once each, the miss ("New") included
  assert set(ddb.requested) == {key("A", "Shared"), key("B", "Mine"), key("N", "New"), key("F", "Frank's")}
  assert out["items_fetched"] == 4 and out["items_reused"] > 0
  line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
  assert line["items_fetched"] == 4 and line["items_reused"] == out["items_reused"]
  # Shared items are read, never changed: each group built alone in a fresh run is the same chart.
  together = {loc: s3.json(loc) for loc in (GROUP_CHART, SECOND_CHART)}
  for group, loc in ((GROUP, GROUP_CHART), (SECOND, SECOND_CHART)):
    h.handler({"group": group}, None, Deps(s3, ddb))
    alone = s3.json(loc)
    assert alone["albums"] == together[loc]["albums"] and alone["rankings"] == together[loc]["rankings"]


def test_each_run_starts_with_an_empty_cache(h):
  s3, ddb = group_world()
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  # Once per run: each Deps is a new container, which keeps nothing from another (AOTY-169).
  assert ddb.requested.count(key("A", "Shared")) == 2


def test_a_run_that_raises_still_drops_its_cache(h, monkeypatch):
  seen = []

  def boom(deps, *a):
    seen.append(deps.item_cache)
    raise RuntimeError("boom")

  monkeypatch.setattr(h, "_dispatch", boom)
  deps = Deps(FakeS3(), FakeDDB())
  with pytest.raises(RuntimeError):
    h.handler({"username": "alice"}, None, deps)
  assert seen == [{}] and deps.item_cache is None


def test_an_item_landing_mid_run_is_left_pending_and_the_pending_pass_heals_it(h):
  # The lane dates "New" after alice's build read it: the second group's build reuses the miss, so
  # "New" waits in that chart's pending file, and the lane's poke (a later run) rebuilds it.
  s3, ddb = two_groups_world()
  calls = []

  def lane_writes(db):
    calls.append(1)
    if len(calls) == 2:  # the second group's fetch of frank's album, after alice's build
      db.add_album("N", "New")

  ddb.before_get = lane_writes
  h.handler({"username": "alice"}, None, Deps(s3, ddb))
  assert len(calls) == 2 and key("N", "New") in s3.json(SECOND_PENDING)["keys"]
  ddb.before_get = None
  out = h.handler({"pending": True}, None, Deps(s3, ddb, clock=NOW + 60))
  assert out["groups_pending_built"] >= 1
  assert key("N", "New") not in s3.json(SECOND_PENDING)["keys"]
  assert "New" in [a["album"] for a in s3.json(SECOND_CHART)["albums"]]


# ---- settled items kept across runs in a warm container (AOTY-169) -----------------------------------
#
# One Deps is one container: production's handler keeps its Deps in a module global.


def group_albums(s3, loc=GROUP_CHART):
  return [a["album"] for a in s3.json(loc)["albums"]]


def test_a_second_run_in_the_same_container_reads_no_settled_item_again(h, capsys):
  s3, ddb = group_world()
  deps = Deps(s3, ddb)
  h.handler({"group": GROUP}, None, deps)
  ddb.requested.clear()
  out = h.handler({"group": GROUP}, None, deps)
  assert out["built"] == 1 and ddb.requested == []  # main read both again
  assert out["items_fetched"] == 0 and out.get("items_kept") == 2
  assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]).get("items_kept") == 2
  assert deps.item_cache is None  # the run's own cache is still dropped (AOTY-150)


def test_a_key_the_lanes_poke_names_is_read_again(h):
  # A re-check moves "Mine" to 2025. The lane's poke names the key: the builder evicts it, and the
  # next build reads the new year. An unnamed settled key is still kept.
  s3, ddb = group_world()
  deps = Deps(s3, ddb)
  h.handler({"group": GROUP}, None, deps)
  assert "Mine" in group_albums(s3)
  ddb.albums[key("B", "Mine")]["year"] = 2025
  out = h.handler({"pending": True, "keys": [key("B", "Mine")]}, None, deps)
  assert out.get("items_evicted") == 1
  ddb.requested.clear()
  h.handler({"group": GROUP}, None, deps)
  assert ddb.requested == [key("B", "Mine")]
  assert "Mine" not in group_albums(s3)


def test_a_flush_poke_reads_everything_again(h):
  s3, ddb = group_world()
  deps = Deps(s3, ddb)
  h.handler({"group": GROUP}, None, deps)
  h.handler({"pending": True, "flush": True}, None, deps)
  ddb.requested.clear()
  h.handler({"group": GROUP}, None, deps)
  assert sorted(ddb.requested) == sorted([key("A", "Shared"), key("B", "Mine")])


def test_an_item_kept_longer_than_the_ttl_is_read_again(h):
  s3, ddb = group_world()
  deps = Deps(s3, ddb)
  h.handler({"group": GROUP}, None, deps)
  ddb.albums[key("B", "Mine")]["year"] = 2025  # a change no poke named (a lost poke)
  ttl = getattr(h, "ITEM_TTL_S", 3600)
  deps.clock = lambda: NOW + ttl - 1
  ddb.requested.clear()
  h.handler({"group": GROUP}, None, deps)
  assert ddb.requested == [] and "Mine" in group_albums(s3)  # within the TTL: kept
  deps.clock = lambda: NOW + ttl + 1
  h.handler({"group": GROUP}, None, deps)
  assert sorted(ddb.requested) == sorted([key("A", "Shared"), key("B", "Mine")])
  assert "Mine" not in group_albums(s3)


def test_undated_and_counting_keys_are_read_by_every_run_and_land(h):
  # Only settled items are kept: a key with no item, and a dated item still waiting on its count, are
  # what the pending pass waits on, so every run reads them again, even a keyless scheduled poke.
  s3, ddb = FakeS3(), FakeDDB()
  s3.put_store({("A", "Known"): 9, ("B", "Waiting"): 4, ("C", "Counting"): 6})
  ddb.add_album("A", "Known")
  ddb.add_album("C", "Counting")
  del ddb.albums[key("C", "Counting")]["tracks"]
  ddb.users["alice"] = {"username": "alice"}
  deps = Deps(s3, ddb)
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, deps)
  assert s3.json(PENDING)["keys"] == [key("B", "Waiting")]
  assert s3.json(PENDING)["tracks"] == [key("C", "Counting")]
  ddb.add_album("B", "Waiting")
  ddb.albums[key("C", "Counting")]["tracks"] = 8
  deps.clock = lambda: NOW + 60
  ddb.requested.clear()
  out = h.handler({"pending": True}, None, deps)
  assert out["built"] == 1
  assert key("A", "Known") not in ddb.requested  # settled: kept
  assert {key("B", "Waiting"), key("C", "Counting")} <= set(ddb.requested)
  chart = s3.json(CHART)
  assert {"Known", "Waiting", "Counting"} <= {a["album"] for a in chart["albums"]}
  assert s3.json(PENDING)["keys"] == [] and s3.json(PENDING)["tracks"] == []


def test_a_cold_container_reads_everything(h):
  s3, ddb = group_world()
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  ddb.requested.clear()
  out = h.handler({"group": GROUP}, None, Deps(s3, ddb))
  assert (
    sorted(ddb.requested) == sorted([key("A", "Shared"), key("B", "Mine")]) and out.get("items_kept", 0) == 0
  )


def test_the_kept_items_are_capped_oldest_first(h, monkeypatch):
  monkeypatch.setattr(h, "KEPT_MAX", 1, raising=False)
  s3, ddb = group_world()
  deps = Deps(s3, ddb)
  h.handler({"group": GROUP}, None, deps)
  assert list(getattr(deps, "kept_items", {})) == [key("B", "Mine")]  # read after "Shared"


def test_the_chart_builder_has_a_scheduled_pending_pass(h):
  tf = (Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "schedule.tf").read_text()
  block = " ".join(
    tf.split('resource "aws_scheduler_schedule" "chart_pending"')[1].split("\nresource ")[0].split()
  )
  assert "arn = aws_sqs_queue.chart.arn" in block and "jsonencode({ pending = true })" in block  # AOTY-144
  policy = " ".join(
    tf.split('data "aws_iam_policy_document" "mb_schedule"')[1].split("\nresource ")[0].split()
  )
  assert "\"sqs:SendMessage\"" in policy and "aws_sqs_queue.chart.arn" in policy


# ---- finished charts for a still-checking page's offer (AOTY-142) -------------------------------------


def test_real_builds_mark_which_years_are_finished_on_the_users_row(h):
  """The control for yearfields: chart_ready is a per-year field, so 2019's build can't stand in for
  2020's. 2020 is finished; 2019 still has an undated album in its top."""
  import api_core

  s3, ddb = FakeS3(), FakeDDB()
  ddb.users["alice"] = {"username": "alice", "registered_year": 2015}
  s3.put_store({("A", "Known"): 9}, year=2020)
  s3.put_store({("A", "Known"): 9, ("B", "Waiting"): 4}, year=2019)
  ddb.add_album("A", "Known", year=2020)
  for y in (2020, 2019):
    ddb.users["alice"] |= {
      f"last_synced_at_{y}": NOW - 60,
      f"sync_finished_at_{y}": NOW - 50,
      f"state_{y}": "done",
    }
    h.handler({"username": "alice", "year": y, "chart": {"year": y, "all": False}}, None, Deps(s3, ddb))
  row = ddb.users["alice"]
  assert row["chart_ready_2020"] is True and row["chart_ready_2019"] is False
  assert api_core.complete_windows(row) == [{"year": 2020, "all": False}]


def test_a_group_chart_with_a_waiting_member_isnt_finished(h):
  s3, ddb = group_world()  # dave is still on his first sync
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  entry = json.loads(gmeta(ddb)["charts"])[0]
  assert entry["ready"] is False
  del ddb.users["dave"]  # gone: the rest are ready and the chart ranks
  ddb.groups.pop((f"group#{GROUP}", "member#dave"))
  h.handler({"group": GROUP, "requested_at": NOW + 5}, None, Deps(s3, ddb, clock=NOW + 10))
  assert json.loads(gmeta(ddb)["charts"])[0]["ready"] is True


# ---- the chart queue (AOTY-144) ----------------------------------------------------------------


def test_a_queue_event_runs_each_record_and_reports_failures_in_the_batch_shape(h, world, monkeypatch):
  s3, ddb = world
  rec = {"messageId": "m1", "body": json.dumps({"username": "alice", "requested_at": NOW - 5})}
  out = h.handler({"Records": [rec]}, None, Deps(s3, ddb))
  assert out == {"batchItemFailures": []} and CHART in s3.objects

  def dies(*a, **kw):
    raise RuntimeError("past _guarded")

  monkeypatch.setattr(h, "_dispatch", dies)
  junk = {"messageId": "m0", "body": "not json"}
  out = h.handler(
    {"Records": [junk, {"messageId": "m2", "body": json.dumps({"pending": True})}]}, None, Deps(s3, ddb)
  )
  assert out == {"batchItemFailures": [{"itemIdentifier": "m2"}]}  # junk is dropped, not retried


def test_terraform_runs_the_chart_builder_from_its_fifo_queue(h):
  root = Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack"
  queues, fn = (root / "queues.tf").read_text(), (root / "functions.tf").read_text()
  chart = " ".join(queues.split('resource "aws_sqs_queue" "chart"')[1].split("\nresource ")[0].split())
  assert "fifo_queue = true" in chart and "content_based_deduplication = true" in chart
  assert (
    "visibility_timeout_seconds = local.functions.chart.timeout + 30" in chart
    and "maxReceiveCount = 2" in chart
  )
  mapping = " ".join(
    fn.split('resource "aws_lambda_event_source_mapping" "chart"')[1].split("\nresource ")[0].split()
  )
  assert "event_source_arn = aws_sqs_queue.chart.arn" in mapping and "batch_size = 1" in mapping
  assert (
    'function_response_types = ["ReportBatchItemFailures"]' in mapping
    and "scaling_config" not in mapping  # AWS refuses a maximum_concurrency above reserved concurrency 1
  )
  assert re.search(
    r"chart\s*=\s*\{\s*timeout\s*=\s*300,\s*memory\s*=\s*\d+,\s*reserved\s*=\s*1\s*\}", fn
  )  # still 1
  assert "{ actions = local.queue_consume, resources = [aws_sqs_queue.chart.arn] }" in fn
  assert "CHART_QUEUE_URL = aws_sqs_queue.chart.url" in fn
  sched = (root / "schedule.tf").read_text()
  target = " ".join(sched.split('resource "aws_scheduler_schedule" "chart_pending"')[1].split()).split(
    "depends_on"
  )[0]
  assert "arn = aws_sqs_queue.chart.arn" in target and 'message_group_id = "charts"' in target
  alarms = (root / "alarms.tf").read_text()
  assert "chart-event-age" not in alarms and "chart-events-dropped" not in alarms
  assert "QueueName = aws_sqs_queue.chart.name" in alarms and "aws_sqs_queue.chart_dlq_fifo.name" in alarms


def test_the_async_chart_path_is_retired(h):
  """AOTY-145: the chart builder's invoke config, AOTY-140's chart-dlq and its drain are gone; the FIFO
  queue's DLQ and mb's invoke config stay. Scans only .tf and .py files (docs may tell the history)."""
  repo = Path(__file__).resolve().parent.parent
  root = repo / "infra" / "modules" / "stack"
  fn, queues, alarms = ((root / f).read_text() for f in ("functions.tf", "queues.tf", "alarms.tf"))
  assert 'resource "aws_lambda_function_event_invoke_config" "chart"' not in fn
  assert 'resource "aws_sqs_queue" "chart_failed"' not in fn
  for base in (repo / "infra", repo / "lambdas"):
    for path in [*base.rglob("*.tf"), *base.rglob("*.py")]:
      if "node_modules" in path.parts or ".terraform" in path.parts:
        continue
      text = path.read_text()
      for gone in ("chart_failed", "CHART_FAILED_URL", '-chart-dlq"'):
        assert gone not in text, f"{path.relative_to(repo)} still names {gone}"
  for gone in ("_drain_failed", "_failed_target", "_failed_label", "FAILED_PER_RUN"):
    assert not hasattr(h, gone)
  with pytest.raises(TypeError):
    h.Deps(s3=None, ddb=None, env={}, sqs=object())  # nothing to drain with
  # AOTY-149: no env var and no invoke grant on chart either, while mb's and card's stay.
  for path in (repo / "infra").rglob("*.tf"):
    if ".terraform" not in path.parts:
      assert "CHART_FUNCTION" not in path.read_text(), f"{path.relative_to(repo)} still names it"
  assert 'function:${local.prefix}-chart"' not in fn
  assert 'function:${local.prefix}-mb"' in fn and 'function:${local.prefix}-card"' in fn
  # Kept: mb's invoke config, the FIFO queue's DLQ and its alarm.
  assert 'resource "aws_lambda_function_event_invoke_config" "mb"' in fn
  assert 'resource "aws_sqs_queue" "chart_dlq_fifo"' in queues
  assert "aws_sqs_queue.chart_dlq_fifo.name" in alarms


# ---- an unchanged settled year (AOTY-151) ---------------------------------------------------------


def settled_world(h):
  """group_history_world with alice's 2020/all, 2020 and 2019/all charts (all read 2020) and the group's
  2020 and 2020/all charts built; then alice's settled 2020 sync finishes again."""
  s3, ddb = group_history_world()
  for chart in ({"year": 2020, "all": True}, {"year": 2020}, {"year": 2019, "all": True}):
    h.handler({"username": "alice", "year": 2020, "chart": chart}, None, Deps(s3, ddb))
  for chart in ({"year": 2020}, {"year": 2020, "all": True}):
    h.handler({"group": GROUP, "chart": chart}, None, Deps(s3, ddb))
  ddb.users["alice"]["sync_finished_at_2020"] = NOW + 10
  return s3, ddb


def settled_poke(chart=None, unchanged=True, at=NOW + 5, user="alice"):
  ev = {"username": user, "year": 2020, "requested_at": at, "chart": chart or {"year": 2020, "all": True}}
  return {**ev, "unchanged": True} if unchanged else ev


def test_an_unchanged_settled_poke_builds_only_the_requested_chart(h):
  s3, ddb = settled_world(h)
  before, meta = dict(s3.objects), dict(gmeta(ddb))
  out = h.handler(settled_poke(), None, Deps(s3, ddb, clock=NOW + 20))
  assert (
    out.get("built", 0),
    out.get("dependents_skipped", 0),
    out.get("groups_built", 0),
    out.get("unchanged_pokes", 0),
  ) == (1, 2, 0, 1)
  assert s3.objects[path(2020, True)] != before[path(2020, True)]  # the requested chart, as today
  changed = {k for k in s3.objects if k[0] == "site" and s3.objects[k] != before.get(k)}
  assert changed <= {path(2020, True, n) for n in ("chart.json", "og.html", "og.png")}
  assert gmeta(ddb) == meta  # no group build, no stamp
  assert ddb.users["alice"]["all_built_at_2020"] == NOW + 20  # its window isn't left "building"
  # Two settled syncs in a row: the second still builds the requested chart and skips the rest.
  ddb.users["alice"]["sync_finished_at_2020"] = NOW + 30
  out = h.handler(settled_poke(at=NOW + 25), None, Deps(s3, ddb, clock=NOW + 40))
  assert (out.get("built", 0), out.get("dependents_skipped", 0), out.get("groups_built", 0)) == (1, 2, 0)
  assert s3.objects[path(2019, True)] == before[path(2019, True)] and gmeta(ddb) == meta


def test_without_unchanged_the_same_poke_rebuilds_the_dependents_and_groups(h):
  """The positive control."""
  s3, ddb = settled_world(h)
  before = dict(s3.objects)
  out = h.handler(settled_poke(unchanged=False), None, Deps(s3, ddb, clock=NOW + 20))
  # Built counts both kinds: 3 user charts and 2 group charts.
  assert (out.get("built", 0), out.get("groups_built", 0), out.get("dependents_skipped", 0)) == (5, 2, 0)
  assert s3.objects[path(2019, True)] != before[path(2019, True)]
  assert s3.objects[gpath(2020, True)] != before[gpath(2020, True)]


def test_an_unchanged_poke_still_skips_a_requested_chart_that_read_the_finish(h):
  s3, ddb = settled_world(h)
  h.handler(settled_poke(), None, Deps(s3, ddb, clock=NOW + 20))
  out = h.handler(settled_poke(at=NOW + 6), None, Deps(s3, ddb, clock=NOW + 30))  # the next year's poke
  assert out.get("built", 0) == 0 and out.get("skipped", 0) == 1


def test_an_unchanged_poke_creates_a_missing_requested_chart(h):
  s3, ddb = group_history_world()
  out = h.handler(settled_poke({"year": 2019, "all": True}), None, Deps(s3, ddb))
  assert out.get("built", 0) == 1 and path(2019, True) in s3.objects


def test_an_unchanged_group_visit_poke_builds_that_group_window_only(h):
  s3, ddb = settled_world(h)
  ddb.users["bob"]["sync_finished_at_2020"] = NOW + 10
  before = dict(s3.objects)
  visit = {"year": 2020, "all": True, "origin": "group"}
  out = h.handler(settled_poke(visit, user="bob"), None, Deps(s3, ddb, clock=NOW + 20))
  assert (out.get("built", 0), out.get("groups_built", 0)) == (1, 1)
  assert s3.objects[gpath(2020, True)] != before[gpath(2020, True)]  # the visited window, as today
  assert s3.objects[gpath(2020)] == before[gpath(2020)]  # another window reading 2020: left
  assert not any(k[1].startswith("toys/aoty-test/data/users/bob/") for k in s3.objects)
  # alice's poke from the same visit coalesces (AOTY-55), and builds none of her own charts.
  out = h.handler(settled_poke(visit), None, Deps(s3, ddb, clock=NOW + 30))
  assert (out.get("built", 0), out.get("groups_coalesced", 0), out.get("dependents_skipped", 0)) == (0, 1, 3)
  assert s3.objects[path(2020, True)] == before[path(2020, True)]


def test_an_unchanged_group_visit_to_a_window_the_group_hasnt_got_builds_nothing(h):
  s3, ddb = settled_world(h)
  out = h.handler(
    settled_poke({"year": 2019, "all": True, "origin": "group"}), None, Deps(s3, ddb, clock=NOW + 20)
  )
  assert out.get("built", 0) == 0 and gpath(2019, True) not in s3.objects  # the visit's create makes it


# ---- publish before covers (AOTY-152) -------------------------------------------------------------

CAA = "https://coverartarchive.org/"


def logged(s3, ddb, fm=None, card=None):
  """One ordered log of chart.json and og.html puts, users-row updates (a snapshot of the row after
  each, and the fields it REMOVEd), cover lookups and card invokes."""
  events = []
  put, update = s3.put_object, ddb.update_item

  def put_object(Bucket, Key, Body, **kw):
    put(Bucket, Key, Body, **kw)
    if Key.endswith("chart.json"):
      events.append(("put", Key, json.loads(Body)))
    elif Key.endswith("og.html"):
      events.append(("og", Key, Body.decode()))

  def update_item(**kw):
    update(**kw)
    if kw["TableName"] == "users":
      names = kw.get("ExpressionAttributeNames") or {}
      removed = [v for k, v in names.items() if k.startswith("#r")]
      events.append(("row", dict(ddb.users[kw["Key"]["username"]["S"]]), removed))

  s3.put_object, ddb.update_item = put_object, update_item
  if fm is not None:
    image = fm.album_image

    def album_image(artist, album):
      events.append(("lookup", album))
      return image(artist, album)

    fm.album_image = album_image
  if card is not None:
    invoke = card.invoke

    def logged_invoke(**kw):
      events.append(("card", json.loads(kw["Payload"])["chart"]))
      return invoke(**kw)

    card.invoke = logged_invoke
  return events


def first(events, kind, pred=lambda e: True):
  return next((i for i, e in enumerate(events) if e[0] == kind and pred(e)), None)


def last(events, kind):
  return max((i for i, e in enumerate(events) if e[0] == kind), default=None)


def puts(events, loc):
  return [e[2] for e in events if e[0] == "put" and e[1] == loc[1]]


def test_a_new_chart_is_published_before_its_cover_lookups_then_again_with_covers(h, world):
  # The ticket's test. Positive control: on the code before AOTY-152 there's one put, after the lookups.
  s3, ddb = world
  fm = FakeLastfm({"Known": LFM.format("k")})
  events = logged(s3, ddb, fm)
  out = h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  assert out["built"] == 1 and out["covers"] == 1
  charts = puts(events, CHART)
  assert len(charts) == 2
  lookup = first(events, "lookup")
  assert first(events, "put", lambda e: e[1] == CHART[1]) < lookup
  assert first(events, "row", lambda e: "chart_built_at" in e[1]) < lookup
  assert max(i for i, e in enumerate(events) if e[0] == "put" and e[1] == CHART[1]) > last(events, "lookup")
  before, after = charts
  assert before["covers_pending"] is True and "covers_pending" not in after
  known = lambda c: next(a for a in c["albums"] if a["album"] == "Known")  # noqa: E731
  assert known(before)["art"].startswith(CAA)  # the rg_mbid's CAA front until Last.fm answers
  assert known(after)["art"] == "https://lastfm.freetls.fastly.net/i/u/300x300/k.jpg"
  assert before["generated_at"] != after["generated_at"] and before["rankings"] == after["rankings"]
  assert ddb.users["alice"]["chart_built_at"] == NOW + 1  # strictly newer: the page refetches
  # The status is never ahead of the object: the second put comes before the second stamp.
  second_put = max(i for i, e in enumerate(events) if e[0] == "put" and e[1] == CHART[1])
  assert first(events, "row", lambda e: e[1].get("chart_built_at") == NOW + 1) > second_put
  # The per-year copy of the default chart (R5) is rewritten too.
  assert [c.get("covers_pending") for c in puts(events, path(2026))] == [True, None]
  index = json.loads(s3.objects[("store", "users/alice/charts.json")])["charts"]
  assert index[0]["built_at"] == NOW + 1


def test_a_warm_cover_cache_publishes_once(h, world, capsys):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=FakeLastfm({"Known": LFM.format("k")})))
  capsys.readouterr()
  fm = FakeLastfm()
  events = logged(s3, ddb, fm)
  h.handler(
    {"username": "alice", "requested_at": NOW + 5}, None, Deps(s3, ddb, clock=NOW + 10, lastfm_client=fm)
  )
  assert fm.calls == [] and len(puts(events, CHART)) == 1
  assert "covers_pending" not in s3.json(CHART) and ddb.users["alice"]["chart_built_at"] == NOW + 10
  line = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")][-1]
  assert line["covers_late"] == 0


def test_the_metric_line_counts_a_late_cover_write(h, world, capsys):
  s3, ddb = world
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=FakeLastfm({"Known": LFM.format("k")})))
  line = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")][-1]
  assert line["covers_late"] == 1 and "covers_late" not in {
    m["Name"] for m in line["_aws"]["CloudWatchMetrics"][0]["Metrics"]
  }


def test_the_first_visit_wall_is_removed_once_before_any_lookup(h, world):
  s3, ddb = world
  ddb.users["alice"]["preview"] = '{"wall":[]}'
  fm = FakeLastfm({"Known": LFM.format("k")})
  events = logged(s3, ddb, fm)
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  removes = [i for i, e in enumerate(events) if e[0] == "row" and "preview" in e[2]]
  assert len(removes) == 1 and removes[0] < first(events, "lookup")
  assert "preview" not in ddb.users["alice"]


def test_a_top_album_waiting_on_its_cover_gets_one_card_after_the_lookups(h, world):
  s3, ddb = world
  fm, card = FakeLastfm({"Known": LFM.format("k")}), FakeCardLambda(drawn())
  events = logged(s3, ddb, fm, card)
  h.handler({"username": "alice"}, None, with_card(Deps(s3, ddb, lastfm_client=fm), card))
  (i,) = [n for n, e in enumerate(events) if e[0] == "card"]
  assert i > last(events, "lookup")
  assert events[i][1]["albums"][0]["art"].startswith("https://lastfm.freetls.fastly.net/")
  # A new chart still gets its preview page before the lookups (R2: a known link never 403s), bare.
  bare = first(events, "og", lambda e: e[1] == OG[1])
  assert bare < first(events, "lookup") and "og.png" not in events[bare][2]
  assert "og.png" in s3.objects[OG].decode()


def test_an_indexed_charts_preview_is_left_alone_until_its_card_is_drawn(h, world):
  # R2: a working card is never replaced by a bare cover (Discord caches embeds for days).
  s3, ddb = world
  h.handler({"username": "alice"}, None, with_card(Deps(s3, ddb), FakeCardLambda(drawn())))  # no Last.fm
  assert "og.png" in s3.objects[OG].decode()
  fm, card = FakeLastfm({"Known": LFM.format("k")}), FakeCardLambda(drawn())
  events = logged(s3, ddb, fm, card)
  h.handler({"username": "alice", "requested_at": NOW + 5}, None,
            with_card(Deps(s3, ddb, clock=NOW + 10, lastfm_client=fm), card))  # fmt: skip
  lookup = first(events, "lookup")
  assert lookup is not None and first(events, "og") > lookup and first(events, "card") > lookup
  assert len(card.calls) == 1 and "og.png" in s3.objects[OG].decode()


def test_a_top_album_with_its_cover_gets_its_card_at_the_first_write(h, world):
  s3, ddb = world
  ddb.add_album("B", "Waiting")  # ranked below Known, with no cover anywhere yet
  store = json.loads(gzip.decompress(s3.objects[("store", "users/alice/2026/weeks.json.gz")]))
  store["albums"][key("A", "Known")]["image"] = LFM.format("scrobbled")
  s3.objects[("store", "users/alice/2026/weeks.json.gz")] = gzip.compress(json.dumps(store).encode())
  fm, card = FakeLastfm({"Waiting": LFM.format("w")}), FakeCardLambda(drawn())
  events = logged(s3, ddb, fm, card)
  h.handler({"username": "alice"}, None, with_card(Deps(s3, ddb, lastfm_client=fm), card))
  assert fm.calls == ["Waiting"] and len(card.calls) == 1
  assert first(events, "card") < first(events, "lookup")
  assert len(puts(events, CHART)) == 2
  assert "og.png" in s3.objects[OG].decode()


def test_out_of_time_the_cover_pass_is_dropped_and_the_chart_written_once(h, world):
  s3, ddb = world

  class Short:
    def get_remaining_time_in_millis(self):
      return h.TIME_MARGIN_MS - 1

  fm = FakeLastfm({"Known": LFM.format("k")})
  events = logged(s3, ddb, fm)
  h.handler({"username": "alice"}, Short(), Deps(s3, ddb, lastfm_client=fm))
  assert fm.calls == [] and len(puts(events, CHART)) == 1 and "covers_pending" not in s3.json(CHART)
  assert ddb.users["alice"]["chart_built_at"] == NOW


def test_the_cover_pass_stops_at_the_lambdas_time_and_still_clears_the_flag(h, monkeypatch):
  monkeypatch.setattr(h, "COVER_WORKERS", 1)  # exact accounting needs one lookup at a time
  s3, ddb = _many(200)
  ddb.users["alice"] = {"username": "alice"}
  mono = Mono()

  class Draining:
    def get_remaining_time_in_millis(self):
      return h.TIME_MARGIN_MS + 10_000 - int(mono.t * 1000)  # 10 s to spare, running down

  fm = FakeLastfm(mono=mono, cost=1.0)
  events = logged(s3, ddb, fm)
  h.handler({"username": "alice"}, Draining(), Deps(s3, ddb, lastfm_client=fm, mono=mono))
  assert len(fm.calls) == 10  # nothing submitted past the deadline
  charts = puts(events, CHART)
  assert len(charts) == 2 and charts[0]["covers_pending"] is True and "covers_pending" not in charts[1]


def test_with_no_cover_found_the_second_write_still_clears_the_flag(h, world):
  s3, ddb = world
  fm = FakeLastfm()
  events = logged(s3, ddb, fm)
  h.handler({"username": "alice"}, None, Deps(s3, ddb, lastfm_client=fm))
  charts = puts(events, CHART)
  assert fm.calls == ["Known"] and len(charts) == 2 and "covers_pending" not in charts[1]
  assert ddb.users["alice"]["chart_built_at"] == NOW + 1


@pytest.mark.parametrize("chart, field", [
  ({"year": 2020, "all": True}, "all_built_at_2020"),  # since release
  ({"year": 2020}, "chart_built_at_2020"),  # a listened year that isn't the default
])  # fmt: skip
def test_any_year_and_window_publishes_before_its_covers(h, chart, field):
  s3, ddb = history_world()
  fm = FakeLastfm({"X": LFM.format("x")})
  events = logged(s3, ddb, fm)
  h.handler({"username": "alice", "year": 2020, "chart": chart}, None, Deps(s3, ddb, lastfm_client=fm))
  loc = path(2020, chart.get("all", False))
  charts = puts(events, loc)
  assert len(charts) == 2 and charts[0]["covers_pending"] is True and "covers_pending" not in charts[1]
  assert first(events, "put", lambda e: e[1] == loc[1]) < first(events, "lookup")
  assert first(events, "row", lambda e: field in e[1]) < first(events, "lookup")
  assert ddb.users["alice"][field] == NOW + 1
  assert CHART not in s3.objects and LEGACY_CHART not in s3.objects  # only the requested chart


# ---- nothing yearless: no chart.json (AOTY-126), no og.html or og.png (AOTY-173) ---------------------

LEGACY_OG = ("site", "toys/aoty-test/data/users/alice/og.html")
LEGACY_PNG = ("site", "toys/aoty-test/data/users/alice/og.png")
LEGACY_GROUP_CHART = ("site", f"toys/aoty-test/data/groups/{GROUP}/chart.json")
LEGACY_GROUP_OG = ("site", f"toys/aoty-test/data/groups/{GROUP}/og.html")
LEGACY_GROUP_PNG = ("site", f"toys/aoty-test/data/groups/{GROUP}/og.png")
# A key with a year in it: data/(users|groups)/<id>/<YYYY>/[all/]<file>.
YEARED = re.compile(r"^toys/aoty-test/data/(users|groups)/[^/]+/\d{4}/(all/)?[^/]+$")


class EchoCard:
  """The card Lambda drawing every card it's asked for, at the key it was asked for."""

  def __init__(self):
    self.keys = []

  def invoke(self, FunctionName, InvocationType, Payload):
    key = json.loads(Payload)["key"]
    self.keys.append(key)
    body = json.dumps({"ok": True, "key": key}).encode()
    return {"Payload": type("Body", (), {"read": lambda self: body})()}


def _image(s3, loc):
  m = re.search(r'<meta property="og:image" content="([^"]+)">', s3.objects[loc].decode())
  return m and m.group(1)


def test_no_yearless_key_of_any_kind_is_written_and_the_default_years_page_has_its_card(h):
  # Positive control: on the code before AOTY-126 the builder also wrote the legacy chart.json, and
  # before AOTY-173 the legacy og.html and og.png (users and groups, builds and restyles).
  s3, ddb = group_history_world()
  written = []
  real_put = s3.put_object
  s3.put_object = lambda **kw: (written.append(kw["Key"]), real_put(**kw))[1]
  card = EchoCard()

  def run(event, clock=NOW):
    out = h.handler(event, None, with_card(Deps(s3, ddb, clock=clock), card))
    assert out["failed"] == 0, event

  run({"username": "alice", "requested_at": NOW - 5})  # the default year's chart (its groups follow)
  run({"username": "alice", "year": 2020, "chart": {"year": 2020}})  # a past year's
  run({"group": GROUP})  # the group's default chart
  run({"group": GROUP, "chart": {"year": 2020}})  # and a past year's
  ddb.users["alice"]["theme"] = "beach-house"
  run({"username": "alice", "restyle": True}, NOW + 60)
  group_meta(ddb)["theme"] = "kamp"
  run({"group": GROUP, "restyle": True}, NOW + 60)

  site = [k for k in written if k.startswith("toys/aoty-test/data/")]
  assert site and not [k for k in site if not YEARED.match(k)]  # chart.json, og.html, og.png alike
  assert not [k for k in card.keys if not YEARED.match(k)]  # no card drawn at a yearless og.png
  for loc in (LEGACY_CHART, LEGACY_OG, LEGACY_PNG, LEGACY_GROUP_CHART, LEGACY_GROUP_OG, LEGACY_GROUP_PNG):
    assert loc not in s3.objects, loc
  # The restyled theme reached the per-year charts...
  assert s3.json(path(2026))["theme"] == "beach-house" and s3.json(path(2020))["theme"] == "beach-house"
  assert s3.json(gpath(2026))["theme"] == "kamp"
  # ...and the default year's pages (what kamp-site's bare-path bots read) show its restyled card,
  # drawn at the og.png beside them.
  for page, png in (
    (path(2026, name="og.html"), "data/users/alice/2026/og.png"),
    (gpath(2026, name="og.html"), f"data/groups/{GROUP}/2026/og.png"),
  ):
    assert f"/toys/aoty-test/{png}?v=" in (_image(s3, page) or ""), page
  assert card.keys.count("toys/aoty-test/data/users/alice/2026/og.png") == 2  # the build, then the restyle
  assert card.keys.count(f"toys/aoty-test/data/groups/{GROUP}/2026/og.png") >= 2


def test_a_group_delete_still_removes_the_legacy_files(h):
  s3, ddb = group_history_world()
  h.handler({"group": GROUP}, None, Deps(s3, ddb))
  for loc in (LEGACY_GROUP_CHART, LEGACY_GROUP_OG, LEGACY_GROUP_PNG):
    s3.objects[loc] = b"left from before AOTY-126 and AOTY-173"
  for k in [k for k in ddb.groups if k[0] == f"group#{GROUP}"]:
    del ddb.groups[k]
  h.handler({"group": GROUP, "deleted": True}, None, Deps(s3, ddb))
  assert not any(k[1].startswith(f"toys/aoty-test/data/groups/{GROUP}/") for k in s3.objects)


# ---- the chart role has no Scan (AOTY-131) ----------------------------------------------------


def _chart_role_statements():
  tf = (Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "functions.tf").read_text()
  block = tf.split("\n    chart = [\n")[1].split("\n    uptime = []")[0]
  return [s for s in block.split("\n      {\n")[1:]]


def test_the_chart_role_cannot_scan_the_users_table_or_touch_meta():
  """AOTY-131: the one Scan was the pending GSI's migration (AOTY-127), and its marker lived in meta/*."""
  statements = _chart_role_statements()
  assert statements  # the parse found the role
  for s in statements:
    if "aws_dynamodb_table.users.arn" in s:
      assert "dynamodb:Scan" not in s
    assert "/meta/*" not in s
  assert not any("dynamodb:Scan" in s for s in statements)


def test_the_migration_is_gone_from_the_handler(h):
  source = Path(h.__file__).read_text()
  assert not hasattr(h, "_migrate_pending") and not hasattr(h, "PENDING_MIGRATED_KEY")
  assert "meta/pending_gsi" not in source


def test_a_pending_pass_works_with_only_query_and_rebuilds_a_pending_row(h, world):
  s3, ddb = world

  def no_scan(*a, **kw):
    raise AssertionError("the chart role has no Scan")

  ddb.scan = no_scan
  h.handler({"username": "alice", "requested_at": NOW - 5}, None, Deps(s3, ddb, clock=NOW - 3))
  assert ddb.users["alice"]["pending_gsi"] == "1"
  ddb.add_album("B", "Waiting", tracks=4)
  out = h.handler({"pending": True}, None, Deps(s3, ddb))
  assert out["built"] == 1 and out["checked"] == 1

"""The api's group routes (AOTY-48) against in-memory fakes.

FakeGroupsDDB knows the handler's own condition expressions by their exact text, not a general
DynamoDB evaluator: a new condition fails loudly here (CONDITIONS) instead of being half-understood.
The race between real concurrent transactions is checked in sandbox (the PR's manual test plan).
"""

import importlib.util
import json
import re
import threading
import time
from pathlib import Path

import api_core
import groups_store
import pytest
from test_api_handler import NOW, ConditionFailed, FakeDDB, FakeLastfm, FakeSQS

from common import dynamo, guardrails, session
from common import groups as grp

HANDLER = Path(__file__).resolve().parent.parent / "lambdas" / "api" / "handler.py"
BASE = "/toys/aoty-test/"
KEY = "k" * 48
ENV = {"USERS_TABLE": "users", "GUARD_TABLE": "guard", "GROUPS_TABLE": "groups", "SYNC_QUEUE_URL": "q/sync",
       "CHART_QUEUE_URL": "q/chart.fifo", "GROUP_WRITES": "true"}  # fmt: skip


@pytest.fixture
def h(monkeypatch):
  monkeypatch.setenv("BASE_PATH", BASE)
  spec = importlib.util.spec_from_file_location("api_handler_groups", HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


class Cancelled(Exception):
  def __init__(self, reasons):
    self.response = {"Error": {"Code": "TransactionCanceledException"}, "CancellationReasons": reasons}


def _has(item):
  return item is not None


CONDITIONS = {
  None: lambda it, v: True,
  "attribute_not_exists(pk)": lambda it, v: it is None,
  "attribute_exists(pk)": lambda it, v: it is not None,
  "attribute_exists(pk) AND #o = :me": lambda it, v: _has(it) and it.get("owner") == v[":me"],
  "attribute_exists(pk) AND #o = :me AND member_count < :max":
    lambda it, v: _has(it) and it.get("owner") == v[":me"] and it.get("member_count", 0) < v[":max"],
  "#o = :me AND member_count = :n":
    lambda it, v: _has(it) and it.get("owner") == v[":me"] and it.get("member_count") == v[":n"],
  # a rename's old meta, guarded against a theme saved since it was read (AOTY-76)
  "#o = :me AND member_count = :n" + groups_store.THEME_UNSET:
    lambda it, v: _has(it) and it.get("owner") == v[":me"] and it.get("member_count") == v[":n"]
    and "theme_set_at" not in it,
  "#o = :me AND member_count = :n" + groups_store.THEME_SAME:
    lambda it, v: _has(it) and it.get("owner") == v[":me"] and it.get("member_count") == v[":n"]
    and it.get("theme_set_at") == v[":ts"],
  # ... and against a background saved since too (AOTY-96): a rename guards both
  **{
    "#o = :me AND member_count = :n" + theme + background:
      (lambda t, b: lambda it, v: _has(it) and it.get("owner") == v[":me"] and it.get("member_count") == v[":n"]
       and (("theme_set_at" not in it) if t == "unset" else it.get("theme_set_at") == v[":ts"])
       and (("background_set_at" not in it) if b == "unset" else it.get("background_set_at") == v[":bs"]))(t, b)
    for t, theme in (("unset", groups_store.THEME_UNSET), ("same", groups_store.THEME_SAME))
    for b, background in (("unset", groups_store.BACKGROUND_UNSET), ("same", groups_store.BACKGROUND_SAME))
  },
  # a group visit's sync claim and release (AOTY-55)
  # ... per window, at most WINDOWS_PER_HOUR an hour (AOTY-122): conditioned on last_claim_at as read
  groups_store.CLAIM_FIRST: lambda it, v: _has(it) and "last_claim_at" not in it,
  groups_store.CLAIM_NEXT: lambda it, v: _has(it) and it.get("last_claim_at") == v[":last"],
  groups_store.RELEASE_SYNC: lambda it, v: _has(it) and it.get("last_claim_at") == v[":now"],
  groups_store.CLAIM_CREATE: lambda it, v: _has(it) and it.get("window_create_at", v[":cut"]) <= v[":cut"],
  # sign out everywhere (AOTY-57)
  groups_store.REVOKE: lambda it, v: it is None or "revoked_at" not in it or it["revoked_at"] < v[":now"],
}  # fmt: skip


FUNCTIONS_TF = Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "functions.tf"


def api_groups_grant():
  """The api role's DynamoDB actions on the groups table, read from functions.tf (AOTY-161): the
  statement after the "Groups (AOTY-48)" comment. The fake refuses any call outside it, as IAM would."""
  text = FUNCTIONS_TF.read_text()
  start = text.index("# Groups (AOTY-48).")
  block = text[start : text.index("resources", start)]
  return set(re.findall(r'"dynamodb:(\w+)"', block))


# TransactWriteItems has no IAM action: each item authorizes as its own kind (functions.tf says so too).
TRANSACT_ACTIONS = {"Put": "PutItem", "Update": "UpdateItem", "Delete": "DeleteItem",
                    "ConditionCheck": "ConditionCheckItem"}  # fmt: skip
TRANSACT_MAX = 100  # DynamoDB's TransactWriteItems limit


class FakeGroupsDDB(FakeDDB):
  """The users and guard tables (FakeDDB), plus the groups table: (pk, sk) -> plain item.

  It holds the groups table to DynamoDB's real limits (AOTY-161): at most 100 items per transaction,
  never the same item twice in one, and only the actions the api role is granted there."""

  GRANT = api_groups_grant()

  def _granted(self, action):
    assert action in self.GRANT, f"the api role has no dynamodb:{action} on the groups table"

  def __init__(self, **kw):
    super().__init__(**kw)
    self.groups, self.conflicts, self.before_transact = {}, 0, None
    self.transactions = []
    # AOTY-49: by_member rows whose group is gone (the index lags), batch gets to answer unprocessed
    self.stale_index, self.unprocessed, self.group_batches = [], 0, []

  # -- groups table helpers
  def seed(self, slug, owner, members, name=None, **meta):
    pk = grp.pk(slug)
    self.groups[(pk, "meta")] = {"pk": pk, "sk": "meta", "name": name or slug, "owner": owner,
                                 "member_count": len(members), "updated_at": NOW - 100, **meta}  # fmt: skip
    for m in members:
      self.groups[(pk, f"member#{m}")] = {"pk": pk, "sk": f"member#{m}", "username": m, "added_at": NOW - 100}

  def meta(self, slug):
    return self.groups.get((grp.pk(slug), "meta"))

  def members(self, slug):
    pk = grp.pk(slug)
    return sorted(sk[len("member#") :] for p, sk in self.groups if p == pk and sk.startswith("member#"))

  @staticmethod
  def _k(key):
    return key["pk"]["S"], key["sk"]["S"]

  @staticmethod
  def _apply_update(item, expr, names, values):
    names = names or {}
    adds, _, sets = (
      expr.removeprefix("ADD ").partition(" SET ") if expr.startswith("ADD ") else ("", "", expr)
    )
    sets = sets.removeprefix("SET ")
    for part in filter(None, adds.split(", ")):
      field, value = part.split(" ")
      item[field] = item.get(field, 0) + values[value]
    for part in filter(None, sets.split(", ")):
      field, value = part.split(" = ")
      item[names.get(field, field)] = values[value]

  # -- the DynamoDB calls the handler makes on the groups table
  @classmethod
  def _op_key(cls, spec):
    return cls._k(spec["Key"]) if "Key" in spec else (spec["Item"]["pk"]["S"], spec["Item"]["sk"]["S"])

  def transact_write_items(self, TransactItems):
    # DynamoDB validates the request before it looks at any item: a ValidationException, never a partial write.
    assert len(TransactItems) <= TRANSACT_MAX, f"TransactWriteItems of {len(TransactItems)} items (max 100)"
    keys = [self._op_key(next(iter(op.values()))) for op in TransactItems]
    assert len(keys) == len(set(keys)), "a transaction can't touch the same item twice"
    for op in TransactItems:
      self._granted(TRANSACT_ACTIONS[next(iter(op))])
    self.transactions.append(TransactItems)
    if self.before_transact:
      hook, self.before_transact = self.before_transact, None
      hook(self)
    if self.conflicts:
      self.conflicts -= 1
      raise Cancelled([{"Code": "TransactionConflict"} for _ in TransactItems])
    reasons, plans = [], []
    for op in TransactItems:
      ((kind, spec),) = op.items()
      assert spec["TableName"] == "groups"
      key = self._op_key(spec)
      current = self.groups.get(key)
      values = dynamo.from_item(spec.get("ExpressionAttributeValues") or {})
      ok = CONDITIONS[spec.get("ConditionExpression")](current, values)
      reason = {"Code": "None" if ok else "ConditionalCheckFailed"}
      if not ok and current and spec.get("ReturnValuesOnConditionCheckFailure") == "ALL_OLD":
        reason["Item"] = dynamo.to_item(current)
      reasons.append(reason)
      plans.append((kind, key, spec, values))
    if any(r["Code"] != "None" for r in reasons):
      raise Cancelled(reasons)
    for kind, key, spec, values in plans:
      if kind == "Put":
        self.groups[key] = dynamo.from_item(spec["Item"])
      elif kind == "Delete":
        self.groups.pop(key, None)
      elif kind == "ConditionCheck":
        pass
      else:
        self._apply_update(self.groups.setdefault(key, {}), spec["UpdateExpression"],
                           spec.get("ExpressionAttributeNames"), values)  # fmt: skip

  def query(self, TableName, KeyConditionExpression, ExpressionAttributeValues, IndexName=None,
            ExpressionAttributeNames=None, **kw):  # fmt: skip
    assert TableName == "groups"
    self._granted("Query")
    v = dynamo.from_item(ExpressionAttributeValues)
    if IndexName == "by_owner":
      assert KeyConditionExpression == "#o = :o"
      rows = [it for it in self.groups.values() if it.get("sk") == "meta" and it.get("owner") == v[":o"]]
    elif IndexName == "by_member":  # keys only (AOTY-49)
      assert KeyConditionExpression == "username = :u"
      rows = [{k: it[k] for k in ("pk", "sk", "username")} for _, it in sorted(self.groups.items())
              if it.get("username") == v[":u"]]  # fmt: skip
      rows += self.stale_index
    else:
      assert IndexName is None and KeyConditionExpression == "pk = :pk"
      rows = [it for (p, _), it in sorted(self.groups.items()) if p == v[":pk"]]
    return {"Items": [dynamo.to_item(r) for r in rows]}

  # FakeDDB's get_item and update_item take its lock and call these (AOTY-174: a visit's threads).
  def _get_item(self, TableName, Key, **kw):
    if TableName == "groups":
      self._granted("GetItem")
      item = self.groups.get(self._k(Key))
      return {"Item": dynamo.to_item(item)} if item else {}
    return super()._get_item(TableName, Key, **kw)

  def _update_item(self, TableName, Key, UpdateExpression, ExpressionAttributeNames=None,
                   ExpressionAttributeValues=None, ConditionExpression=None, **kw):  # fmt: skip
    if TableName != "groups":
      return super()._update_item(TableName, Key, UpdateExpression, ExpressionAttributeNames,
                                  ExpressionAttributeValues, ConditionExpression, **kw)  # fmt: skip
    self._granted("UpdateItem")
    key, values = self._k(Key), dynamo.from_item(ExpressionAttributeValues or {})
    current = self.groups.get(key)
    if not CONDITIONS[ConditionExpression](current, values):
      e = ConditionFailed()
      e.response = {**e.response, **({"Item": dynamo.to_item(current)} if current else {})}
      raise e
    current = self.groups.setdefault(key, {"pk": key[0], "sk": key[1]}) if current is None else current
    before = dict(current)
    self._apply_update(current, UpdateExpression, ExpressionAttributeNames, values)
    if kw.get("ReturnValues") == "UPDATED_OLD":
      changed = {k: v for k, v in before.items() if current.get(k) != v}
      return {"Attributes": dynamo.to_item(changed)}
    return {}

  def batch_get_item(self, RequestItems):
    ((table, req),) = RequestItems.items()
    assert len(req["Keys"]) <= 100
    if table == "groups":  # the metas of a member's groups (AOTY-49)
      self._granted("BatchGetItem")
      self.group_batches.append(len(req["Keys"]))
      keys = [self._k(k) for k in req["Keys"]]
      if self.unprocessed:
        self.unprocessed -= 1
        return {"Responses": {table: []}, "UnprocessedKeys": {table: {"Keys": req["Keys"]}}}
      rows = [self.groups[k] for k in keys if k in self.groups]
      return {"Responses": {table: [dynamo.to_item({f: r[f] for f in ("pk", "name", "owner") if f in r})
                                    for r in rows]}, "UnprocessedKeys": {}}  # fmt: skip
    assert table == "users"
    rows = [self.rows[k["username"]["S"]] for k in req["Keys"] if k["username"]["S"] in self.rows]
    wanted = None
    if "ProjectionExpression" in req:
      # As DynamoDB: only the attributes named (placeholders or bare), and never the same path twice
      # (AOTY-137: ignoring the projection hid a read that fetched only the default year's fields).
      names = req.get("ExpressionAttributeNames", {})
      paths = [names.get(a.strip(), a.strip()) for a in req["ProjectionExpression"].split(",")]
      assert len(paths) == len(set(paths)), "Two document paths overlap"
      wanted = set(paths)
    out = [{k: v for k, v in r.items() if k != "progress" and (wanted is None or k in wanted)} for r in rows]
    return {"Responses": {table: [dynamo.to_item(r) for r in out]}, "UnprocessedKeys": {}}


def deps(h, ddb=None, sqs=None, fm=None, env=None, auth=None, chart_fail=False, **settings):
  s = guardrails.Settings(**settings)
  # Chart requests go to the chart queue (AOTY-144); `d.sqs.chart` is the tests' view of them.
  sqs = sqs or FakeSQS()
  sqs.chart_fail = chart_fail
  return h.Deps(ddb=ddb or FakeGroupsDDB(), sqs=sqs, env={**ENV, **(env or {})},
                lastfm_client=fm or FakeLastfm(), clock=lambda: NOW, settings=lambda: s,
                auth_secrets=lambda: ({"session_key": KEY} if auth is None else auth),
                sleep=lambda s: None)  # fmt: skip


def test_the_fake_holds_the_groups_table_to_the_roles_grant_and_dynamodbs_limits():
  """AOTY-161: a write path the fake allows must be one DynamoDB and the api role allow."""
  assert FakeGroupsDDB.GRANT == {"GetItem", "Query", "PutItem", "UpdateItem", "DeleteItem",
                                 "ConditionCheckItem", "BatchGetItem"}  # fmt: skip
  ddb = FakeGroupsDDB()
  assert not hasattr(ddb, "batch_write_item")  # not granted: BatchWriteItem would be AccessDenied
  delete = lambda i: {"Delete": {"TableName": "groups", "Key": groups_store._key("g", f"member#m{i}")}}  # noqa: E731
  with pytest.raises(AssertionError, match="max 100"):
    ddb.transact_write_items(TransactItems=[delete(i) for i in range(101)])
  with pytest.raises(AssertionError, match="same item twice"):
    ddb.transact_write_items(TransactItems=[delete(1), delete(1)])
  ddb.GRANT = FakeGroupsDDB.GRANT - {"DeleteItem"}
  with pytest.raises(AssertionError, match="DeleteItem"):
    ddb.transact_write_items(TransactItems=[delete(1)])
  del ddb.GRANT
  ddb.transact_write_items(TransactItems=[delete(i) for i in range(100)])  # at the limit is fine
  assert ddb.transactions == [[delete(i) for i in range(100)]]


def test_the_api_has_no_lambda_client_any_more(h):
  """AOTY-149: chart requests only go to the queue; nothing invokes the chart function."""
  with pytest.raises(TypeError):
    h.Deps(ddb=FakeGroupsDDB(), sqs=FakeSQS(), env=ENV, lam=object())


def call(h, d, method, path, body=None, user="alice", ctype="application/json"):
  path, _, query = path.partition("?")
  event = {"rawPath": f"{BASE}api/{path}", "requestContext": {"http": {"method": method, "sourceIp": "1.2.3.4"}},
           "headers": {"content-type": ctype} if ctype else {}}  # fmt: skip
  if query:
    event["queryStringParameters"] = dict(part.split("=", 1) for part in query.split("&"))
  if user:
    event["cookies"] = [f"{session.SESSION_COOKIE}={session.new_session(user, KEY, NOW)}"]
  if body is not None:
    event["body"] = json.dumps(body)
  out = h.handler(event, None, d)
  assert out["headers"]["cache-control"] == "no-store"
  return out["statusCode"], (json.loads(out["body"]) if out["body"] else None)


def known(ddb, *names):
  """Users who have synced before: no user.getInfo, no new-user limits."""
  for n in names:
    ddb.rows[n] = {"username": n, "state": "done", "last_synced_at": NOW - 9000, "sync_finished_at": NOW - 8000,
                   "sync_requested_at": NOW - 9000, "chart_built_at": NOW - 7000}  # fmt: skip


# ---- create, read, list ---------------------------------------------------------------------


def test_create_makes_the_owner_a_member_and_queues_their_sync(h):
  d = deps(h)
  status, body = call(h, d, "POST", "groups", {"name": "  The   Server "})
  assert status == 201 and body == {"id": "the-server", "sync": "queued"}
  meta = d.ddb.meta("the-server")
  assert (meta["name"], meta["owner"], meta["member_count"]) == ("The Server", "alice", 1)
  assert d.ddb.members("the-server") == ["alice"]
  assert d.sqs.sent[0]["MessageGroupId"] == "alice"
  assert d.sqs.chart == [{"group": "the-server", "requested_at": NOW, "rebuild": "all"}]


def test_create_refuses_a_taken_slug_and_takes_a_chosen_one(h):
  d = deps(h)
  d.ddb.seed("the-server", "bob", ["bob"])
  assert call(h, d, "POST", "groups", {"name": "The Server"}) == (409, {"error": "taken"})
  status, body = call(h, d, "POST", "groups", {"name": "The Server", "slug": "the-server-2"})
  assert status == 201 and body["id"] == "the-server-2"
  assert d.ddb.meta("the-server")["owner"] == "bob"  # untouched


@pytest.mark.parametrize(
  ("body", "error"),
  [({}, "bad_name"), ({"name": "x" * 61}, "bad_name"), ({"name": "日本"}, "needs_slug"),
   ({"name": "ok", "slug": "../x"}, "needs_slug")],
)  # fmt: skip
def test_create_validates(h, body, error):
  status, out = call(h, deps(h), "POST", "groups", body)
  assert status == 400 and out["error"] == error


def test_get_is_public_and_counts_ready_members(h):
  d = deps(h)
  d.ddb.seed("the-server", "alice", ["alice", "bob", "carol", "dave"], name="The Server")
  known(d.ddb, "alice", "bob")
  d.ddb.rows["carol"] = {"username": "carol", "state": "syncing", "sync_started_at": NOW - 60}  # a first sync
  d.ddb.rows["dave"] = {"username": "dave", "state": "private", "sync_finished_at": NOW}
  status, body = call(h, d, "GET", "groups/the-server", user=None, ctype=None)
  assert status == 200
  assert body == {"id": "the-server", "name": "The Server", "owner": "alice",
                  "members": ["alice", "bob", "carol", "dave"], "ready": 2, "waiting": 1, "unavailable": 1,
                  "total": 4, "syncing": 1, "complete": []}  # fmt: skip
  assert call(h, d, "GET", "groups/nope", user=None)[0] == 404
  assert call(h, d, "GET", "groups/..%2Fusers", user=None)[0] == 404


def test_my_groups_lists_only_the_callers_newest_first(h):
  d = deps(h)
  d.ddb.seed("old", "alice", ["alice"], updated_at=NOW - 500)
  d.ddb.seed("new", "alice", [], updated_at=NOW - 10)  # removed themselves: still theirs
  d.ddb.seed("bobs", "bob", ["alice", "bob"])
  status, body = call(h, d, "GET", "me/groups", ctype=None)
  assert status == 200 and [g["id"] for g in body["groups"]] == ["new", "old"]
  assert call(h, d, "GET", "me/groups", user=None)[0] == 401


# ---- auth and gates ------------------------------------------------------------------------

WRITES = [
  ("POST", "groups", {"name": "x"}),
  ("PATCH", "groups/g", {"name": "y"}),
  ("DELETE", "groups/g", None),
  ("POST", "groups/g/members", {"username": "carol"}),
  ("DELETE", "groups/g/members/bob", None),
  ("POST", "groups/g/theme", {"theme": "kamp"}),  # AOTY-76
]


@pytest.mark.parametrize(("method", "path", "body"), WRITES)
def test_every_write_needs_a_session(h, method, path, body):
  assert call(h, deps(h), method, path, body, user=None) == (401, {"error": "signed_out"})


@pytest.mark.parametrize(("method", "path", "body"), WRITES[1:])
def test_another_users_writes_are_forbidden_and_change_nothing(h, method, path, body):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  before = dict(d.ddb.groups)
  assert call(h, d, method, path, body, user="mallory")[0] == 403
  assert d.ddb.groups == before and d.sqs.chart == []


@pytest.mark.parametrize(("method", "path", "body"), WRITES[1:])
def test_writes_to_a_missing_group_are_404(h, method, path, body):
  assert call(h, deps(h), method, path, body)[0] == 404


@pytest.mark.parametrize(("method", "path", "body"), WRITES)
def test_writes_are_off_unless_enabled_and_json_only(h, method, path, body):
  assert call(h, deps(h, env={"GROUP_WRITES": "false"}), method, path, body) == (
    503,
    {"error": "groups_unavailable"},
  )
  assert call(h, deps(h), method, path, body, ctype="text/plain")[0] == 415


def test_unreadable_session_keys_are_503_never_401(h):
  d = deps(h, auth={})
  assert call(h, d, "POST", "groups", {"name": "x"}) == (503, {"error": "signin_unavailable"})
  assert call(h, d, "GET", "me/groups")[0] == 503
  d.ddb.seed("g", "alice", ["alice"])
  assert call(h, d, "GET", "groups/g", user=None)[0] == 200  # public reads don't need keys


def test_a_body_that_isnt_a_json_object_is_400(h):
  d = deps(h)
  event = {"rawPath": f"{BASE}api/groups", "requestContext": {"http": {"method": "POST"}},
           "headers": {"content-type": "application/json"}, "body": "[1, 2]",
           "cookies": [f"{session.SESSION_COOKIE}={session.new_session('alice', KEY, NOW)}"]}  # fmt: skip
  assert h.handler(event, None, d)["statusCode"] == 400


# ---- members -------------------------------------------------------------------------------


def test_adding_a_new_member_checks_lastfm_and_queues_their_sync(h):
  d = deps(h, fm=FakeLastfm(name="CaRoL"))
  d.ddb.seed("g", "alice", ["alice"])
  status, body = call(h, d, "POST", "groups/g/members", {"username": " CaRoL "})
  assert status == 201 and body["member"] == "carol" and body["sync"] == "queued"
  assert body["status"]["stage"] == "queued"
  assert d.ddb.members("g") == ["alice", "carol"] and d.ddb.meta("g")["member_count"] == 2
  assert d.ddb.meta("g")["chart_requested_at"] == NOW
  assert d.lastfm.calls == 1
  assert d.ddb.rows["carol"]["display_name"] == "CaRoL"
  assert [m["MessageGroupId"] for m in d.sqs.sent] == ["carol"]
  assert d.sqs.chart == [{"group": "g", "requested_at": NOW, "rebuild": "all"}]
  assert len([k for k in d.ddb.guard if k.startswith("ip#")]) == 1  # counted against the IP's new names


def test_a_member_whose_name_starts_with_an_underscore_can_be_added(h):
  # AOTY-80: "_korps_" is a real, older Last.fm account.
  d = deps(h, fm=FakeLastfm(name="_korps_"))
  d.ddb.seed("g", "alice", ["alice"])
  status, body = call(h, d, "POST", "groups/g/members", {"username": "_korps_"})
  assert status == 201 and body["member"] == "_korps_"
  assert sorted(d.ddb.members("g")) == ["_korps_", "alice"]


def test_adding_an_existing_user_skips_lastfm_and_respects_the_cooldown(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "bob")
  d.ddb.rows["bob"]["sync_requested_at"] = NOW - 10
  status, body = call(h, d, "POST", "groups/g/members", {"username": "bob"})
  assert status == 201 and body["sync"] == "cooldown"
  assert d.lastfm.calls == 0 and d.sqs.sent == []
  assert not [k for k in d.ddb.guard if k.startswith("ip#")]  # a known user spends no IP slot


def test_adding_a_member_twice_is_200_and_changes_nothing(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  assert call(h, d, "POST", "groups/g/members", {"username": "bob"}) == (
    200,
    {"member": "bob", "added": False},
  )
  assert d.ddb.meta("g")["member_count"] == 2 and d.sqs.chart == []


def test_unknown_lastfm_user_is_404_and_not_added(h):
  d = deps(h, fm=FakeLastfm(name=None))
  d.ddb.seed("g", "alice", ["alice"])
  assert call(h, d, "POST", "groups/g/members", {"username": "nobody"})[0] == 404
  assert d.ddb.members("g") == ["alice"]


def test_the_cap_is_50_since_aoty_161():
  assert grp.MAX_MEMBERS == 50


def test_one_past_the_cap_is_refused_before_any_lastfm_call(h):
  d = deps(h)
  d.ddb.seed("g", "alice", [f"m{i:02}" for i in range(grp.MAX_MEMBERS)])
  assert call(h, d, "POST", "groups/g/members", {"username": "late"}) == (
    409, {"error": "full", "max": grp.MAX_MEMBERS}
  )  # fmt: skip
  assert d.lastfm.calls == 0 and d.ddb.guard == {}


def test_the_last_place_can_be_filled(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"] + [f"m{i:02}" for i in range(grp.MAX_MEMBERS - 2)])
  known(d.ddb, "last")
  assert call(h, d, "POST", "groups/g/members", {"username": "last"})[0] == 201
  assert len(d.ddb.members("g")) == grp.MAX_MEMBERS == d.ddb.meta("g")["member_count"]


def test_a_concurrent_add_one_short_of_the_cap_cant_push_the_count_past_it(h):
  d = deps(h)
  d.ddb.seed("g", "alice", [f"m{i:02}" for i in range(grp.MAX_MEMBERS - 1)])
  known(d.ddb, "late", "racer")

  def racer(ddb):  # another tab's add lands between our read and our transaction
    ddb.groups[(grp.pk("g"), "member#racer")] = {"pk": grp.pk("g"), "sk": "member#racer", "username": "racer"}
    ddb.groups[(grp.pk("g"), "meta")]["member_count"] = grp.MAX_MEMBERS

  d.ddb.before_transact = racer
  assert call(h, d, "POST", "groups/g/members", {"username": "late"}) == (
    409, {"error": "full", "max": grp.MAX_MEMBERS}
  )  # fmt: skip
  assert len(d.ddb.members("g")) == grp.MAX_MEMBERS and "late" not in d.ddb.members("g")


def test_a_transaction_conflict_is_retried(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "bob")
  d.ddb.conflicts = 2
  assert call(h, d, "POST", "groups/g/members", {"username": "bob"})[0] == 201
  assert len(d.ddb.transactions) == 3


def test_someone_who_blocked_adds_gets_a_neutral_refusal(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "bob", "alice")
  d.ddb.rows["bob"]["block_group_adds"] = True
  d.ddb.rows["alice"]["block_group_adds"] = True
  assert call(h, d, "POST", "groups/g/members", {"username": "bob"}) == (409, {"error": "cannot_add"})
  d.ddb.groups.pop((grp.pk("g"), "member#alice"))
  d.ddb.meta("g")["member_count"] = 0
  assert call(h, d, "POST", "groups/g/members", {"username": "alice"})[0] == 201  # their own group


@pytest.mark.parametrize(
  ("settings", "depth", "status", "error"),
  [({"pause_new_users": True}, 0, 503, "paused"), ({"max_queue_for_new": 5}, 6, 503, "busy"),
   ({"new_users_per_ip_hour": 1}, 0, 429, "too_many_new")],
)  # fmt: skip
def test_new_member_guardrails_refuse_before_writing(h, settings, depth, status, error):
  d = deps(h, sqs=FakeSQS(depth=depth), **settings)
  d.ddb.seed("g", "alice", ["alice"])
  # This IP's one new name this hour is already used.
  d.ddb.guard[api_core.ip_limit_key("1.2.3.4", NOW // 3600)] = {
    "names": {"someone"},
    "expires_at": NOW + 9000,
  }
  assert call(h, d, "POST", "groups/g/members", {"username": "carol"}) == (status, {"error": error})
  assert d.ddb.members("g") == ["alice"] and d.sqs.sent == []


# ---- group guardrails (AOTY-53) ------------------------------------------------------------


def test_pause_groups_stops_creates_and_adds_but_not_the_rest(h):
  d = deps(h, pause_groups=True)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "carol")
  assert call(h, d, "POST", "groups", {"name": "new"}) == (503, {"error": "groups_paused"})
  assert call(h, d, "POST", "groups/g/members", {"username": "carol"}) == (503, {"error": "groups_paused"})
  assert d.lastfm.calls == 0 and d.ddb.guard == {} and "new" not in d.ddb.members("new")
  assert call(h, d, "PATCH", "groups/g", {"name": "renamed"})[0] == 200
  assert call(h, d, "DELETE", "groups/renamed/members/bob")[0] == 204
  assert call(h, d, "GET", "groups/renamed", user=None)[0] == 200


def test_groups_count_as_paused_before_ssm_was_ever_read(h):
  d = deps(h, loaded=False)
  assert call(h, d, "POST", "groups", {"name": "new"}) == (503, {"error": "groups_paused"})


def test_an_owner_at_the_group_cap_cant_start_another(h):
  d = deps(h, max_groups_per_owner=2)
  d.ddb.seed("one", "alice", ["alice"])
  d.ddb.seed("bobs", "bob", ["alice", "bob"])  # in it, not owner: doesn't count
  assert call(h, d, "POST", "groups", {"name": "two"})[0] == 201
  assert call(h, d, "POST", "groups", {"name": "three"}) == (409, {"error": "too_many_groups", "max": 2})
  assert d.ddb.meta("three") is None
  assert call(h, d, "POST", "groups", {"name": "bobs two"}, user="bob")[0] == 201


def test_member_adds_per_owner_hour_are_capped_across_groups(h):
  d = deps(h, max_group_member_adds_per_hour=2)
  d.ddb.seed("a", "alice", ["alice"])
  d.ddb.seed("b", "alice", ["alice"])
  known(d.ddb, "bob", "carol", "dave")
  assert call(h, d, "POST", "groups/a/members", {"username": "bob"})[0] == 201
  assert call(h, d, "POST", "groups/b/members", {"username": "carol"})[0] == 201
  assert call(h, d, "POST", "groups/b/members", {"username": "dave"}) == (
    429, {"error": "too_many_adds", "max": 2},
  )  # fmt: skip
  assert "dave" not in d.ddb.members("b") and d.lastfm.calls == 0
  # The same name again is free (a retry, or adding bob to the other group); others have their own.
  assert call(h, d, "POST", "groups/b/members", {"username": "bob"})[0] == 201
  d.ddb.seed("c", "carol", ["carol"])
  assert call(h, d, "POST", "groups/c/members", {"username": "dave"}, user="carol")[0] == 201
  key = api_core.owner_adds_key("alice", NOW // 3600)
  assert key.startswith("adds#") and "alice" not in key and len(d.ddb.guard[key]["names"]) == 2


def test_the_add_cap_is_counted_before_any_lastfm_call(h):
  d = deps(h, max_group_member_adds_per_hour=1)
  d.ddb.seed("g", "alice", ["alice"])
  assert call(h, d, "POST", "groups/g/members", {"username": "carol"})[0] == 201  # new: one getInfo
  assert call(h, d, "POST", "groups/g/members", {"username": "erin"})[0] == 429
  assert d.lastfm.calls == 1


def test_cheap_refusals_spend_no_add_allowance(h):
  d = deps(h, max_group_member_adds_per_hour=1)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  d.ddb.seed("full", "alice", [f"m{i:02}" for i in range(grp.MAX_MEMBERS)])
  call(h, d, "POST", "groups/g/members", {"username": "bob"})  # already a member
  call(h, d, "POST", "groups/full/members", {"username": "late"})  # full
  call(h, d, "POST", "groups/g/members", {"username": "x"}, user="mallory")  # not theirs
  assert d.ddb.guard == {}


def test_pause_syncs_still_adds_an_existing_user(h):
  d = deps(h, pause_syncs=True)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "bob")
  status, body = call(h, d, "POST", "groups/g/members", {"username": "bob"})
  assert status == 201 and body["sync"] == "paused" and d.sqs.sent == []


def test_a_failed_send_keeps_the_member(h):
  d = deps(h, sqs=FakeSQS(fail=True))
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "bob")
  status, body = call(h, d, "POST", "groups/g/members", {"username": "bob"})
  assert status == 201 and body["sync"] == "not_queued"
  assert "bob" in d.ddb.members("g")


def test_a_failed_chart_poke_never_fails_the_write(h):
  d = deps(h, chart_fail=True)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "bob")
  assert call(h, d, "POST", "groups/g/members", {"username": "bob"})[0] == 201


def test_remove_is_idempotent_and_the_owner_may_leave(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  assert call(h, d, "DELETE", "groups/g/members/bob") == (204, None)
  assert d.ddb.members("g") == ["alice"] and d.ddb.meta("g")["member_count"] == 1
  assert d.sqs.chart == [{"group": "g", "requested_at": NOW, "rebuild": "all"}]
  assert call(h, d, "DELETE", "groups/g/members/bob") == (204, None)
  assert d.ddb.meta("g")["member_count"] == 1 and len(d.sqs.chart) == 1  # nothing written
  assert call(h, d, "DELETE", "groups/g/members/alice") == (204, None)
  assert d.ddb.members("g") == [] and d.ddb.meta("g")["owner"] == "alice"


# ---- opting out (AOTY-49) ------------------------------------------------------------------


def test_a_member_may_leave_anyones_group_and_its_chart_rebuilds(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob", "carol"])
  assert call(h, d, "DELETE", "groups/g/members/bob", user="bob") == (204, None)
  assert d.ddb.members("g") == ["alice", "carol"] and d.ddb.meta("g")["member_count"] == 2
  assert d.ddb.meta("g")["chart_requested_at"] == NOW and d.ddb.meta("g")["owner"] == "alice"
  assert d.sqs.chart == [{"group": "g", "requested_at": NOW, "rebuild": "all"}]
  # Again, or someone who was never in it: 204, nothing written.
  assert call(h, d, "DELETE", "groups/g/members/bob", user="bob") == (204, None)
  assert call(h, d, "DELETE", "groups/g/members/mallory", user="mallory") == (204, None)
  assert d.ddb.meta("g")["member_count"] == 2 and len(d.sqs.chart) == 1


def test_a_member_cant_remove_anyone_else(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob", "carol"])
  before = dict(d.ddb.groups)
  assert call(h, d, "DELETE", "groups/g/members/carol", user="bob") == (403, {"error": "not your group"})
  assert call(h, d, "DELETE", "groups/g/members/alice", user="bob")[0] == 403
  assert d.ddb.groups == before and d.sqs.chart == []


def test_leaving_a_missing_group_is_404(h):
  assert call(h, deps(h), "DELETE", "groups/gone/members/bob", user="bob") == (
    404,
    {"error": "no such group"},
  )


def test_a_member_named_me_is_removed_by_name_not_mistaken_for_the_caller(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "me"])
  assert call(h, d, "DELETE", "groups/g/members/me", user="bob")[0] == 403  # bob isn't "me"
  assert call(h, d, "DELETE", "groups/g/members/me")[0] == 204  # the owner removes the user "me"
  assert d.ddb.members("g") == ["alice"]


def test_memberships_list_others_groups_by_name_with_the_setting(h):
  d = deps(h)
  d.ddb.seed("zed", "bob", ["alice", "bob"], name="Zed's")
  d.ddb.seed("abc", "carol", ["alice", "carol"], name="abc club")
  d.ddb.seed("mine", "alice", ["alice"])  # their own: me/groups lists it
  d.ddb.seed("other", "bob", ["bob"])  # not a member
  d.ddb.stale_index.append({"pk": grp.pk("deleted"), "sk": "member#alice", "username": "alice"})
  status, body = call(h, d, "GET", "me/memberships", ctype=None)
  assert status == 200
  assert body == {"groups": [{"id": "abc", "name": "abc club", "owner": "carol"},
                             {"id": "zed", "name": "Zed's", "owner": "bob"}],
                  "block_group_adds": False}  # fmt: skip
  known(d.ddb, "alice")
  d.ddb.rows["alice"]["block_group_adds"] = True
  assert call(h, d, "GET", "me/memberships", ctype=None)[1]["block_group_adds"] is True
  assert call(h, d, "GET", "me/memberships", user=None)[0] == 401


def test_memberships_read_metas_in_batches_of_100_and_retry_unprocessed(h):
  d = deps(h)
  for i in range(130):
    d.ddb.seed(f"g{i:03}", "bob", ["alice"])
  d.ddb.unprocessed = 1
  body = call(h, d, "GET", "me/memberships", ctype=None)[1]
  assert len(body["groups"]) == 130 and d.ddb.group_batches == [100, 100, 30]


def test_memberships_with_none_is_empty(h):
  assert call(h, deps(h), "GET", "me/memberships", ctype=None) == (
    200,
    {"groups": [], "block_group_adds": False},
  )


def test_blocking_sets_the_flag_making_the_row_and_unblocking_removes_it(h):
  d = deps(h)
  assert call(h, d, "PUT", "me/settings", {"block_group_adds": True}) == (200, {"block_group_adds": True})
  assert d.ddb.rows["alice"] == {"username": "alice", "block_group_adds": True}
  assert call(h, d, "PUT", "me/settings", {"block_group_adds": False}) == (200, {"block_group_adds": False})
  assert d.ddb.rows["alice"] == {"username": "alice"}
  # Unblocking with no row makes none.
  assert call(h, d, "PUT", "me/settings", {"block_group_adds": False}, user="bob")[0] == 200
  assert "bob" not in d.ddb.rows


def test_a_row_made_by_blocking_still_counts_as_new_on_its_first_sync(h):
  d = deps(h, pause_new_users=True)
  call(h, d, "PUT", "me/settings", {"block_group_adds": True})
  event = {"rawPath": f"{BASE}api/users/alice/sync", "requestContext": {"http": {"method": "POST"}},
           "headers": {"content-type": "application/json"}}  # fmt: skip
  out = h.handler(event, None, d)
  assert out["statusCode"] == 503 and json.loads(out["body"]) == {"error": "paused"}


@pytest.mark.parametrize("body", [{}, {"block_group_adds": "yes"}, {"block_group_adds": 1},
                                  {"block_group_adds": True, "theme": "kamp"}])  # fmt: skip
def test_settings_take_only_a_bool(h, body):
  d = deps(h)
  assert call(h, d, "PUT", "me/settings", body) == (400, {"error": "bad_settings"})
  assert d.ddb.rows == {}


def test_settings_need_a_session_json_and_writes_on(h):
  body = {"block_group_adds": True}
  assert call(h, deps(h), "PUT", "me/settings", body, user=None) == (401, {"error": "signed_out"})
  assert call(h, deps(h), "PUT", "me/settings", body, ctype="text/plain")[0] == 415
  off = deps(h, env={"GROUP_WRITES": "false"})
  assert call(h, off, "PUT", "me/settings", body) == (503, {"error": "groups_unavailable"})
  assert call(h, deps(h, auth={}), "PUT", "me/settings", body)[0] == 503
  assert call(h, deps(h), "POST", "me/settings", body)[0] == 405


def test_with_the_block_on_every_other_owners_add_is_refused_and_their_own_groups_work(h):
  d = deps(h)
  known(d.ddb, "bob", "carol")
  call(h, d, "PUT", "me/settings", {"block_group_adds": True}, user="bob")
  d.ddb.seed("alices", "alice", ["alice"])
  d.ddb.seed("carols", "carol", ["carol"])
  for owner, slug in (("alice", "alices"), ("carol", "carols")):
    assert call(h, d, "POST", f"groups/{slug}/members", {"username": "Bob"}, user=owner) == (
      409, {"error": "cannot_add"},
    )  # fmt: skip
  assert call(h, d, "POST", "groups", {"name": "bobs"}, user="bob")[0] == 201
  assert d.ddb.members("bobs") == ["bob"]
  d.ddb.groups.pop((grp.pk("bobs"), "member#bob"))
  d.ddb.meta("bobs")["member_count"] = 0
  assert call(h, d, "POST", "groups/bobs/members", {"username": "bob"}, user="bob")[0] == 201
  assert call(h, d, "POST", "groups/bobs/members", {"username": "carol"}, user="bob")[0] == 201
  call(h, d, "PUT", "me/settings", {"block_group_adds": False}, user="bob")
  assert call(h, d, "POST", "groups/alices/members", {"username": "bob"})[0] == 201


def test_opt_out_writes_emit_their_outcome(h, capsys):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  call(h, d, "DELETE", "groups/g/members/bob", user="bob")
  call(h, d, "PUT", "me/settings", {"block_group_adds": True}, user="bob")
  lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
  assert [(line["action"], line["outcome"]) for line in lines] == [("member_remove", "left"),
                                                                    ("my_settings", "blocked")]  # fmt: skip


# ---- rename and delete ---------------------------------------------------------------------


def test_rename_moves_the_group_to_the_new_names_slug(h):
  d = deps(h)
  d.ddb.seed("test-group", "alice", ["alice", "bob"], name="Test Group", created_at=NOW - 999,
             chart_built_at=NOW - 50)  # fmt: skip
  status, body = call(h, d, "PATCH", "groups/test-group", {"name": "Best Group"})
  assert status == 200 and body == {"id": "best-group"}
  assert d.ddb.meta("test-group") is None and d.ddb.members("test-group") == []
  meta = d.ddb.meta("best-group")
  assert (meta["name"], meta["owner"], meta["member_count"], meta["created_at"]) == (
    "Best Group",
    "alice",
    2,
    NOW - 999,
  )
  assert "chart_built_at" not in meta and meta["chart_requested_at"] == NOW
  assert d.ddb.members("best-group") == ["alice", "bob"]
  assert d.sqs.chart == [
    {"group": "test-group", "deleted": True},
    {"group": "best-group", "requested_at": NOW, "rebuild": "all"},
  ]


def test_a_full_group_renames_within_dynamodbs_transaction_limit(h):
  """AOTY-161: one transaction of 2 + 2n items was 102 at 50 members, which DynamoDB refuses. The move is
  now the metas and the new members (2 + n), then the old members' deletes (n)."""
  d = deps(h)
  names = [f"m{i:02}" for i in range(grp.MAX_MEMBERS)]
  d.ddb.seed("full-house", "m00", names, name="Full House", theme="kamp", theme_set_at=NOW - 50)
  status, body = call(h, d, "PATCH", "groups/full-house", {"name": "Fuller House"}, user="m00")
  assert (status, body) == (200, {"id": "fuller-house"})
  assert d.ddb.meta("full-house") is None and d.ddb.members("full-house") == []
  assert d.ddb.members("fuller-house") == names
  meta = d.ddb.meta("fuller-house")
  assert (meta["member_count"], meta["theme"]) == (grp.MAX_MEMBERS, "kamp")
  assert [len(t) for t in d.ddb.transactions] == [2 + grp.MAX_MEMBERS, grp.MAX_MEMBERS]


def _crash_the_clean_up(ddb):
  """The rename's second transaction (the old members' deletes) fails, as a Lambda dying there would."""
  real = ddb.transact_write_items

  def transact(TransactItems):
    if all("Delete" in op for op in TransactItems) and len(ddb.transactions) >= 1:
      raise RuntimeError("the clean-up never ran")
    return real(TransactItems=TransactItems)

  ddb.transact_write_items = transact


def _renamed_with_leftovers(h):
  d = deps(h)
  names = [f"m{i:02}" for i in range(grp.MAX_MEMBERS)]
  d.ddb.seed("full-house", "m00", names, name="Full House")
  known(d.ddb, "bob", *names)
  _crash_the_clean_up(d.ddb)
  assert call(h, d, "PATCH", "groups/full-house", {"name": "Fuller House"}, user="m00") == (
    200, {"id": "fuller-house"}
  )  # fmt: skip
  assert d.ddb.meta("full-house") is None and d.ddb.members("full-house") == names  # the leftovers
  return d, names


def test_a_renames_leftover_members_are_not_a_group(h):
  """AOTY-161: if the clean-up fails, the move still stands, and the old slug's member items count for
  nothing: no group, no membership."""
  d, names = _renamed_with_leftovers(h)
  assert d.ddb.members("fuller-house") == names
  assert call(h, d, "GET", "groups/full-house", user=None)[0] == 404
  memberships = call(h, d, "GET", "me/memberships", user="m01")[1]["groups"]
  assert [g["id"] for g in memberships] == ["fuller-house"]
  assert groups_store.is_member(d, "fuller-house", "m01") is True
  assert groups_store.is_member(d, "full-house", "m01") is False  # it read the item alone before
  assert call(h, d, "POST", "groups/full-house/members", {"username": "bob"}, user="m00")[0] == 404


def test_a_create_at_a_renames_old_slug_starts_with_only_its_owner(h):
  d, _ = _renamed_with_leftovers(h)
  status, body = call(h, d, "POST", "groups", {"name": "Full House"}, user="bob")
  assert (status, body["id"]) == (201, "full-house")
  assert d.ddb.members("full-house") == ["bob"] and d.ddb.meta("full-house")["member_count"] == 1
  assert len(d.ddb.transactions[-1]) == 2 + grp.MAX_MEMBERS  # meta, owner, the 50 leftovers' deletes


def test_control_without_the_sweep_a_create_inherits_the_leftovers(h, monkeypatch):
  """Positive control for the test above: with _strays answering nothing, the new group's partition
  holds the old group's members beside its owner (member_count 1, 51 member items)."""
  d, names = _renamed_with_leftovers(h)
  monkeypatch.setattr(groups_store, "_strays", lambda deps, slug: [])
  assert call(h, d, "POST", "groups", {"name": "Full House"}, user="bob")[0] == 201
  assert d.ddb.members("full-house") == sorted(["bob", *names])


def test_a_leftover_owner_item_is_overwritten_by_the_create(h):
  d, _ = _renamed_with_leftovers(h)
  status, body = call(h, d, "POST", "groups", {"name": "Full House"}, user="m07")
  assert (status, body["id"]) == (201, "full-house")
  assert d.ddb.members("full-house") == ["m07"]


def test_a_rename_onto_a_slug_with_leftovers_sweeps_them_first(h):
  d, _ = _renamed_with_leftovers(h)
  d.ddb.seed("small", "m00", ["m00", "zed"])
  out = call(h, d, "PATCH", "groups/small", {"name": "Full House"}, user="m00")
  assert out == (200, {"id": "full-house"})
  assert d.ddb.members("full-house") == ["m00", "zed"]


def test_control_without_the_sweep_a_rename_inherits_the_leftovers(h, monkeypatch):
  """Positive control for the test above: with _sweep doing nothing, the moved group gains the leftovers."""
  d, names = _renamed_with_leftovers(h)
  d.ddb.seed("small", "m00", ["m00", "zed"])
  monkeypatch.setattr(groups_store, "_sweep", lambda deps, slug: "clean")
  assert call(h, d, "PATCH", "groups/small", {"name": "Full House"}, user="m00")[0] == 200
  assert d.ddb.members("full-house") == sorted({*names, "zed"})


def test_rename_to_the_same_slug_changes_only_the_name(h):
  d = deps(h)
  d.ddb.seed("best-group", "alice", ["alice"], name="Best Group")
  assert call(h, d, "PATCH", "groups/best-group", {"name": "best group!"}) == (200, {"id": "best-group"})
  assert d.ddb.meta("best-group")["name"] == "best group!"
  assert d.sqs.chart == [{"group": "best-group", "requested_at": NOW, "rebuild": "all"}]


def test_rename_onto_a_taken_slug_is_refused_and_moves_nothing(h):
  d = deps(h)
  d.ddb.seed("a", "alice", ["alice"])
  d.ddb.seed("b", "bob", ["bob"])
  assert call(h, d, "PATCH", "groups/a", {"name": "B"}) == (409, {"error": "taken"})
  assert d.ddb.members("a") == ["alice"] and d.ddb.meta("b")["owner"] == "bob"


def test_delete_removes_every_item_and_the_chart(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  d.ddb.seed("other", "alice", ["bob"])
  assert call(h, d, "DELETE", "groups/g") == (204, None)
  assert not [k for k in d.ddb.groups if k[0] == grp.pk("g")]
  assert d.ddb.members("other") == ["bob"]
  assert d.sqs.chart == [{"group": "g", "deleted": True}]
  assert call(h, d, "GET", "groups/g", user=None)[0] == 404


def test_delete_retries_once_when_an_add_lands_in_between(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])

  def add(ddb):
    ddb.groups[(grp.pk("g"), "member#bob")] = {"pk": grp.pk("g"), "sk": "member#bob", "username": "bob"}
    ddb.groups[(grp.pk("g"), "meta")]["member_count"] = 2

  d.ddb.before_transact = add
  assert call(h, d, "DELETE", "groups/g") == (204, None)
  assert not [k for k in d.ddb.groups if k[0] == grp.pk("g")]  # bob went too


def test_group_writes_emit_one_line_with_the_outcome(h, capsys):
  d = deps(h)
  call(h, d, "POST", "groups", {"name": "x"})
  lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
  assert [(line["action"], line["outcome"]) for line in lines] == [("group_create", "created")]


# ---- a visit's member syncs (AOTY-55, AOTY-60) ----------------------------------------------


def visit(h, d, slug="g", **kw):
  kw.setdefault("user", None)  # anyone may visit: signed out is the usual case
  return call(h, d, "POST", f"groups/{slug}/sync", {}, **kw)


def queued_names(d):
  return sorted(m["MessageGroupId"] for m in d.sqs.sent)


def test_a_visit_queues_every_member_past_their_cooldown_signed_out(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob", "carol"])
  known(d.ddb, "alice", "bob", "carol")
  d.ddb.rows["carol"]["sync_requested_at"] = NOW - 60  # visited her own page a minute ago
  status, body = visit(h, d)
  assert status == 200 and body == {"queued": 2, "members": {"cooldown": 1, "queued": 2}, "creating": False}
  assert queued_names(d) == ["alice", "bob"]
  assert d.ddb.rows["bob"]["state"] == "queued"
  assert d.ddb.meta("g")["sync_requested_at"] == NOW


def test_a_second_visit_within_the_group_cooldown_queues_nothing(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"], sync_requested_at=NOW - 3599)
  known(d.ddb, "alice")
  assert visit(h, d) == (
    200,
    {"queued": 0, "reason": "cooldown", "creating": False, "why": "cooldown", "retry_after": 1},
  )
  assert d.sqs.sent == [] and d.ddb.meta("g")["sync_requested_at"] == NOW - 3599
  d2 = deps(h, ddb=d.ddb, group_sync_cooldown_seconds=1800)  # a shorter knob: past it now
  assert visit(h, d2)[1]["queued"] == 1


def test_pause_syncs_writes_nothing(h):
  d = deps(h, pause_syncs=True)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  assert visit(h, d) == (200, {"queued": 0, "reason": "paused"})
  assert d.sqs.sent == [] and "sync_requested_at" not in d.ddb.meta("g")


def test_pause_history_refuses_a_past_window_whole_and_creates_nothing(h):  # AOTY-163
  for settings in ({"pause_history": True}, {"loaded": False}):  # a cold container counts as paused
    d = deps(h, **settings)
    d.ddb.seed("g", "alice", ["alice", "bob"])
    known(d.ddb, "alice", "bob")
    for window in ({"year": 1994}, {"year": 2020, "all": True}):
      assert call(h, d, "POST", "groups/g/sync", window, user=None) == (
        200,
        {"queued": 0, "reason": "history_paused"},
      )
    assert d.sqs.sent == [] and d.sqs.chart == []  # no member queued, no window created
    meta = d.ddb.meta("g")
    assert "last_claim_at" not in meta and "window_create_at" not in meta
    assert visit(h, d)[1]["queued"] == 2  # this year's window carries on


def test_a_members_history_limit_is_their_word_and_the_claim_is_kept(h):
  d = deps(h, max_history_years_per_hour=1)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  d.ddb.guard[f"hist#{api_core.name_tag('bob')}#{NOW // 3600}"] = {"years": {"2001"}}  # bob's hour is used
  status, body = call(h, d, "POST", "groups/g/sync", {"year": 2020}, user=None)
  assert status == 200 and body["members"] == {"history_limit": 1, "queued": 1}
  assert queued_names(d) == ["alice"]
  assert d.ddb.meta("g")["last_claim_at"] == NOW  # someone was refused, not failed: the claim stands


def test_it_works_where_group_writes_are_off_and_with_no_session_keys(h):
  d = deps(h, env={"GROUP_WRITES": "false"}, auth={})
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  assert visit(h, d)[1]["queued"] == 1


def test_a_visit_must_be_json_and_name_a_real_group(h):
  d = deps(h)
  assert call(h, d, "POST", "groups/g/sync", {}, user=None, ctype="text/plain")[0] == 415
  assert visit(h, d, slug="nope") == (404, {"error": "no such group"})
  assert visit(h, d, slug="..%2Fx")[0] == 404
  assert call(h, d, "GET", "groups/g/sync", user=None)[0] == 405


def test_unknown_private_and_blocking_members_are_left_alone(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob", "carol", "dave", "erin"])
  known(d.ddb, "alice", "bob", "carol", "dave")
  d.ddb.rows["bob"]["state"] = "not_found"
  d.ddb.rows["carol"]["state"] = "private"
  d.ddb.rows["dave"]["block_group_adds"] = True
  status, body = visit(h, d)  # erin has no row yet (her add's send failed): queued as new
  assert body["members"] == {"blocked": 1, "not_found": 1, "private": 1, "queued": 2}
  assert queued_names(d) == ["alice", "erin"]


def test_members_all_in_their_own_cooldown_still_claim_the_group(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  for n in ("alice", "bob"):
    d.ddb.rows[n]["sync_requested_at"] = NOW - 10
  assert visit(h, d) == (200, {"queued": 0, "members": {"cooldown": 2}, "creating": False})
  assert d.ddb.meta("g")["sync_requested_at"] == NOW


def test_a_visit_whose_sends_all_failed_gives_the_claim_back(h):
  d = deps(h, sqs=FakeSQS(fail=True))
  d.ddb.seed("g", "alice", ["alice", "bob"], sync_requested_at=NOW - 7200)
  known(d.ddb, "alice", "bob")
  assert visit(h, d)[1] == {"queued": 0, "members": {"not_queued": 2}, "creating": False}
  assert d.ddb.meta("g")["sync_requested_at"] == NOW - 7200
  assert d.ddb.rows["alice"]["sync_requested_at"] == NOW - 9000  # each member's mark undone too


def test_the_release_never_undoes_a_later_visits_claim(h):
  d = deps(h)
  # another visit, a moment later
  d.ddb.seed("g", "alice", ["alice"], sync_requested_at=NOW + 5, last_claim_at=NOW + 5)
  previous = {"field": "sync_requested_at", "at": NOW - 7200, "claims": "", "last": 0}
  assert not groups_store.release_sync(d, "g", NOW, previous)
  assert d.ddb.meta("g")["sync_requested_at"] == NOW + 5


def test_a_partial_failure_keeps_the_claim(h):
  class FlakySQS(FakeSQS):
    def send_message(self, **kw):
      if kw["MessageGroupId"] == "bob":
        raise RuntimeError("SQS blip")
      super().send_message(**kw)

  d = deps(h, sqs=FlakySQS())
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  assert visit(h, d)[1] == {"queued": 1, "members": {"not_queued": 1, "queued": 1}, "creating": False}
  assert d.ddb.meta("g")["sync_requested_at"] == NOW


def test_one_members_error_doesnt_stop_the_rest(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  real = d.ddb.update_item

  def update_item(TableName, Key, *a, **kw):
    if TableName == "users" and Key["username"]["S"] == "alice":
      raise RuntimeError("throttled")
    return real(TableName, Key, *a, **kw)

  d.ddb.update_item = update_item
  assert visit(h, d)[1] == {"queued": 1, "members": {"queued": 1, "unavailable": 1}, "creating": False}


def test_a_full_group_visit_stays_lean(h):
  """MAX_MEMBERS (50) in one request: one batch read of the rows, no per-member re-read or status."""
  d = deps(h)
  names = [f"m{i:02d}" for i in range(grp.MAX_MEMBERS)]
  d.ddb.seed("g", "m00", names)
  known(d.ddb, *names)
  reads = []
  real = d.ddb.get_item

  def get_item(TableName, Key, **kw):
    reads.append(TableName)
    return real(TableName, Key, **kw)

  d.ddb.get_item = get_item
  assert visit(h, d)[1]["queued"] == grp.MAX_MEMBERS
  assert "users" not in reads


def test_a_visit_emits_one_line_with_the_count(h, capsys):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  visit(h, d)
  lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
  assert [(x["action"], x["outcome"], x["queued"]) for x in lines] == [("group_sync", "synced", 1)]
  assert "SyncRequests" not in lines[0]
  # AOTY-174: how many were deferred, the CPU the request used and the memory it had, plain fields, so
  # cpu_s / seconds against memory_mb / 1769 tells "short of CPU" from "waiting on the network".
  assert lines[0]["deferred"] == 0
  assert isinstance(lines[0]["cpu_s"], float) and 0 <= lines[0]["cpu_s"] < 5
  assert "memory_mb" in lines[0]


def test_the_visit_line_reads_the_memory_from_the_context_else_the_environment(h, capsys, monkeypatch):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  event = {"rawPath": f"{BASE}api/groups/g/sync", "requestContext": {"http": {"method": "POST"}},
           "headers": {"content-type": "application/json"}, "body": "{}"}  # fmt: skip

  class Context:
    memory_limit_in_mb = "256"  # the Python runtime gives a string

  h.handler(event, Context(), d)
  monkeypatch.setenv("AWS_LAMBDA_FUNCTION_MEMORY_SIZE", "512")
  h.handler(event, None, deps(h, ddb=d.ddb))
  lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
  assert [x["memory_mb"] for x in lines] == [256, 512]


# ---- a visit's members side by side (AOTY-174) -------------------------------------------------


class SlowSQS(FakeSQS):
  """Each sync send waits on hook() first, outside FakeSQS's lock, so threads really overlap."""

  def __init__(self, hook, **kw):
    super().__init__(**kw)
    self.hook = hook

  def send_message(self, **kw):
    if kw.get("QueueUrl") != ENV["CHART_QUEUE_URL"]:
      self.hook(kw)
    super().send_message(**kw)


def test_a_visit_syncs_members_side_by_side(h):
  """Positive control: two members' sends must meet at a barrier. One member at a time (main before
  AOTY-174), the first waits out the barrier's timeout and breaks it, so both sends raise and
  _request_year's `except Exception` answers queue_unavailable: {"not_queued": 2}."""
  barrier = threading.Barrier(2, timeout=2)
  d = deps(h, sqs=SlowSQS(lambda kw: barrier.wait()))
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  assert visit(h, d)[1]["members"] == {"queued": 2}
  assert queued_names(d) == ["alice", "bob"]


def test_a_full_since_release_visit_fits_the_budget(h, monkeypatch):
  """Positive control: 50 members x 2 years (2025/all, NOW being 2026-11-23) at 20 ms a send is 2.0 s one
  after another, past a 1.2 s budget (main defers ~20); four at a time it's ~0.5 s and nobody waits."""
  monkeypatch.setattr(h, "GROUP_VISIT_BUDGET_S", 1.2)
  d = deps(h, sqs=SlowSQS(lambda kw: time.sleep(0.02)))
  names = [f"m{i:02d}" for i in range(grp.MAX_MEMBERS)]
  d.ddb.seed("g", "m00", names)
  known(d.ddb, *names)
  started = time.monotonic()
  status, body = _visit_window(h, d, 2025, True)
  seconds = time.monotonic() - started
  assert status == 200 and body["queued"] == grp.MAX_MEMBERS
  assert body["members"] == {"queued": grp.MAX_MEMBERS}  # no deferred
  assert len(d.sqs.sent) == 2 * grp.MAX_MEMBERS
  assert seconds < 1.2


def test_a_visit_runs_exactly_GROUP_VISIT_WORKERS_at_once(h):
  """At most 4 members in flight (FIFO's 300 sends a second per queue), and all 4 really run at once: a
  shrunk pool can't hide behind the budget's margin. Positive control: main runs one (max 1)."""
  lock, inflight, peak = threading.Lock(), [0], [0]

  def hook(kw):
    with lock:
      inflight[0] += 1
      peak[0] = max(peak[0], inflight[0])
    time.sleep(0.05)
    with lock:
      inflight[0] -= 1

  d = deps(h, sqs=SlowSQS(hook))
  names = [f"m{i:02d}" for i in range(12)]
  d.ddb.seed("g", "m00", names)
  known(d.ddb, *names)
  assert visit(h, d)[1]["queued"] == 12
  assert peak[0] == 4
  assert h.GROUP_VISIT_WORKERS == 4


def test_each_members_years_keep_their_queue_order(h):
  """Regression guard: per member and queue, the years go in listening_years order (default year first,
  then newest first), so each FIFO group syncs them in order, however the members interleave."""
  history = "q/sync-history"
  d = deps(h, sqs=SlowSQS(lambda kw: time.sleep(0.001)), env={"SYNC_HISTORY_QUEUE_URL": history})
  names = [f"m{i:02d}" for i in range(8)]
  d.ddb.seed("g", "m00", names)
  known(d.ddb, *names)
  d.ddb.rows["m03"]["registered_year"] = 2022
  assert _visit_window(h, d, 2018, True)[1]["queued"] == 8
  by = {}
  for m in d.sqs.sent:
    by.setdefault((m["MessageGroupId"], m["QueueUrl"]), []).append(json.loads(m["MessageBody"])["year"])
  for name in names:
    assert by[(name, ENV["SYNC_QUEUE_URL"])] == [2026]
    floor = 2022 if name == "m03" else 2018
    assert by[(name, history)] == list(range(2025, floor - 1, -1))


def test_past_the_budget_the_rest_defer_and_skips_still_skip(h, monkeypatch):
  """Guard, not a positive control (passes on main too): who is skipped doesn't change, skipped members
  take no slot, and past the budget nobody else starts."""
  monkeypatch.setattr(h, "GROUP_VISIT_BUDGET_S", -1)
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob", "carol", "dave", "erin"])
  known(d.ddb, "alice", "bob", "carol", "dave", "erin")
  d.ddb.rows["bob"]["state"] = "not_found"
  d.ddb.rows["carol"]["state"] = "private"
  d.ddb.rows["dave"]["block_group_adds"] = True
  status, body = visit(h, d)
  assert body["members"] == {"blocked": 1, "deferred": 2, "not_found": 1, "private": 1}
  assert d.sqs.sent == []


def test_rename_leaves_the_build_read_stamp_behind(h):
  d = deps(h)
  d.ddb.seed("a", "alice", ["alice"], chart_read_at=NOW * 1000, sync_requested_at=NOW - 10)
  assert call(h, d, "PATCH", "groups/a", {"name": "B"}) == (200, {"id": "b"})
  meta = d.ddb.meta("b")
  assert "chart_read_at" not in meta and meta["sync_requested_at"] == NOW - 10


# ---- sign out everywhere (AOTY-57) ----------------------------------------------------------


def raw(h, d, method, path, cookie=None, body=None, query=None, ctype="application/json"):
  """call() with a given session cookie (or none), returning the whole response."""
  event = {"rawPath": f"{BASE}api/{path}", "requestContext": {"http": {"method": method, "sourceIp": "1.2.3.4"}},
           "headers": {"content-type": ctype} if ctype else {}}  # fmt: skip
  if cookie:
    event["cookies"] = [f"{session.SESSION_COOKIE}={cookie}"]
  if body is not None:
    event["body"] = json.dumps(body)
  if query:
    event["queryStringParameters"] = query
  return h.handler(event, None, d)


def everywhere(h, d, cookie, **kw):
  return raw(h, d, "POST", "auth/signout", cookie, query={"everywhere": "1"}, **kw)


def cleared(out):
  return any(c.startswith(f"{session.SESSION_COOKIE}=;") for c in out.get("cookies", []))


def cutoff(d, user="alice"):
  return (d.ddb.groups.get((grp.session_pk(user), "meta")) or {}).get("revoked_at")


def group_with_members(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob", "carol")
  return d


@pytest.mark.parametrize(("method", "path", "body"), [*WRITES, ("GET", "me/groups", None)])
def test_after_sign_out_everywhere_a_copied_cookie_is_401_on_every_write(h, method, path, body):
  d = group_with_members(h)
  copied = session.new_session("alice", KEY, NOW - 3600)
  out = everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  assert out["statusCode"] == 200 and json.loads(out["body"]) == {"signed_out": True, "everywhere": True}
  assert cleared(out) and cutoff(d) == NOW
  before = dict(d.ddb.groups)
  out = raw(h, d, method, path, copied, body, ctype=None if method == "GET" else "application/json")
  assert out["statusCode"] == 401 and json.loads(out["body"]) == {"error": "signed_out"}
  assert d.ddb.groups == before and d.sqs.chart == []


def test_a_revoked_cookie_reads_as_signed_out_on_me_and_is_cleared(h):
  d = group_with_members(h)
  copied = session.new_session("alice", KEY, NOW - 3600)
  assert raw(h, d, "GET", "me", copied, ctype=None)["statusCode"] == 200
  everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  out = raw(h, d, "GET", "me", copied, ctype=None)
  assert out["statusCode"] == 401 and cleared(out)


def test_signing_in_again_after_the_revoke_works(h):
  d = group_with_members(h)
  everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  d.clock = lambda: NOW + 30
  fresh = session.new_session("alice", KEY, NOW + 20)
  assert raw(h, d, "GET", "me", fresh, ctype=None)["statusCode"] == 200
  assert raw(h, d, "PATCH", "groups/g", fresh, {"name": "renamed"})["statusCode"] == 200


def test_revoking_one_user_leaves_everyone_else_signed_in(h):
  d = group_with_members(h)
  d.ddb.seed("b", "bob", ["bob"])
  everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  bob = session.new_session("bob", KEY, NOW - 3600)
  assert raw(h, d, "PATCH", "groups/b", bob, {"name": "bobs"})["statusCode"] == 200


def test_a_plain_sign_out_revokes_nothing(h):
  d = group_with_members(h)
  copied = session.new_session("alice", KEY, NOW - 3600)
  out = raw(h, d, "POST", "auth/signout", copied)
  assert out["statusCode"] == 200 and json.loads(out["body"]) == {"signed_out": True} and cleared(out)
  assert cutoff(d) is None
  assert raw(h, d, "PATCH", "groups/g", copied, {"name": "still mine"})["statusCode"] == 200


def test_a_revoked_cookie_cant_move_the_cutoff_again(h):
  d = group_with_members(h)
  copied = session.new_session("alice", KEY, NOW - 3600)
  everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  d.clock = lambda: NOW + 500
  out = everywhere(h, d, copied)
  assert out["statusCode"] == 401 and cutoff(d) == NOW


def test_sign_out_everywhere_needs_a_session_and_json(h):
  d = group_with_members(h)
  out = everywhere(h, d, None)
  assert out["statusCode"] == 401 and cutoff(d) is None
  out = everywhere(h, d, session.new_session("alice", KEY, NOW - 60), ctype="text/plain")
  assert out["statusCode"] == 415 and cutoff(d) is None and "cookies" not in out


def test_the_cutoff_only_moves_forward(h):
  d = group_with_members(h)
  d.ddb.groups[(grp.session_pk("alice"), "meta")] = {
    "pk": grp.session_pk("alice"),
    "sk": "meta",
    "revoked_at": NOW + 100,
  }
  out = everywhere(h, d, session.new_session("alice", KEY, NOW + 200))  # signed in after that cutoff
  assert out["statusCode"] == 200 and cutoff(d) == NOW + 100


def test_a_cutoff_that_isnt_a_number_fails_closed(h):
  d = group_with_members(h)
  d.ddb.groups[(grp.session_pk("alice"), "meta")] = {
    "pk": grp.session_pk("alice"),
    "sk": "meta",
    "revoked_at": "soon",
  }
  assert (
    raw(h, d, "PATCH", "groups/g", session.new_session("alice", KEY, NOW), {"name": "x"})["statusCode"] == 401
  )


def test_writes_read_the_cutoff_strongly_and_me_doesnt(h):
  d = group_with_members(h)
  reads, get = [], d.ddb.get_item

  def spy(TableName, Key, **kw):
    if TableName == "groups" and Key["pk"]["S"].startswith("session#"):
      reads.append(kw.get("ConsistentRead"))
    return get(TableName, Key, **kw)

  d.ddb.get_item = spy
  cookie = session.new_session("alice", KEY, NOW)
  raw(h, d, "GET", "me", cookie, ctype=None)
  raw(h, d, "PATCH", "groups/g", cookie, {"name": "y"})
  assert reads == [False, True]


def test_an_unreadable_cutoff_is_503_never_401_and_keeps_the_cookie(h):
  d = group_with_members(h)
  get = d.ddb.get_item

  def broken(TableName, Key, **kw):
    if TableName == "groups" and Key["pk"]["S"].startswith("session#"):
      raise RuntimeError("DynamoDB down")
    return get(TableName, Key, **kw)

  d.ddb.get_item = broken
  cookie = session.new_session("alice", KEY, NOW)
  for method, path, body in [
    ("GET", "me", None),
    ("PATCH", "groups/g", {"name": "y"}),
    ("GET", "me/groups", None),
  ]:
    out = raw(h, d, method, path, cookie, body, ctype="application/json" if body else None)
    assert out["statusCode"] == 503 and json.loads(out["body"]) == {"error": "signin_unavailable"}
    assert not cleared(out)
  out = everywhere(h, d, cookie)
  assert out["statusCode"] == 503 and not cleared(out)
  assert raw(h, d, "GET", "groups/g", ctype=None)["statusCode"] == 200  # public reads don't look


def test_a_failed_revoke_is_503_and_keeps_the_cookie(h):
  d = group_with_members(h)
  update = d.ddb.update_item

  def broken(TableName, Key, *a, **kw):
    if TableName == "groups" and Key["pk"]["S"].startswith("session#"):
      raise RuntimeError("DynamoDB down")
    return update(TableName, Key, *a, **kw)

  d.ddb.update_item = broken
  out = everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  assert out["statusCode"] == 503 and not cleared(out) and cutoff(d) is None
  out = everywhere(h, deps(h, auth={}), session.new_session("alice", KEY, NOW - 60))
  assert out["statusCode"] == 503 and not cleared(out)


def test_revocation_items_stay_out_of_the_gsis(h):
  d = group_with_members(h)
  everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  item = d.ddb.groups[(grp.session_pk("alice"), "meta")]
  assert set(item) == {"pk", "sk", "revoked_at"}


def test_revoked_requests_are_named_in_the_metric_line(h, capsys):
  d = group_with_members(h)
  copied = session.new_session("alice", KEY, NOW - 3600)
  everywhere(h, d, session.new_session("alice", KEY, NOW - 60))
  capsys.readouterr()
  raw(h, d, "GET", "me", copied, ctype=None)
  raw(h, d, "PATCH", "groups/g", copied, {"name": "y"})
  lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
  assert [x.get("auth") or x.get("outcome") for x in lines] == ["revoked", "revoked"]


# ---- group themes (AOTY-76) -----------------------------------------------------------------


def test_the_owner_sets_the_groups_theme_and_its_chart_is_restyled(h):
  d = group_with_members(h)
  assert api_core.route("POST", f"{BASE}api/groups/g/theme", BASE) == ("group_theme", "g")
  assert api_core.route("GET", f"{BASE}api/groups/g/theme", BASE) == ("method", None)
  assert call(h, d, "POST", "groups/g/theme", {"theme": "gabbie"}) == (200, {"theme": "gabbie"})
  assert (d.ddb.meta("g")["theme"], d.ddb.meta("g")["theme_set_at"]) == ("gabbie", NOW)
  assert d.sqs.chart == [{"group": "g", "restyle": True}]
  status, body = call(h, d, "GET", "groups/g", user=None, ctype=None)
  assert status == 200 and body["theme"] == "gabbie"


def test_only_the_owner_sets_a_groups_theme_even_a_member_cannot(h):
  d = group_with_members(h)  # alice owns g; bob is a member
  assert call(h, d, "POST", "groups/g/theme", {"theme": "kamp"}, user="bob") == (
    403,
    {"error": "not your group"},
  )
  assert call(h, d, "POST", "groups/nope/theme", {"theme": "kamp"}) == (404, {"error": "no such group"})
  assert "theme" not in d.ddb.meta("g") and d.sqs.chart == []


def test_unknown_group_themes_are_refused(h):
  d = group_with_members(h)
  status, body = call(h, d, "POST", "groups/g/theme", {"theme": "</style>"})
  assert status == 400 and body["error"] == "unknown_theme"
  assert "theme" not in d.ddb.meta("g")


def test_group_get_carries_only_a_valid_non_default_theme(h):
  d = group_with_members(h)
  for stored, shown in (("kamp", "kamp"), ("poster", None), ("junk", None)):
    d.ddb.meta("g")["theme"] = stored
    _, body = call(h, d, "GET", "groups/g", user=None, ctype=None)
    assert body.get("theme") == shown, stored


def test_a_rename_carries_the_theme_to_the_new_slug(h):
  d = group_with_members(h)
  call(h, d, "POST", "groups/g/theme", {"theme": "mint-royale"})
  status, body = call(h, d, "PATCH", "groups/g", {"name": "The Crew"})
  assert status == 200 and body["id"] == "the-crew"
  assert d.ddb.meta("the-crew")["theme"] == "mint-royale"


def test_a_theme_saved_while_a_rename_runs_is_not_lost(h):
  d = group_with_members(h)
  d.ddb.meta("g").update(theme="kamp", theme_set_at=NOW - 50)

  def save_theme_meanwhile(ddb):  # lands between the rename's read and its transaction
    ddb.meta("g").update(theme="gabbie", theme_set_at=NOW)

  d.ddb.before_transact = save_theme_meanwhile
  status, body = call(h, d, "PATCH", "groups/g", {"name": "The Crew"})
  assert status == 200 and body["id"] == "the-crew"
  assert d.ddb.meta("the-crew")["theme"] == "gabbie"  # the retry read the newer theme


# ---- group visits for any year and window (AOTY-122) -------------------------------------------


def _visit_window(h, d, year, all_=False, slug="g"):
  return call(h, d, "POST", f"groups/{slug}/sync", {"year": year, "all": all_}, user=None)


def test_a_group_visit_syncs_each_members_window_years_with_the_groups_window(h):
  """2020 since release: each member's 2020..now (never before registration), the default year
  first, each message carrying the group's window as origin "group" (no user chart is made)."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  d.ddb.rows["bob"]["registered_year"] = 2024
  status, body = _visit_window(h, d, 2020, True)
  assert status == 200 and body["queued"] == 2
  sent = {}
  for m in d.sqs.sent:
    msg = json.loads(m["MessageBody"])
    assert msg["chart"] == {"year": 2020, "all": True, "origin": "group"}
    sent.setdefault(m["MessageGroupId"], []).append(msg["year"])
  assert sent["alice"] == [2026, 2025, 2024, 2023, 2022, 2021, 2020]
  assert sent["bob"] == [2026, 2025, 2024]  # registered in 2024
  assert all("-g2020a-" in m["MessageDeduplicationId"] for m in d.sqs.sent)
  assert d.ddb.meta("g")["sync_requested_at_2020a"] == NOW
  assert d.ddb.meta("g")["last_claim_at"] == NOW


def test_a_group_claims_three_windows_an_hour(h):
  """User decision 2026-12-18: at most 3 windows an hour. The 20 minutes between claims (AOTY-122) no
  longer holds a window that has members to sync (AOTY-158); the hourly cap and each window's own
  cooldown do, and a refusal says which and for how long."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  clock = {"t": NOW}
  d.clock = lambda: clock["t"]

  def at(offset, year, all_=False):
    clock["t"] = NOW + offset
    return _visit_window(h, d, year, all_)[1]

  assert at(0, 2026)["queued"] == 1
  assert at(60, 2020)["queued"] == 1  # alice's 2020 has never synced: not held for the spacing
  assert at(120, 2019, True)["queued"] == 1
  refused = at(180, 2018)  # a fourth window inside the hour
  assert refused["queued"] == 0 and refused["reason"] == "cooldown" and refused["creating"] is True
  assert (refused["why"], refused["retry_after"]) == ("hourly", 3420)  # the first claim leaves at NOW + 3600
  assert at(3601, 2018)["queued"] == 1  # the first claim has left the hour
  again = at(4801, 2018)  # this window's own cooldown
  assert (again["queued"], again["why"], again["retry_after"]) == (0, "cooldown", 2400)
  assert at(4801 + 3600, 2018)["queued"] == 1


def test_a_window_with_everyone_ready_still_waits_out_the_spacing(h):
  """The spacing holds a window with nothing to sync: nobody is stranded, so the claim is kept for one
  that is (AOTY-158). The refusal says when it's over."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  d.ddb.rows["alice"] |= {"state_2025": "done", "last_synced_at_2025": NOW - 50, "sync_finished_at_2025": NOW - 40,
                          "chart_built_at_2025": NOW - 30}  # fmt: skip
  clock = {"t": NOW}
  d.clock = lambda: clock["t"]
  assert _visit_window(h, d, 2026)[1]["queued"] == 1
  clock["t"] = NOW + 60
  out = _visit_window(h, d, 2025)[1]
  assert (out["queued"], out["why"], out["retry_after"]) == (0, "spacing", 1140)
  clock["t"] = NOW + 1200
  assert _visit_window(h, d, 2025)[1]["queued"] == 1


def test_claim_refusal_is_pure_and_reads_the_last_hour():
  meta = {"claims": f"{NOW - 4000},{NOW - 3000},{NOW - 2000}", "last_claim_at": NOW - 2000}
  assert grp.recent_claims(meta, NOW) == [NOW - 3000, NOW - 2000]
  assert grp.claim_refusal(meta, "sync_requested_at_2020", NOW, 3600) is None
  assert grp.claim_refusal({**meta, "claims": meta["claims"] + f",{NOW - 1500}"}, "x", NOW, 3600) == "hourly"
  assert grp.claim_refusal({"last_claim_at": NOW - 100}, "x", NOW, 3600) == "spacing"
  assert grp.claim_refusal({"sync_requested_at": NOW - 100}, "sync_requested_at", NOW, 3600) == "cooldown"
  assert (
    grp.claim_field(2026, False) == "sync_requested_at"
    and grp.claim_field(2026, True) == "sync_requested_at_2026a"
  )


def test_claim_wait_is_when_every_refusing_rule_has_passed():
  assert grp.claim_wait({}, "x", NOW, 3600) is None
  assert grp.claim_wait({"last_claim_at": NOW - 100}, "x", NOW, 3600) == ("spacing", 1100)
  # the window's own cooldown outlasts the spacing: the page must not come back for the spacing alone
  both = {"x": NOW - 100, "last_claim_at": NOW - 100}
  assert grp.claim_wait(both, "x", NOW, 3600) == ("cooldown", 3500)
  # three claims in the hour: the allowance is back when the *first* has left it, not the last
  full = {"claims": f"{NOW - 3000},{NOW - 2000},{NOW - 1500}", "last_claim_at": NOW - 1500}
  assert grp.claim_wait(full, "x", NOW, 3600) == ("hourly", 600)
  # more claims than the cap (a lowered cap, an old meta): wait for enough of them to leave
  more = {"claims": f"{NOW - 3300},{NOW - 3000},{NOW - 2000},{NOW - 1500}", "last_claim_at": NOW - 1500}
  assert grp.claim_wait(more, "x", NOW, 3600) == ("hourly", 3600 - 3000)
  # spacing waived: only the other rules count
  fresh = {"claims": f"{NOW - 60}", "last_claim_at": NOW - 60}
  assert grp.claim_wait(fresh, "x", NOW, 3600, waive_spacing=True) is None
  assert grp.claim_wait({**full, "last_claim_at": NOW - 5}, "x", NOW, 3600, waive_spacing=True) == (
    "hourly",
    600,
  )
  assert grp.claim_wait({"x": NOW - 3600, "last_claim_at": NOW - 1}, "x", NOW, 3600)[1] >= 1


def test_a_racing_visit_loses_the_claim_as_a_cooldown(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  meta, _ = groups_store.load(d, "g")
  assert groups_store.claim_sync(d, "g", meta, NOW, 3600, 2026, False)[0]
  # a second visit that read the meta before the first one's write
  assert groups_store.claim_sync(d, "g", meta, NOW + 1500, 3600, 2020, False) == (False, "cooldown")


def test_a_group_visit_names_a_valid_year(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  assert _visit_window(h, d, 1700)[0] == 400
  assert _visit_window(h, d, "x")[0] == 400


def test_the_group_status_reports_the_window_asked_for(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  d.ddb.rows["alice"] |= {
    "state_2020": "done",
    "last_synced_at_2020": NOW - 50,
    "sync_finished_at_2020": NOW - 40,
  }
  out = call(h, d, "GET", "groups/g?year=2020", user=None)
  assert out[0] == 200 and out[1]["ready"] == 1 and out[1]["total"] == 2
  assert call(h, d, "GET", "groups/g", user=None)[1]["ready"] == 2  # the default year
  assert call(h, d, "GET", "groups/g?year=1700", user=None)[0] == 400


def test_delete_and_move_tell_the_chart_builder_every_charts_window(h):
  d = deps(h)
  charts = json.dumps(
    [{"year": 2019, "all": True, "built_at": 1, "read_at": 2}, {"year": 2026, "all": False}]
  )
  d.ddb.seed("g", "alice", ["alice"], charts=charts)
  assert call(h, d, "PATCH", "groups/g", {"name": "Best Group"})[0] == 200
  assert d.sqs.chart[0] == {"group": "g", "deleted": True,
                             "charts": [{"year": 2019, "all": True}, {"year": 2026, "all": False}]}  # fmt: skip
  # the moved meta keeps the list, its stamps cleared, so the new slug rebuilds every year
  assert json.loads(d.ddb.meta("best-group")["charts"]) == [
    {"year": 2019, "all": True},
    {"year": 2026, "all": False},
  ]
  assert d.sqs.chart[1] == {"group": "best-group", "requested_at": NOW, "rebuild": "all"}


# ---- a visit creates a window the group has no chart for (AOTY-136) ------------------------------


def _creates(d):
  return [e for e in d.sqs.chart if e.get("create")]


def test_a_visit_to_a_new_window_asks_the_builder_to_create_it(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  status, body = _visit_window(h, d, 2025)
  assert status == 200 and body["creating"] is True
  assert _creates(d) == [
    {"group": "g", "chart": {"year": 2025, "all": False}, "create": True}
  ]  # no requested_at


def test_a_visit_refused_by_the_claims_still_creates_its_window(h):
  """A window the group has no chart for is created whatever the claim says (AOTY-136): here the
  hourly cap has refused its syncs."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  clock = {"t": NOW}
  d.clock = lambda: clock["t"]
  for offset, year in ((0, 2026), (61, 2020), (122, 2019)):
    clock["t"] = NOW + offset
    assert _visit_window(h, d, year)[1]["queued"] == 1
  clock["t"] = NOW + 183
  out = _visit_window(h, d, 2025)[1]
  assert (out["queued"], out["creating"], out["why"]) == (0, True, "hourly")
  assert _creates(d)[-1]["chart"] == {"year": 2025, "all": False}


def test_the_stranded_window_of_2026_12_22_queues_its_members(h):
  """The incident: the group claimed 1989 (listened), and five minutes later its visitor picked
  1989 since release. Most members' other years had never synced, so the spacing refused the visit and
  nothing was queued: "14 of 22 still loading" for good."""
  # no registered_year known: AOTY-163's hourly limit counts 2002..2025 (24 years), inside the default 30
  d = deps(h, max_history_years_per_hour=30)
  names = [f"m{i:02d}" for i in range(6)]
  d.ddb.seed("g", names[0], names)
  known(d.ddb, *names)
  for n in names[:2]:  # registered in 2026: their one year is in already
    d.ddb.rows[n]["registered_year"] = 2026
  clock = {"t": NOW}
  d.clock = lambda: clock["t"]
  assert _visit_window(h, d, 1989)[1]["queued"] == 6
  d.sqs.sent.clear()
  clock["t"] = NOW + 300
  # the positive control: the rule as it was (spacing, nothing waived) refuses this very visit
  field = grp.claim_field(1989, True)
  assert grp.claim_refusal(d.ddb.meta("g"), field, NOW + 300, 3600) == "spacing"
  out = _visit_window(h, d, 1989, True)[1]
  assert out["queued"] == 6
  years = {}
  for m in d.sqs.sent:
    body = json.loads(m["MessageBody"])
    years.setdefault(body["username"], []).append(body["year"])
  assert all(years[n] == [2026] for n in names[:2])
  # 1989 is already queued by the first visit: the other 37 years are what was stranded
  assert all(years[n][0] == 2026 and min(years[n]) == 1990 and len(years[n]) == 37 for n in names[2:])
  assert d.ddb.meta("g")["sync_requested_at_1989a"] == NOW + 300
  # ... and the page's own count sees them syncing, so it keeps looking
  info = call(h, d, "GET", "groups/g?year=1989&all=1", user=None)[1]
  assert info["syncing"] == 6 and info["ready"] < info["total"]


def test_an_indexed_window_or_the_default_one_is_never_created(h):
  d = deps(h)
  charts = json.dumps([{"year": 2025, "all": False, "built_at": 1, "read_at": 2}])
  d.ddb.seed("g", "alice", ["alice"], charts=charts)
  known(d.ddb, "alice")
  assert _visit_window(h, d, 2025)[1]["creating"] is False
  assert _visit_window(h, d, 2026)[1]["creating"] is False
  assert _creates(d) == []


def test_creates_are_one_a_minute_per_group(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  clock = {"t": NOW}
  d.clock = lambda: clock["t"]
  assert _visit_window(h, d, 2025)[1]["creating"] is True
  clock["t"] = NOW + 30
  assert _visit_window(h, d, 2024)[1]["creating"] is False  # within the minute
  clock["t"] = NOW + grp.CREATE_SPACING_S
  assert _visit_window(h, d, 2024)[1]["creating"] is True
  assert [e["chart"]["year"] for e in _creates(d)] == [2025, 2024]


def test_the_current_years_since_release_is_its_listened_window(h):
  """It never takes a claim or a create of its own (the builder treats it as the listened chart)."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  out = _visit_window(h, d, 2026, True)[1]
  assert out["creating"] is False and _creates(d) == []
  assert "sync_requested_at_2026a" not in d.ddb.groups[("group#g", "meta")]


def test_a_failed_create_ask_says_so_and_the_visit_carries_on(h):
  d = deps(h, chart_fail=True)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  status, body = _visit_window(h, d, 2025)
  assert status == 200 and body["creating"] is False and body["queued"] == 1


def test_a_paused_visit_creates_nothing(h):
  d = deps(h, pause_syncs=True)
  d.ddb.seed("g", "alice", ["alice"])
  assert _visit_window(h, d, 2025)[1] == {"queued": 0, "reason": "paused"}
  assert _creates(d) == []


def test_chart_windows_reads_the_metas_index():
  assert grp.chart_windows({"charts": '[{"year": 2020, "all": true, "read_at": 5}]'}) == {
    (2020, True): {"read_at": 5}
  }
  assert grp.chart_windows({}) == {} and grp.chart_windows({"charts": "not json"}) == {}
  assert grp.chart_windows({"charts": '{"year": 1}'}) == {}


# ---- the group status reads the window's own years (AOTY-137) ------------------------------------


def _done(row, *years):
  for y in years:
    row |= {f"state_{y}": "done", f"last_synced_at_{y}": NOW - 50, f"sync_finished_at_{y}": NOW - 40}


def test_a_since_release_status_reads_each_members_years_from_their_registration(h):
  """2020/all reads 2020..2026, but a member registered in 2023 is judged on 2023..2026 alone: the
  read must carry registered_year, and every year's fields."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  d.ddb.rows["bob"]["registered_year"] = 2023
  _done(d.ddb.rows["bob"], 2023, 2024, 2025)  # 2026 is the unsuffixed fields known() set
  _done(d.ddb.rows["alice"], 2021, 2022, 2023, 2024, 2025)  # not 2020: alice isn't ready
  out = call(h, d, "GET", "groups/g?year=2020&all=1", user=None)[1]
  assert (out["ready"], out["total"]) == (1, 2)


def test_a_window_past_the_projection_cap_reads_whole_rows(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  first = 2026 - h.PROJECT_MAX_YEARS - 2
  d.ddb.rows["alice"]["registered_year"] = first
  _done(d.ddb.rows["alice"], *range(first, 2026))
  assert call(h, d, "GET", f"groups/g?year={first}&all=1", user=None)[1]["ready"] == 1


def test_a_member_resyncing_a_year_only_a_group_built_stays_ready(h):
  """AOTY-160 (decision 1): queued again, with a finished sync before but no chart_built_at of their own
  for the year, the member stays ready, as the chart builder ranks them; the status still says syncing,
  so the page keeps looking. Until AOTY-160 the api counted them as loading and the chart didn't."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice"])
  known(d.ddb, "alice")
  _done(d.ddb.rows["alice"], 2020)
  d.ddb.rows["alice"] |= {"state_2020": "queued", "sync_requested_at_2020": NOW - 5}
  out = call(h, d, "GET", "groups/g?year=2020", user=None)[1]
  assert (out["ready"], out["waiting"], out["unavailable"], out["syncing"]) == (1, 0, 0, 1)


def test_a_visit_skips_the_members_the_status_calls_unavailable_for_the_window(h):
  """AOTY-166: bob is hidden in 2026 only. The 2025 window reads 2025 alone, so the count says ready and the
  visit syncs him; hidden in 2025 itself, both say unavailable. _skip_word used to read every year."""
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  _done(d.ddb.rows["alice"], 2025)
  _done(d.ddb.rows["bob"], 2025)
  d.ddb.rows["bob"]["state"] = "private"  # the default year (2026): outside the 2025 window
  status = call(h, d, "GET", "groups/g?year=2025", user=None)[1]
  assert (status["ready"], status["unavailable"]) == (2, 0)
  body = _visit_window(h, d, 2025)[1]
  assert body["members"].get("private", 0) == 0
  assert queued_names(d) == ["alice", "bob"]

  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob"])
  known(d.ddb, "alice", "bob")
  _done(d.ddb.rows["alice"], 2025)
  _done(d.ddb.rows["bob"], 2025)
  d.ddb.rows["bob"]["state_2025"] = "private"
  status = call(h, d, "GET", "groups/g?year=2025", user=None)[1]
  assert (status["ready"], status["unavailable"]) == (1, 1)
  body = _visit_window(h, d, 2025)[1]
  assert body["members"].get("private") == 1
  assert queued_names(d) == ["alice"]


def test_group_status_counts_waiting_and_unavailable_members(h):
  d = deps(h)
  d.ddb.seed("g", "alice", ["alice", "bob", "carol", "dave"])
  known(d.ddb, "alice", "bob")
  d.ddb.rows["bob"] |= {"state": "private"}
  d.ddb.rows["carol"] = {"username": "carol", "state": "syncing", "sync_requested_at": NOW - 5}
  out = call(h, d, "GET", "groups/g", user=None)[1]  # dave has no row: waiting
  assert (out["ready"], out["waiting"], out["unavailable"], out["total"]) == (1, 2, 1, 4)


def test_group_status_lists_finished_windows_never_stale_ones(h):
  d = deps(h)
  charts = json.dumps([{"year": 2024, "all": False, "ready": True}, {"year": 2019, "all": True, "ready": True, "stale": True},
                       {"year": 2020, "all": False, "ready": False}, {"year": 2018, "all": False}])  # fmt: skip
  d.ddb.seed("g", "alice", ["alice"], charts=charts)
  assert call(h, d, "GET", "groups/g", user=None)[1]["complete"] == [{"year": 2024, "all": False}]

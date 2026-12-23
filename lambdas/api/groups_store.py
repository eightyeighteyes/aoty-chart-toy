"""The api's reads and writes of the groups table (AOTY-48). Layout: common/groups.py.

Every write that changes membership is one TransactWriteItems with the meta item in it, so the
member count, the owner check and the cap of MAX_MEMBERS hold under concurrent requests. (A rename
tidies the old slug's member items in a second one, after the meta has moved: see rename.) Results
are short words the handler turns into answers:

  added | member (already one) | full | missing (no such group) | forbidden (not the owner)
  removed | absent (not a member) | taken (the slug is in use) | changed (lost a race twice)

A cancelled transaction says, per item, which condition failed (CancellationReasons, with the old
item thanks to ReturnValuesOnConditionCheckFailure). TransactionConflict, another transaction on
the same items at that moment, is retried a few times before it's raised.
"""

import json
import logging

from common import dynamo
from common import groups as g

log = logging.getLogger()

CONFLICT_RETRIES = 3


class Changed(Exception):
  """The group changed between the read and the write, twice in a row."""


def _table(deps):
  return deps.env["GROUPS_TABLE"]


def _key(slug, sk):
  return {"pk": {"S": g.pk(slug)}, "sk": {"S": sk}}


def _code(e):
  return str((getattr(e, "response", None) or {}).get("Error", {}).get("Code", ""))


def _reasons(e):
  """[(code, old item as plain values or None)] per transaction item, or None if e isn't a
  cancelled transaction."""
  if _code(e) != "TransactionCanceledException":
    return None
  raw = (getattr(e, "response", None) or {}).get("CancellationReasons") or []
  return [(r.get("Code") or "None", dynamo.from_item(r["Item"]) if r.get("Item") else None) for r in raw]


def _transact(deps, items):
  """TransactWriteItems, retrying TransactionConflict. Returns None on success, else the
  cancellation reasons (one per item) when a condition failed."""
  for attempt in range(CONFLICT_RETRIES + 1):
    try:
      deps.ddb.transact_write_items(TransactItems=items)
      return None
    except Exception as e:
      reasons = _reasons(e)
      if reasons is None:
        raise
      if any(code == "ConditionalCheckFailed" for code, _ in reasons):
        return reasons
      if attempt == CONFLICT_RETRIES or not any(code == "TransactionConflict" for code, _ in reasons):
        raise
      deps.sleep(0.05 * 2**attempt)
  raise AssertionError("unreachable")


def _failed(reasons, i):
  return reasons[i][0] == "ConditionalCheckFailed"


def _meta_verdict(old, owner):
  """Why a meta condition failed: missing, forbidden or full."""
  if not old:
    return "missing"
  if old.get("owner") != owner:
    return "forbidden"
  return "full"


# ---- reads ----------------------------------------------------------------------------------


def _partition(deps, slug):
  """g.split_items of the slug's whole partition, read consistently: (meta or None, [member names])."""
  items, kwargs = [], {
    "TableName": _table(deps), "KeyConditionExpression": "pk = :pk",
    "ExpressionAttributeValues": {":pk": {"S": g.pk(slug)}}, "ConsistentRead": True,
  }  # fmt: skip
  while True:
    out = deps.ddb.query(**kwargs)
    items += [dynamo.from_item(it) for it in out.get("Items", [])]
    if not out.get("LastEvaluatedKey"):
      break
    kwargs["ExclusiveStartKey"] = out["LastEvaluatedKey"]
  return g.split_items(items)


def load(deps, slug):
  """(meta, [members]) for a group, consistent; (None, []) if there's no such group."""
  meta, members = _partition(deps, slug)
  return (meta, members) if meta else (None, [])


def _strays(deps, slug):
  """Member items left at a slug with no meta (AOTY-161): a rename whose clean-up of the old slug
  failed after the move. [] when the slug is a group: those are its members."""
  meta, members = _partition(deps, slug)
  return [] if meta else members


def owned_by(deps, owner):
  """[{id, name, member_count, updated_at}] for a person's groups, newest change first."""
  out_rows, kwargs = [], {
    "TableName": _table(deps), "IndexName": g.BY_OWNER, "KeyConditionExpression": "#o = :o",
    "ExpressionAttributeNames": {"#o": "owner"}, "ExpressionAttributeValues": {":o": {"S": owner}},
  }  # fmt: skip
  while True:
    out = deps.ddb.query(**kwargs)
    for it in out.get("Items", []):
      row = dynamo.from_item(it)
      slug = g.slug_of(row.get("pk"))
      if slug:
        out_rows.append({"id": slug, "name": row.get("name", ""), "member_count": row.get("member_count", 0),
                         "updated_at": row.get("updated_at")})  # fmt: skip
    if not out.get("LastEvaluatedKey"):
      break
    kwargs["ExclusiveStartKey"] = out["LastEvaluatedKey"]
  return sorted(out_rows, key=lambda r: (-(r["updated_at"] or 0), r["id"]))


BATCH_GET_MAX = 100
BATCH_RETRIES = 4


def member_of(deps, username):
  """[{id, name, owner}] for the groups username is in, by name; groups they own are left out
  (owned_by lists those). AOTY-49's "groups you're in".

  by_member is keys only and eventually consistent, so the metas are read after it: a group deleted
  or moved since the index read has no meta and is dropped."""
  slugs, kwargs = [], {
    "TableName": _table(deps), "IndexName": g.BY_MEMBER, "KeyConditionExpression": "username = :u",
    "ExpressionAttributeValues": {":u": {"S": username}},
  }  # fmt: skip
  while True:
    out = deps.ddb.query(**kwargs)
    for it in out.get("Items", []):
      slug = g.slug_of(dynamo.from_item(it).get("pk"))
      if slug and slug not in slugs:
        slugs.append(slug)
    if not out.get("LastEvaluatedKey"):
      break
    kwargs["ExclusiveStartKey"] = out["LastEvaluatedKey"]
  rows, table = [], _table(deps)
  wanted = {"ProjectionExpression": "pk, #n, #o", "ExpressionAttributeNames": {"#n": "name", "#o": "owner"}}
  for i in range(0, len(slugs), BATCH_GET_MAX):
    keys = [_key(s, g.META) for s in slugs[i : i + BATCH_GET_MAX]]
    for _ in range(BATCH_RETRIES + 1):
      out = deps.ddb.batch_get_item(RequestItems={table: {"Keys": keys, **wanted}})
      rows += [dynamo.from_item(it) for it in (out.get("Responses") or {}).get(table, [])]
      keys = ((out.get("UnprocessedKeys") or {}).get(table) or {}).get("Keys") or []
      if not keys:
        break
      deps.sleep(0.05)
    else:
      raise RuntimeError("batch_get_item left keys unprocessed")
  groups = [{"id": g.slug_of(r.get("pk")), "name": r.get("name", ""), "owner": r.get("owner")} for r in rows]
  groups = [x for x in groups if x["id"] and x["owner"] != username]
  return sorted(groups, key=lambda x: (x["name"].casefold(), x["id"]))


def is_member(deps, slug, username):
  """True only when the group exists too: a member item with no meta is a rename's leftover (AOTY-161)."""
  out = deps.ddb.get_item(TableName=_table(deps), Key=_key(slug, g.member_sk(username)), ConsistentRead=True)
  if not out.get("Item"):
    return False
  meta = deps.ddb.get_item(TableName=_table(deps), Key=_key(slug, g.META), ConsistentRead=True)
  return bool(meta.get("Item"))


# ---- writes ---------------------------------------------------------------------------------


def _meta_put(slug, fields):
  return {"Put": {
    "TableName": None, "Item": dynamo.to_item({"pk": g.pk(slug), "sk": g.META, **fields}),
    "ConditionExpression": "attribute_not_exists(pk)", "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
  }}  # fmt: skip


def _member_put(slug, username, now, condition=True):
  put = {"TableName": None, "Item": dynamo.to_item({"pk": g.pk(slug), "sk": g.member_sk(username),
                                                     "username": username, "added_at": now})}  # fmt: skip
  if condition:
    put |= {
      "ConditionExpression": "attribute_not_exists(pk)",
      "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }
  return {"Put": put}


def _with_table(deps, items):
  for it in items:
    next(iter(it.values()))["TableName"] = _table(deps)
  return items


def create(deps, slug, name, owner, now, background=None):
  """created or taken. The owner is the first member. background: the new group's starting page
  background, a common.backgrounds engine (AOTY-96: random, picked by the caller).

  A rename's leftover member items at the slug (_strays, AOTY-161) are deleted in the same
  transaction, or the new group would inherit them. That costs every create one consistent Query of
  the slug's partition; the transaction is at most 2 + MAX_MEMBERS items."""
  meta = {"name": name, "owner": owner, "member_count": 1, "created_at": now, "updated_at": now,
          "chart_requested_at": now}  # fmt: skip
  if background:
    meta["background"] = background
  strays = _strays(deps, slug)
  # One transaction can't touch an item twice: a stray owner item is overwritten, not deleted.
  items = [_meta_put(slug, meta), _member_put(slug, owner, now, condition=owner not in strays)]
  items += [{"Delete": {"TableName": None, "Key": _key(slug, g.member_sk(m))}} for m in strays if m != owner]
  reasons = _transact(deps, _with_table(deps, items))
  return "created" if reasons is None else "taken"


def add_member(deps, slug, owner, username, now):
  """added, member, full, missing or forbidden."""
  items = _with_table(deps, [
    {"Update": {
      "TableName": None, "Key": _key(slug, g.META),
      "UpdateExpression": "ADD member_count :one SET updated_at = :now, chart_requested_at = :now",
      "ConditionExpression": "attribute_exists(pk) AND #o = :me AND member_count < :max",
      "ExpressionAttributeNames": {"#o": "owner"},
      "ExpressionAttributeValues": dynamo.to_item({":one": 1, ":now": now, ":me": owner, ":max": g.MAX_MEMBERS}),
      "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }},
    _member_put(slug, username, now),
  ])  # fmt: skip
  reasons = _transact(deps, items)
  if reasons is None:
    return "added"
  meta_failed, member_failed = _failed(reasons, 0), _failed(reasons, 1)
  verdict = _meta_verdict(reasons[0][1], owner) if meta_failed else None
  if verdict in ("missing", "forbidden"):
    return verdict  # never say whether a stranger's group has someone in it
  return "member" if member_failed else verdict


def remove_member(deps, slug, caller, username, now):
  """removed, absent, missing or forbidden.

  The owner may remove anyone. Anyone else may remove only themselves: leaving (AOTY-49). Either
  way it's the same transaction, so the count, the cap and the rebuild stamp live in one place."""
  meta_update = {
    "TableName": None, "Key": _key(slug, g.META),
    "UpdateExpression": "ADD member_count :minus SET updated_at = :now, chart_requested_at = :now",
    "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
  }  # fmt: skip
  if caller == username:
    meta_update |= {"ConditionExpression": "attribute_exists(pk)",
                    "ExpressionAttributeValues": dynamo.to_item({":minus": -1, ":now": now})}  # fmt: skip
  else:
    meta_update |= {
      "ConditionExpression": "attribute_exists(pk) AND #o = :me", "ExpressionAttributeNames": {"#o": "owner"},
      "ExpressionAttributeValues": dynamo.to_item({":minus": -1, ":now": now, ":me": caller}),
    }  # fmt: skip
  items = _with_table(deps, [
    {"Update": meta_update},
    {"Delete": {"TableName": None, "Key": _key(slug, g.member_sk(username)),
                "ConditionExpression": "attribute_exists(pk)"}},
  ])  # fmt: skip
  reasons = _transact(deps, items)
  if reasons is None:
    return "removed"
  if _failed(reasons, 0):
    return "missing" if not reasons[0][1] else "forbidden"
  return "absent"


def _owned(deps, slug, owner):
  """(meta, members) of a group the caller owns, or the word for why not."""
  meta, members = load(deps, slug)
  if meta is None:
    return None, "missing"
  if meta.get("owner") != owner:
    return None, "forbidden"
  return (meta, members), None


def _meta_delete(slug, owner, count, theme_set_at=False, background_set_at=False):
  """Delete the meta only if nothing changed since it was read (the owner and the count).

  theme_set_at (a rename, AOTY-76): also only if no theme was saved since; None when the meta had
  none. A rename copies the meta it read to the new slug, so a theme saved in between would
  otherwise be lost. background_set_at (AOTY-96) is guarded the same way. The default (False)
  leaves that field out of the condition."""
  condition, values = "#o = :me AND member_count = :n", {":me": owner, ":n": count}
  for at, unset, same, ref in ((theme_set_at, THEME_UNSET, THEME_SAME, ":ts"),
                               (background_set_at, BACKGROUND_UNSET, BACKGROUND_SAME, ":bs")):  # fmt: skip
    if at is None:
      condition += unset
    elif at is not False:
      condition += same
      values[ref] = at
  return {"Delete": {
    "TableName": None, "Key": _key(slug, g.META),
    "ConditionExpression": condition,
    "ExpressionAttributeNames": {"#o": "owner"},
    "ExpressionAttributeValues": dynamo.to_item(values),
  }}  # fmt: skip


THEME_UNSET = " AND attribute_not_exists(theme_set_at)"
THEME_SAME = " AND theme_set_at = :ts"
BACKGROUND_UNSET = " AND attribute_not_exists(background_set_at)"
BACKGROUND_SAME = " AND background_set_at = :bs"


def set_style(deps, slug, owner, field, value, now):
  """set, missing or forbidden: one of the owner's page style fields on the group's meta, with
  field_set_at: "theme" (AOTY-76, a common.themes id) or "background" (AOTY-96, a
  common.backgrounds id, "none" included). The caller has checked the value."""
  try:
    deps.ddb.update_item(
      TableName=_table(deps), Key=_key(slug, g.META),
      UpdateExpression="SET #f = :t, #at = :now",
      ConditionExpression="attribute_exists(pk) AND #o = :me",
      ExpressionAttributeNames={"#o": "owner", "#f": field, "#at": f"{field}_set_at"},
      ExpressionAttributeValues=dynamo.to_item({":t": value, ":now": now, ":me": owner}),
      ReturnValuesOnConditionCheckFailure="ALL_OLD",
    )  # fmt: skip
  except Exception as e:
    if _code(e) != "ConditionalCheckFailedException":
      raise
    old = (getattr(e, "response", None) or {}).get("Item")
    return "forbidden" if old else "missing"
  return "set"


def delete(deps, slug, owner):
  """deleted, missing or forbidden. Raises Changed if members kept changing under it."""
  for _ in range(2):
    found, why = _owned(deps, slug, owner)
    if why:
      return why
    meta, members = found
    items = [_meta_delete(slug, owner, meta.get("member_count", 0))]
    items += [{"Delete": {"TableName": None, "Key": _key(slug, g.member_sk(m))}} for m in members]
    if _transact(deps, _with_table(deps, items)) is None:
      return "deleted"
  raise Changed(slug)


def rename(deps, slug, new_slug, name, owner, now):
  """(word, slug): renamed, taken, missing or forbidden, and the group's slug afterwards.

  The same slug changes only the name. A new slug moves the group in two transactions (AOTY-161: one
  of 2 + 2n items was 102 at 50 members, over DynamoDB's 100):
  1. the new meta, the old meta's guarded delete, and every member under the new key (2 + n items).
     This is the move: once it lands, the old slug has no meta, so it 404s and nothing can join it.
  2. the old member items' deletes (n), unconditional. A failure here is logged, not raised: the
     group has moved. The leftovers are inert (load, member_of and is_member need the meta; the chart
     builder skips a slug with none), and a create or rename onto the slug deletes them first.
  Leftovers at the new slug from an earlier failed step 2 are deleted before step 1, conditioned on
  there still being no group there. The chart's requested and built stamps start over with the move.
  """
  if new_slug == slug:
    try:
      deps.ddb.update_item(
        TableName=_table(deps), Key=_key(slug, g.META),
        UpdateExpression="SET #n = :name, updated_at = :now, chart_requested_at = :now",
        ConditionExpression="attribute_exists(pk) AND #o = :me",
        ExpressionAttributeNames={"#n": "name", "#o": "owner"},
        ExpressionAttributeValues=dynamo.to_item({":name": name, ":now": now, ":me": owner}),
        ReturnValuesOnConditionCheckFailure="ALL_OLD",
      )  # fmt: skip
    except Exception as e:
      if _code(e) != "ConditionalCheckFailedException":
        raise
      old = (getattr(e, "response", None) or {}).get("Item")
      return ("forbidden" if old else "missing"), slug
    return "renamed", slug
  for _ in range(2):
    found, why = _owned(deps, slug, owner)
    if why:
      return why, slug
    meta, members = found
    # chart_read_at (AOTY-55) goes too: the new slug has no chart yet, so nothing may skip its build.
    # So does the pending mark (AOTY-132): the cleared charts below wait on nothing until they rebuild.
    # sync_requested_at stays: it's the same members, synced just as recently.
    fields = {k: v for k, v in meta.items()
              if k not in ("pk", "sk", "chart_built_at", "chart_read_at", "pending_gsi")}  # fmt: skip
    fields |= {"name": name, "updated_at": now, "chart_requested_at": now}
    if meta.get("charts"):  # every year's chart (AOTY-122), its stamps cleared for the same reason
      fields["charts"] = _cleared_charts(meta["charts"])
    if _sweep(deps, new_slug) == "taken":
      return "taken", slug
    items = [_meta_put(new_slug, fields),
             _meta_delete(slug, owner, meta.get("member_count", 0), meta.get("theme_set_at"),
                          meta.get("background_set_at"))]  # fmt: skip
    items += [_member_put(new_slug, m, now, condition=False) for m in members]
    reasons = _transact(deps, _with_table(deps, items))
    if reasons is None:
      _delete_members(deps, slug, members)
      return "renamed", new_slug
    if _failed(reasons, 0):
      return "taken", slug
  raise Changed(slug)


TRANSACT_MAX = 100  # DynamoDB's TransactWriteItems limit


def _sweep(deps, slug):
  """Delete a failed rename's leftover member items at slug before moving a group there (AOTY-161):
  "swept", "clean" (none), or "taken" (the slug is a group). One transaction, with a ConditionCheck
  that the slug still has no meta, so a group created there meanwhile keeps its members."""
  strays = _strays(deps, slug)
  if not strays:
    return "clean"
  check = {"ConditionCheck": {"TableName": None, "Key": _key(slug, g.META),
                              "ConditionExpression": "attribute_not_exists(pk)"}}  # fmt: skip
  deletes = [{"Delete": {"TableName": None, "Key": _key(slug, g.member_sk(m))}} for m in strays]
  for i in range(0, len(deletes), TRANSACT_MAX - 1):
    if _transact(deps, _with_table(deps, [check] + deletes[i : i + TRANSACT_MAX - 1])) is not None:
      return "taken"
  return "swept"


def _delete_members(deps, slug, members):
  """A moved group's old member items, TRANSACT_MAX at a time (DeleteItem is the api role's grant; it
  has no BatchWriteItem). Logged, never raised: the move already happened."""
  deletes = [{"Delete": {"TableName": None, "Key": _key(slug, g.member_sk(m))}} for m in members]
  try:
    for i in range(0, len(deletes), TRANSACT_MAX):
      _transact(deps, _with_table(deps, deletes[i : i + TRANSACT_MAX]))
  except Exception as e:
    log.warning("rename: %d old member items left behind: %s", len(deletes), _code(e) or type(e).__name__)


def _cleared_charts(raw):
  """The meta's chart index (a JSON string, kept by the chart builder) with only (year, all) kept."""
  try:
    charts = json.loads(raw)
  except (TypeError, ValueError):
    return "[]"
  kept = [
    {"year": c["year"], "all": bool(c.get("all"))} for c in charts if isinstance(c, dict) and "year" in c
  ]
  return json.dumps(kept, separators=(",", ":"))


# ---- a visit's member syncs (AOTY-55) -------------------------------------------------------
#
# The meta's sync_requested_at is the group's cooldown: claimed atomically, so a burst of visits
# to a shared link queues the members once.

# A claim's write is conditioned on last_claim_at as the visit read it (AOTY-122), so two visits
# racing for the group's hourly allowance can't both win: the loser reads as a cooldown.
CLAIM_FIRST = "attribute_exists(pk) AND attribute_not_exists(last_claim_at)"
CLAIM_NEXT = "attribute_exists(pk) AND last_claim_at = :last"
RELEASE_SYNC = "last_claim_at = :now"
# A window create (AOTY-136): at most one a minute per group.
CLAIM_CREATE = "attribute_exists(pk) AND (attribute_not_exists(window_create_at) OR window_create_at <= :cut)"


def claim_sync(deps, slug, meta, now, cooldown, year, all_, waive_spacing=False):
  """(True, what the claim replaced) when this visit may sync the members for (year, all_), else
  (False, "cooldown") or (False, "missing") for no such group. meta: the group's meta as the visit
  read it (consistently). The rule is common/groups.claim_refusal: this window's cooldown, one claim
  per CLAIM_SPACING_S and WINDOWS_PER_HOUR claims an hour. waive_spacing (AOTY-158) drops the
  spacing for a window with members who aren't ready; the write is conditioned the same."""
  field = g.claim_field(year, all_)
  if g.claim_refusal(meta, field, now, cooldown, waive_spacing):
    return False, "cooldown"
  claims = ",".join(str(t) for t in g.recent_claims(meta, now) + [now])
  last = meta.get("last_claim_at")
  values = {":now": now, ":c": claims, **({":last": last} if last is not None else {})}
  try:
    deps.ddb.update_item(
      TableName=_table(deps), Key=_key(slug, g.META),
      UpdateExpression="SET #f = :now, claims = :c, last_claim_at = :now",
      ConditionExpression=CLAIM_NEXT if last is not None else CLAIM_FIRST,
      ExpressionAttributeNames={"#f": field}, ExpressionAttributeValues=dynamo.to_item(values),
      ReturnValuesOnConditionCheckFailure="ALL_OLD",
    )  # fmt: skip
  except Exception as e:
    if _code(e) != "ConditionalCheckFailedException":
      raise
    old = (getattr(e, "response", None) or {}).get("Item")
    return False, ("cooldown" if old else "missing")
  return True, {
    "field": field,
    "at": meta.get(field) or 0,
    "claims": meta.get("claims") or "",
    "last": last or 0,
  }


def claim_create(deps, slug, now, spacing=g.CREATE_SPACING_S):
  """True when this visit may ask the chart builder to create a window (AOTY-136): at most one create
  per group every `spacing` seconds, claimed on the meta's window_create_at by one conditional write, so
  a burst of anonymous visits to new windows costs one build a minute, not one each."""
  try:
    deps.ddb.update_item(
      TableName=_table(deps), Key=_key(slug, g.META),
      UpdateExpression="SET window_create_at = :now",
      ConditionExpression=CLAIM_CREATE,
      ExpressionAttributeValues=dynamo.to_item({":now": now, ":cut": now - spacing}),
    )  # fmt: skip
  except Exception as e:
    if _code(e) != "ConditionalCheckFailedException":
      raise
    return False
  return True


def release_sync(deps, slug, now, previous):
  """Give the claim back after a visit that queued nobody because the sends failed, so the next
  visit tries again: the window's stamp, the hour's claims and the spacing. Only our own claim: a
  later visit's is left alone. True if released."""
  try:
    deps.ddb.update_item(
      TableName=_table(deps), Key=_key(slug, g.META),
      UpdateExpression="SET #f = :at, claims = :c, last_claim_at = :last",
      ConditionExpression=RELEASE_SYNC, ExpressionAttributeNames={"#f": previous["field"]},
      ExpressionAttributeValues=dynamo.to_item(
        {":now": now, ":at": previous["at"], ":c": previous["claims"], ":last": previous["last"]}
      ),
    )  # fmt: skip
  except Exception as e:
    if _code(e) != "ConditionalCheckFailedException":
      raise
    return False
  return True


# ---- sign-in revocation (AOTY-57): session#<username> items, layout in common/groups.py ----------

REVOKE = "attribute_not_exists(revoked_at) OR revoked_at < :now"


def _session_key(username):
  return {"pk": {"S": g.session_pk(username)}, "sk": {"S": g.META}}


def revoked_at(deps, username, consistent=True):
  """username's revocation cutoff: None if they never revoked, a number, or the raw attribute when
  it isn't a number (session.is_revoked counts that as revoked). Raises when it can't be read."""
  out = deps.ddb.get_item(TableName=_table(deps), Key=_session_key(username), ConsistentRead=consistent)
  attr = (out.get("Item") or {}).get("revoked_at")
  if attr is None:
    return None
  try:
    return float(attr["N"])
  except (KeyError, TypeError, ValueError):
    return attr


def revoke(deps, username, now):
  """Revoke every session username signed in at or before now. The cutoff only moves forward."""
  try:
    deps.ddb.update_item(
      TableName=_table(deps), Key=_session_key(username),
      UpdateExpression="SET revoked_at = :now", ConditionExpression=REVOKE,
      ExpressionAttributeValues={":now": {"N": str(int(now))}},
    )  # fmt: skip
  except Exception as e:
    if _code(e) != "ConditionalCheckFailedException":  # already revoked at or after now: done
      raise

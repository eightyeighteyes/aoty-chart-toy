"""Groups (AOTY-48): the table's layout and the pure rules shared by the api, the chart builder and
tools/beta_group.py.

A group is addressed by a readable slug made from its name (user decision 2026-11-23: guessable is
fine, it's public Last.fm data), and renaming it moves it to the new name's slug (2026-11-24).

The groups table (kamp-aoty-<env>-groups), one partition per group:
  pk = group#<slug>, sk = meta              {name, owner, member_count, created_at, updated_at,
                                             chart_requested_at, chart_built_at}
  pk = group#<slug>, sk = member#<username> {username, added_at}
  GSI by_member: username -> pk (keys only): which groups a user is in
  GSI by_owner:  owner -> pk (sparse: only meta items have owner), with name, member_count and
                 updated_at: a person's own groups

It also holds sign-in's revocation cutoffs (AOTY-57), here rather than in the guard table because
losing one would revive revoked sessions:
  pk = session#<username>, sk = meta       {revoked_at}  (epoch seconds, N; common/session.py)
These must never carry owner or username, or they'd show up in the GSIs above.

Members are their own items, not a list on the meta item, because DynamoDB can't index into a
list: the reverse lookup ("which groups is alice in?") needs one item per membership. The meta's
member_count is kept in the same transaction as each member write, and its condition enforces
the cap of MAX_MEMBERS, so concurrent adds can't pass it.
"""

import json
import re
import unicodedata

from common import yearfields as yf
from common.config import listening_years

MAX_MEMBERS = 50  # 25 until AOTY-161; web/src/groupedit.js keeps a copy (tests/test_group_limits.py)
NAME_MAX = 60
SLUG_MAX = 50
# Lowercase letters, digits and inner dashes, 1-50: what the page's route and the S3 key accept.
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$")
META = "meta"
MEMBER_PREFIX = "member#"
BY_MEMBER = "by_member"
BY_OWNER = "by_owner"
ACTIVE = frozenset({"queued", "syncing", "retrying"})  # as api_core.ACTIVE
UNAVAILABLE = frozenset({"not_found", "private"})


def slugify(name):
  """The URL form of a name: "New Bands for Old Heads!" -> "new-bands-for-old-heads". "" when
  nothing is left (a name with no ASCII letters or digits, like "日本"): the caller asks for a slug."""
  text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
  return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:SLUG_MAX].strip("-")


def clean_name(raw):
  """The group's display name, trimmed with inner whitespace collapsed; None unless 1-60
  characters, or if it holds control characters."""
  if not isinstance(raw, str):
    return None
  name = " ".join(raw.split())
  if not name or len(name) > NAME_MAX or any(unicodedata.category(c) == "Cc" for c in name):
    return None
  return name


def slug_for(name, requested=None):
  """The slug for a group called name, or the one the caller asked for. None if it isn't usable."""
  slug = requested.strip().lower() if isinstance(requested, str) and requested.strip() else slugify(name)
  return slug if SLUG_RE.match(slug) else None


def pk(slug):
  return f"group#{slug}"


def session_pk(username):
  return f"session#{username}"


def member_sk(username):
  return f"{MEMBER_PREFIX}{username}"


def slug_of(pk_value):
  """group#<slug> -> slug; None for anything else."""
  if isinstance(pk_value, str) and pk_value.startswith("group#"):
    slug = pk_value[len("group#") :]
    return slug if SLUG_RE.match(slug) else None
  return None


def split_items(items):
  """(meta or None, [member usernames, sorted]) from a group partition's plain items."""
  meta, members = None, []
  for it in items:
    sk = it.get("sk", "")
    if sk == META:
      meta = it
    elif sk.startswith(MEMBER_PREFIX):
      members.append(sk[len(MEMBER_PREFIX) :])
  return meta, sorted(members, key=str.casefold)


def window_state(row, year, all_, now):
  """ready, waiting or unavailable: one member's state for a group window (year, all_), from their whole
  users row or the api's projection of it (AOTY-160). The one rule: GET api/groups/<id>'s counts, the
  api's _needs_sync (AOTY-158) and the chart builder all call it, so the page's banner and sub line agree.

  It reads only what both sides have: the state and sync_finished_at of each listening year the window
  reads (config.listening_years, from the member's registered_year), nothing outside them.
    unavailable  any of those years' syncs found the account gone or hidden (not_found, private)
    ready        every one of them has finished a sync at least once; a re-sync keeps them ready
    waiting      otherwise: a first sync of some year not finished yet
  A member re-syncing a year they have no chart of their own for is ready (it was waiting to the api
  until AOTY-160; the builder already ranked them). last_synced_at is never read: sync writes it with
  sync_finished_at, and tools/serve_shell.py's mid-sync rows have it alone.
  """
  views = [yf.view(row, y) for y in listening_years(year, all_, now, row.get("registered_year"))]
  if any(v.get("state") in UNAVAILABLE for v in views):
    return "unavailable"
  return "ready" if all(v.get("sync_finished_at") for v in views) else "waiting"


# ---- a group visit's sync claims (AOTY-122) -------------------------------------------------------
# A group page for any (year, window) syncs its members, so a visitor walking the picker could queue
# MAX_MEMBERS members' syncs per window. User decision (2026-12-18): a group claims at most WINDOWS_PER_HOUR
# windows an hour, at least CLAIM_SPACING_S apart, so the claims don't all land in the same minutes. The
# spacing gives way to a window whose members haven't synced (AOTY-158): refused, it was "still loading"
# for good. The cap and each window's cooldown still hold.
# Each window also keeps its own cooldown (group_sync_cooldown_seconds). AOTY-123 may make these SSM
# knobs. On the meta: `sync_requested_at[_<year>][a]` per window (2026's listened window keeps the
# name every meta had), `claims` (the last hour's claim times, a comma-separated string) and
# `last_claim_at`, which a claim's write is conditioned on.

WINDOWS_PER_HOUR = 3
CLAIM_SPACING_S = 1200
CLAIM_HOUR_S = 3600
LEGACY_YEAR = 2026  # as common/yearfields


def claim_field(year, all_):
  """The meta field holding one window's last claim."""
  if int(year) == LEGACY_YEAR and not all_:
    return "sync_requested_at"
  return f"sync_requested_at_{int(year)}{'a' if all_ else ''}"


def recent_claims(meta, now):
  """The claim times within the last hour, oldest first."""
  out = []
  for part in str((meta or {}).get("claims") or "").split(","):
    try:
      t = int(part)
    except ValueError:
      continue
    if now - CLAIM_HOUR_S < t <= now:
      out.append(t)
  return sorted(out)


# ---- a group's chart windows (AOTY-122, AOTY-136) -------------------------------------------------
# The meta's `charts`: a JSON string the chart builder keeps, [{year, all, built_at, read_at, pending?,
# stale?}], one per window it has built. A visit to a window that isn't there asks the builder to create
# it (AOTY-136): member syncs only rebuild windows already indexed. At most one create a minute per
# group (the meta's window_create_at), and each window is created once, since it's indexed afterwards.

CREATE_SPACING_S = 60


def chart_windows(meta):
  """{(year, all): entry} from the meta's charts; {} when there are none or they don't parse."""
  try:
    charts = json.loads((meta or {}).get("charts") or "[]")
  except (TypeError, ValueError):
    charts = []
  if not isinstance(charts, list):
    return {}
  return {(int(c["year"]), bool(c.get("all"))): {k: v for k, v in c.items() if k not in ("year", "all")}
          for c in charts if isinstance(c, dict) and "year" in c}  # fmt: skip


def claim_refusal(meta, field, now, cooldown, waive_spacing=False):
  """None when a visit may claim this window now, else why not: "cooldown" (this window was
  claimed within its cooldown), "spacing" (another claim within CLAIM_SPACING_S) or "hourly"
  (WINDOWS_PER_HOUR claims in the last hour). The api answers all three as a cooldown, with the
  reason and the wait beside it (`claim_wait`).

  waive_spacing (AOTY-158): the visit is for a window that has members who aren't ready, which the
  spacing would otherwise strand until someone reloaded. The window's cooldown and the hourly cap
  still hold, so a group still claims at most WINDOWS_PER_HOUR windows an hour."""
  meta = meta or {}
  if int(meta.get(field) or 0) > now - cooldown:
    return "cooldown"
  if not waive_spacing and int(meta.get("last_claim_at") or 0) > now - CLAIM_SPACING_S:
    return "spacing"
  if len(recent_claims(meta, now)) >= WINDOWS_PER_HOUR:
    return "hourly"
  return None


def claim_wait(meta, field, now, cooldown, waive_spacing=False):
  """(why, seconds) for a refused claim, None when it isn't refused (AOTY-158). why is
  `claim_refusal`'s; seconds is when every rule that refuses now will have passed (a lower bound:
  a visit in between can still take the slot), so a page that tries again then isn't refused for a
  rule it was never told about."""
  why = claim_refusal(meta, field, now, cooldown, waive_spacing)
  if why is None:
    return None
  meta = meta or {}
  waits = []
  if int(meta.get(field) or 0) > now - cooldown:
    waits.append(int(meta[field]) + cooldown - now)
  if not waive_spacing and int(meta.get("last_claim_at") or 0) > now - CLAIM_SPACING_S:
    waits.append(int(meta["last_claim_at"]) + CLAIM_SPACING_S - now)
  recent = recent_claims(meta, now)
  if len(recent) >= WINDOWS_PER_HOUR:
    # The claims age out oldest first: the allowance is back once only WINDOWS_PER_HOUR - 1 are left.
    waits.append(recent[len(recent) - WINDOWS_PER_HOUR] + CLAIM_HOUR_S - now)
  return why, max(1, max(waits))

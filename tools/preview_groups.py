"""Fake sign-in and groups for tools/serve_shell.py (AOTY-52), so group editing can be previewed
with no AWS. It mirrors lambdas/api/handler.py's routes and answers (AOTY-47, AOTY-48), and serves
group chart.json files built by the real lambdas/chart/group_core.py.

Sign-in is a plain preview cookie, not the real signed session: <base>api/auth/start signs you in
as alice (or ?as=<name>, e.g. api/auth/start?as=bob&next=<base>group/full-house to try the
non-owner view) and sends you back to ?next=.

Member names with special answers on add:
  nobody*      404 unknown user          blocked*    409 cannot_add (opted out)
  too-many     429 too_many_new          paused*     503 paused (new users paused)
  busy-busy    503 busy                  lastfm-down 503 lastfm_unavailable
  later*       added, but its sync wasn't queued ("their chart will start loading later")
  adds-max*    429 too_many_adds         paused-adds* 503 groups_paused (pause_groups, AOTY-53)
Group names with special answers on create (AOTY-53): "too many*" 409 too_many_groups, "paused
group*" 503 groups_paused.
Seeded groups: full-house (alice's, MAX_MEMBERS (50), so any add is "full"), bobs-crew (bob's, with
alice in it: no edit controls for alice), carols-club (carol's, with alice: a second group for
"leave all"), paused-crew (its visits answer as pause_syncs would) and old-years (bob's: a past
window's visit answers as pause_history would, AOTY-163; its 2026 page as usual). Opting out (AOTY-49): any
member may leave (DELETE their own name), and me/settings's block_group_adds is kept in memory, so
after alice blocks, bob's add of alice answers cannot_add.
A member is "loading" for MEMBER_READY_S after being added, and each change shows up in the chart
CHART_DELAY_S later, as the chart builder would. A group page's visit (AOTY-55) re-syncs every
member for RESYNC_S, then the chart rebuilds; reloading within the hour is the group cooldown.
Any year and window (AOTY-122): data/groups/<slug>/<year>[/all]/chart.json is built from synthetic
stores for each year (the albums re-dated to the page's year), and visits follow the real claim rule
(common/groups.claim_refusal: each window's cooldown, 3 windows an hour, 20 minutes apart).
"""

import time
import zlib

# serve_shell.py puts lambdas/, lambdas/chart and lambdas/api on sys.path first.
import chart_core
import group_core
from api_core import USERNAME_RE
from common import groups as grp
from common import backgrounds, themes
from common.albumkey import album_key, join_key

COOKIE = "aoty_preview_session"
MEMBER_READY_S = 20
CHART_DELAY_S = 4
RESYNC_S = 45  # a visit's member re-syncs (AOTY-55)
GROUP_COOLDOWN_S = 3600
YEAR = 2026
ADD_REFUSALS = [
  ("nobody", (404, {"error": "unknown user"})),
  ("adds-max", (429, {"error": "too_many_adds", "max": 50})),  # AOTY-53
  ("paused-adds", (503, {"error": "groups_paused"})),  # before "paused", which it starts with
  ("blocked", (409, {"error": "cannot_add"})),
  ("too-many", (429, {"error": "too_many_new"})),
  ("paused", (503, {"error": "paused"})),
  ("busy-busy", (503, {"error": "busy"})),
  ("lastfm-down", (503, {"error": "lastfm_unavailable"})),
]


def _stamp(uts):
  return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(uts))


def _store(member, n=90, year=None):
  """A member's synthetic store: most of the same albums, their own play counts (per year, AOTY-122)."""
  year = year or YEAR
  seed = zlib.crc32(member.encode() if year == YEAR else f"{member}/{year}".encode())
  store = {"version": 1, "year": year, "weeks": {"0": {"plays": {}}}, "albums": {}}
  for i in range(n):
    if (i + seed) % 4 == 0:
      continue
    if year != YEAR and (i + seed) % 3 == 0:  # other years: a lighter, different mix
      continue
    artist, album = f"Sample Artist {i % 23}", f"Sample Album {i:03d}"
    k = join_key(album_key(artist, album))
    store["weeks"]["0"]["plays"][k] = 60 + (seed >> (i % 16)) % 200 - i
    store["albums"][k] = {"artist": artist, "album": album, "mbid": "", "image": ""}
  return store


def _items(n=90):
  items = {}
  for i in range(n):
    k = join_key(album_key(f"Sample Artist {i % 23}", f"Sample Album {i:03d}"))
    items[k] = {"year": YEAR, "tracks": 4 + i % 11, "tracks_type": "Single" if i % 9 == 4 else "Album",
                "rg_mbid": None}  # fmt: skip
  return items


class FakeGroups:
  def __init__(self, clock=time.time):
    self.clock = clock
    self.groups = {}  # slug -> {name, owner, members: {name: added_at}, changed_at}
    t = clock() - 3600
    self.groups["full-house"] = {"name": "Full House", "owner": "alice", "changed_at": t, "background": "borealis",
                                 "members": {"alice": t, **{f"member{i:02d}": t for i in range(grp.MAX_MEMBERS - 1)}}}  # fmt: skip
    # AOTY-103: a second engine to preview beside full-house's borealis.
    self.groups["bobs-crew"] = {"name": "Bob's Crew", "owner": "bob", "changed_at": t, "background": "chapel",
                                "members": {"bob": t, "alice": t, "carol": t}}  # fmt: skip
    self.groups["carols-club"] = {"name": "carol's club", "owner": "carol", "changed_at": t, "background": "bokeh",
                                  "members": {"carol": t, "alice": t}}  # fmt: skip
    self.groups["paused-crew"] = {"name": "Paused Crew", "owner": "bob", "changed_at": t,
                                  "background": "halation",  # AOTY-99
                                  "members": {"bob": t, "carol": t}}  # fmt: skip
    # AOTY-100: sparks. Without alice, so her "your groups" preview stays as it was.
    self.groups["campfire"] = {"name": "Campfire", "owner": "carol", "changed_at": t, "background": "sparks",
                               "members": {"carol": t, "bob": t}}  # fmt: skip
    # AOTY-101: wintermute. Without alice, as campfire.
    self.groups["snow-day"] = {"name": "Snow Day", "owner": "bob", "changed_at": t, "background": "wintermute",
                               "members": {"bob": t, "carol": t}}  # fmt: skip
    # AOTY-163: older years paused (pause_history). Its visits to a past window answer history_paused.
    self.groups["old-years"] = {"name": "Old Years", "owner": "bob", "changed_at": t,
                                "members": {"bob": t, "carol": t}}  # fmt: skip
    self.items = _items()
    self.blocked = set()  # users with block_group_adds on (AOTY-49)

  # ---- the API -------------------------------------------------------------------------------

  def api(self, method, rest, query, body, ctype, cookies, base):
    """(status, body or None, extra headers) for <base><rest>, or None if it isn't a route here."""
    path = rest.rstrip("/")
    user = cookies.get(COOKIE) or None
    if user and not USERNAME_RE.match(user):
      user = None
    if path == "api/auth/start" and method == "GET":
      name = (query.get("as") or "alice").lower()
      if not USERNAME_RE.match(name):
        return 400, {"error": "invalid username"}, []
      landing = query.get("next") or base
      if not landing.startswith(base):
        landing = base
      return 302, None, [("Location", landing), ("Set-Cookie", f"{COOKIE}={name}; Path={base}; Max-Age=2592000; SameSite=Lax")]
    if path == "api/auth/signout" and method == "POST":
      out = {"signed_out": True}
      if query.get("everywhere") == "1":  # AOTY-57; the fake cookie is just a name, so nothing to revoke
        if not user:
          return 401, {"error": "signed_out"}, []
        out["everywhere"] = True
      return 200, out, [("Set-Cookie", f"{COOKIE}=; Path={base}; Max-Age=0; SameSite=Lax")]
    if path == "api/me" and method == "GET":
      if user == "me-down":  # AOTY-110: sign-in unknown (the session keys can't be read)
        return 503, {"error": "signin_unavailable"}, []
      if not user:
        return 401, {"error": "signed_out", "group_writes": True}, []
      return 200, {"username": user, "group_writes": True}, []
    if path == "api/me/groups" and method == "GET":
      if not user:
        return 401, {"error": "signed_out"}, []
      mine = [{"id": s, "name": g["name"], "member_count": len(g["members"]), "updated_at": int(g["changed_at"])}
              for s, g in self.groups.items() if g["owner"] == user]  # fmt: skip
      return 200, {"groups": mine}, []
    if path == "api/me/memberships" and method == "GET":  # AOTY-49
      if not user:
        return 401, {"error": "signed_out"}, []
      theirs = sorted(({"id": s, "name": g["name"], "owner": g["owner"]} for s, g in self.groups.items()
                       if user in g["members"] and g["owner"] != user), key=lambda x: x["name"].casefold())  # fmt: skip
      return 200, {"groups": theirs, "block_group_adds": user in self.blocked}, []
    if path == "api/me/settings" and method == "PUT":
      if not (ctype or "").lower().startswith("application/json"):
        return 415, {"error": "send content-type: application/json"}, []
      if not user:
        return 401, {"error": "signed_out"}, []
      block = (body or {}).get("block_group_adds")
      if set(body or {}) != {"block_group_adds"} or not isinstance(block, bool):
        return 400, {"error": "bad_settings"}, []
      (self.blocked.add if block else self.blocked.discard)(user)
      return 200, {"block_group_adds": block}, []
    if not path.startswith("api/groups"):
      return None
    parts = path.split("/")[2:]  # after api/groups
    if method == "GET" and len(parts) == 1:
      return (*self.get(parts[0], query), [])
    if method == "POST" and parts[1:] == ["sync"]:  # public, like the real one (AOTY-55)
      if not (ctype or "").lower().startswith("application/json"):
        return 415, {"error": "send content-type: application/json"}, []
      return (*self.visit(parts[0], body), [])
    if method not in ("POST", "PATCH", "DELETE"):
      return 405, {"error": "method not allowed"}, []
    if not (ctype or "").lower().startswith("application/json"):
      return 415, {"error": "send content-type: application/json"}, []
    if not user:
      return 401, {"error": "signed_out"}, []
    now = self.clock()
    if method == "POST" and not parts:
      return (*self.create(user, body, now), [])
    slug = parts[0] if parts else ""
    g = self.groups.get(slug)
    if not g:
      return 404, {"error": "no such group"}, []
    leaving = method == "DELETE" and len(parts) == 3 and parts[1] == "members" and parts[2].lower() == user
    if g["owner"] != user and not leaving:  # anyone may take themselves out (AOTY-49)
      return 403, {"error": "not your group"}, []
    if method == "PATCH" and len(parts) == 1:
      return (*self.rename(slug, body, now), [])
    if method == "DELETE" and len(parts) == 1:
      del self.groups[slug]
      return 204, None, []
    if method == "POST" and parts[1:] == ["members"]:
      return (*self.add(g, user, body, now), [])
    if method == "POST" and parts[1:] == ["theme"]:  # AOTY-76; the restyle is immediate here
      if not themes.valid(body.get("theme")):
        return 400, {"error": "unknown_theme", "themes": sorted(themes.IDS)}, []
      g["theme"] = body["theme"]
      return 200, {"theme": body["theme"]}, []
    if method == "POST" and parts[1:] == ["background"]:  # AOTY-96, the same way
      if not backgrounds.valid(body.get("background")):
        return 400, {"error": "unknown_background", "backgrounds": sorted(backgrounds.IDS)}, []
      g["background"] = body["background"]
      return 200, {"background": body["background"]}, []
    if method == "DELETE" and len(parts) == 3 and parts[1] == "members":
      if g["members"].pop(parts[2].lower(), None) is not None:
        g["changed_at"] = now
      return 204, None, []
    return 404, {"error": "not found"}, []

  def _ready(self, g, now):
    return [m for m, at in g["members"].items() if now - at >= MEMBER_READY_S]

  def get(self, slug, query=None):
    g = self.groups.get(slug)
    if not g:
      return 404, {"error": "no such group"}
    members = sorted(g["members"], key=str.casefold)
    now = self.clock()
    syncing = len(members) if now < g.get("resync_until", 0) else 0
    ready = len(self._ready(g, now))  # no unavailable members here: the rest are waiting (AOTY-160)
    return 200, {"id": slug, "name": g["name"], "owner": g["owner"], "members": members,
                 "ready": ready, "waiting": len(members) - ready, "unavailable": 0, "total": len(members),
                 "syncing": syncing,
                 **({"theme": g["theme"]} if g.get("theme", themes.DEFAULT) != themes.DEFAULT else {}),
                 **({"background": g["background"]} if backgrounds.engine(g.get("background")) else {})}  # fmt: skip

  def visit(self, slug, body=None):
    """POST groups/<slug>/sync: every member re-syncs for RESYNC_S (ready members stay ready),
    then the chart rebuilds. A second visit within GROUP_COOLDOWN_S is a cooldown; paused-* groups
    answer as pause_syncs would."""
    g = self.groups.get(slug)
    if not g:
      return 404, {"error": "no such group"}
    if slug.startswith("paused"):
      return 200, {"queued": 0, "reason": "paused"}
    now = int(self.clock())
    year, all_ = int((body or {}).get("year") or YEAR), bool((body or {}).get("all"))
    if slug == "old-years" and (year != YEAR or all_):  # pause_history (AOTY-163): a past window, whole
      return 200, {"queued": 0, "reason": "history_paused"}
    claims = g.setdefault("claims", {})  # the meta's claim fields, as groups_store keeps them
    field = grp.claim_field(year, all_)
    if grp.claim_refusal(claims, field, now, GROUP_COOLDOWN_S):
      return 200, {"queued": 0, "reason": "cooldown"}
    claims["claims"] = ",".join(str(t) for t in grp.recent_claims(claims, now) + [now])
    claims[field] = claims["last_claim_at"] = now
    g["synced_at"], g["resync_until"] = now, now + RESYNC_S
    n = len(g["members"])
    return 200, {"queued": n, "members": {"queued": n}}

  def create(self, user, body, now):
    name = grp.clean_name(body.get("name"))
    if name is None:
      return 400, {"error": "bad_name", "max": grp.NAME_MAX}
    if name.lower().startswith("too many"):  # AOTY-53's caps
      return 409, {"error": "too_many_groups", "max": 10}
    if name.lower().startswith("paused group"):
      return 503, {"error": "groups_paused"}
    slug = grp.slug_for(name, body.get("slug"))
    if slug is None:
      return 400, {"error": "needs_slug"}
    if slug in self.groups:
      return 409, {"error": "taken"}
    # A new group starts with a random background (AOTY-96); the preview has one engine to pick.
    self.groups[slug] = {"name": name, "owner": user, "members": {user: now}, "changed_at": now,
                         "background": backgrounds.random_engine()}  # fmt: skip
    return 201, {"id": slug, "sync": "queued"}

  def rename(self, slug, body, now):
    name = grp.clean_name(body.get("name"))
    if name is None:
      return 400, {"error": "bad_name", "max": grp.NAME_MAX}
    new = grp.slug_for(name, body.get("slug"))
    if new is None:
      return 400, {"error": "needs_slug"}
    if new != slug and new in self.groups:
      return 409, {"error": "taken"}
    g = self.groups.pop(slug)
    g["name"], g["changed_at"] = name, now
    self.groups[new] = g
    return 200, {"id": new}

  def add(self, g, user, body, now):
    name = str(body.get("username") or "").strip().lower()
    if not USERNAME_RE.match(name):
      return 400, {"error": "invalid username"}
    if name in g["members"]:
      return 200, {"member": name, "added": False}
    if len(g["members"]) >= grp.MAX_MEMBERS:
      return 409, {"error": "full", "max": grp.MAX_MEMBERS}
    if name in self.blocked and name != user:
      return 409, {"error": "cannot_add"}
    for prefix, refusal in ADD_REFUSALS:
      if name.startswith(prefix) and name != user:
        return refusal
    g["members"][name] = now
    g["changed_at"] = now
    sync = "not_queued" if name.startswith("later") else "queued"
    return 201, {"member": name, "added": True, "sync": sync, "status": {"stage": "queued"}}

  # ---- data/groups/<slug>/chart.json ----------------------------------------------------------

  def chart(self, slug, year=None, all_=False):
    """The group's chart.json for (year, all) as the builder would have written it by now, or None (404)."""
    year = year or YEAR
    g = self.groups.get(slug)
    if not g:
      return None
    now = self.clock()
    # The builder's last run: the latest change or member becoming ready that it has caught up with.
    events = [g["changed_at"] + CHART_DELAY_S] + [at + MEMBER_READY_S for at in g["members"].values()]
    if g.get("resync_until"):
      events.append(g["resync_until"] + CHART_DELAY_S)  # the rebuild after a visit's re-syncs
    built = max((e for e in events if e <= now), default=None)
    if built is None:
      return None
    ready = [m for m, at in g["members"].items() if at + MEMBER_READY_S <= built]
    if all_:  # since release: each member's years summed (chart_core.merge_stores)
      stores = {m: chart_core.merge_stores([_store(m, year=y) for y in range(year, YEAR + 1)], year) for m in ready}
    else:
      stores = {m: _store(m, year=year) for m in ready}
    items = {k: {**v, "year": year} for k, v in self.items.items()}  # the albums, released that year
    chart, _ = group_core.build_group_chart(stores, items, group_id=slug, name=g["name"], year=year,
                                            waiting=len(g["members"]) - len(ready), now=int(built),
                                            theme=g.get("theme"), background=g.get("background"))  # fmt: skip
    chart["all"] = all_
    return chart

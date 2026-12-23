"""The API's pure core (AOTY-22): routing, whether to queue a sync, and the status a page polls.

No I/O here (handler.py does it), so the rules are tested directly.

The users row (written by api, sync and the chart builder) carries:
  state              queued (api) | syncing | retrying | done | error | not_found | private (sync)
  sync_requested_at  when the api last queued a sync: drives the cooldown
  sync_started_at    when the sync worker started (sync); last_synced_at is the same instant
  sync_finished_at   when it finished, done or terminal (sync)
  progress           {weeks_done, weeks_total, plays, albums, top_artist, top_album, top_plays}
                     (sync, after every week; albums and top_* count every play, any release year)
  preview            JSON {"wall": [{artist, album, art, fallbacks}]}: a first sync's newest albums
                     for the first-visit cover wall (sync, AOTY-24); removed by the chart builder once
                     a chart ranks anything. It's the user's public recent listening, the same as
                     their Last.fm profile shows, served to anyone who asks for their status.
  chart_built_at, chart_pending, chart_plays, chart_albums, chart_hits   (chart builder)
  all_built_at_<X>, all_ready_<X>, all_albums_<X>, all_pending_<X>, all_hits_<X>
                     a since-release window's own chart (chart builder, AOTY-119/142/146): the
                     window status reads these, never a year's listened chart_* fields
  earliest_year      the earliest release year among the user's dated albums, only ever lowered:
                     the year picker's floor (chart builder, AOTY-116)
  display_name       Last.fm's casing (sync, or api on a new user)
  queue_ticket       the place in line handed out when the api queued the sync (AOTY-26); the
                     sync worker removes it when the sync starts (queue_place)
  theme, theme_set_at  the owner's page theme, a common.themes id, and when they set it (api,
                     AOTY-65); the chart builder copies theme into chart.json
  background, background_set_at  the page's background, a common.backgrounds id (api, AOTY-96): a
                     random engine when the api first queues a new user's sync, then the owner's
                     pick. Absent (every row from before AOTY-96) means none. The chart builder
                     copies it into chart.json.
  block_group_adds   true while the user refuses being added to other people's groups (api,
                     AOTY-49; absent otherwise). Set by PUT me/settings, which may create the row.
"""

import hashlib
import ipaddress
import json
import math
import re
from urllib.parse import parse_qsl, unquote, urlencode

from common import backgrounds, themes
from common import yearfields as yf
from common.config import (
  FIRST_SCROBBLE_YEAR,
  current_year,
  default_year,
  history_years,
  listening_years,  # noqa: F401 (re-exported: api/handler.py; shared with groups, AOTY-160)
  valid_year,
)
from common.lastfm import TOKEN_CODES
from common.username import USERNAME_RE  # noqa: F401 (re-exported: api/handler.py, tools/preview_groups.py)

ACTIVE = frozenset({"queued", "syncing", "retrying"})
FAILED = frozenset({"error", "not_found", "private"})
STUCK_AFTER = 30 * 60  # a sync that hasn't moved this long is dead (OOM, timeout, lost message)
BUILDING_MAX = 5 * 60  # the chart builder runs within seconds of a sync; past this, give up waiting
DATING_FRESH = 10 * 60  # charts rebuild about once a minute while albums resolve
_USER_ROUTE = re.compile(r"api/users/([^/]+)/(sync|status|theme|background)/?")
_CALLBACK_ROUTE = re.compile(r"api/auth/callback/([A-Za-z0-9_-]{1,64})/?")
USER_ACTIONS = frozenset({"sync", "status", "theme", "background"})
# theme and background: the owner's (AOTY-65, AOTY-96)
_USER_METHODS = {"sync": "POST", "status": "GET", "theme": "POST", "background": "POST"}
# Groups (AOTY-48): path -> {method: action}. <id> is the group's slug; <name> a member.
_GROUP_ROUTE = re.compile(r"api/groups/([^/]+)/?")
_MEMBERS_ROUTE = re.compile(r"api/groups/([^/]+)/members/?")
_MEMBER_ROUTE = re.compile(r"api/groups/([^/]+)/members/([^/]+)/?")
_GROUP_SYNC_ROUTE = re.compile(r"api/groups/([^/]+)/sync/?")
_GROUP_THEME_ROUTE = re.compile(r"api/groups/([^/]+)/theme/?")  # the owner's page theme, AOTY-76
_GROUP_BACKGROUND_ROUTE = re.compile(r"api/groups/([^/]+)/background/?")  # the owner's, AOTY-96
_GROUP_METHODS = {"GET": "group_get", "PATCH": "group_rename", "DELETE": "group_delete"}
GROUP_WRITES = frozenset({"group_create", "group_rename", "group_delete", "member_add", "member_remove",
                          "group_theme", "group_background", "my_settings"})  # fmt: skip
# group_sync (AOTY-55) is public like group_get: a visit to a group page syncs its members.
# my_memberships and my_settings (AOTY-49): the groups a person is in, and their block on adds.
GROUP_ACTIONS = GROUP_WRITES | {"group_get", "my_groups", "my_memberships", "group_sync"}
_ME_ROUTES = {"api/me/groups": ("my_groups", "GET"), "api/me/memberships": ("my_memberships", "GET"),
              "api/me/settings": ("my_settings", "PUT")}  # fmt: skip
# Sign-in (AOTY-47): path -> (action, method). Only the callback changes anything on a GET, and
# only after its state check; signout is a JSON-only POST like sync.
_AUTH_ROUTES = {
  "api/auth/start": ("auth_start", "GET"),
  "api/me": ("me", "GET"),
  "api/auth/signout": ("auth_signout", "POST"),
}


def route(method, path, base):
  """(action, arg) for a request. action is health, sync, status, theme, auth_start,
  auth_callback, me, auth_signout, one of GROUP_ACTIONS, method or not_found.

  For sync, status and theme, arg is the username, lowercased but not yet validated (the caller answers
  400 for a bad one). For auth_callback it's the state nonce from the path. For a group route
  it's the group id (lowercased, unvalidated: the caller answers 404 for a bad one), and for
  member_remove (id, username). Otherwise None.
  """
  if not path.startswith(base):
    return "not_found", None
  rest = path[len(base) :]
  if rest == "api/health":
    return ("health", None) if method in ("GET", "HEAD") else ("method", None)
  auth = _AUTH_ROUTES.get(rest.rstrip("/"))
  if auth:
    return (auth[0], None) if method == auth[1] else ("method", None)
  m = _CALLBACK_ROUTE.fullmatch(rest)
  if m:
    return ("auth_callback", m.group(1)) if method == "GET" else ("method", None)
  if rest.startswith("api/groups") or rest.rstrip("/") in _ME_ROUTES:
    return _group_route(method, rest)
  m = _USER_ROUTE.fullmatch(rest)
  if not m:
    return "not_found", None
  action = m.group(2)
  if method != _USER_METHODS[action]:
    return "method", None
  return action, unquote(m.group(1)).strip().lower()


def _part(raw):
  return unquote(raw).strip().lower()


def _group_route(method, rest):
  bare = rest.rstrip("/")
  if bare in _ME_ROUTES:
    action, wanted = _ME_ROUTES[bare]
    return (action, None) if method == wanted else ("method", None)
  if bare == "api/groups":
    return ("group_create", None) if method == "POST" else ("method", None)
  m = _MEMBER_ROUTE.fullmatch(rest)
  if m:
    return (
      ("member_remove", (_part(m.group(1)), _part(m.group(2)))) if method == "DELETE" else ("method", None)
    )
  m = _GROUP_SYNC_ROUTE.fullmatch(rest)
  if m:
    return ("group_sync", _part(m.group(1))) if method == "POST" else ("method", None)
  m = _GROUP_THEME_ROUTE.fullmatch(rest)
  if m:
    return ("group_theme", _part(m.group(1))) if method == "POST" else ("method", None)
  m = _GROUP_BACKGROUND_ROUTE.fullmatch(rest)
  if m:
    return ("group_background", _part(m.group(1))) if method == "POST" else ("method", None)
  m = _MEMBERS_ROUTE.fullmatch(rest)
  if m:
    return ("member_add", _part(m.group(1))) if method == "POST" else ("method", None)
  m = _GROUP_ROUTE.fullmatch(rest)
  if m:
    action = _GROUP_METHODS.get(method)
    return (action, _part(m.group(1))) if action else ("method", None)
  return "not_found", None


def sync_word(status, body):
  """What a member add's sync request did, for its answer (AOTY-48): queued, cooldown,
  in_progress, paused, busy, not_queued (SQS failed) or unavailable."""
  if status == 202:
    return "queued"
  body = body if isinstance(body, dict) else {}
  if body.get("error") == "queue_unavailable":
    return "not_queued"
  return str(body.get("reason") or body.get("error") or "unavailable")


def tally(words):
  """{word: count} of a group sync's per-member sync_words (AOTY-55), in a stable order."""
  out = {}
  for w in sorted(words):
    out[w] = out.get(w, 0) + 1
  return out


# ---- sign-in (AOTY-47) ----------------------------------------------------------------------

LASTFM_AUTH_URL = "https://www.last.fm/api/auth/"
_NEXT_CHARS = re.compile(r"[A-Za-z0-9/_.~%?=&+-]{1,512}")


def safe_next(raw, base):
  """Where a sign-in may land: a path under base, else base itself.

  raw is the already-decoded ?next= value. It must start with base (which starts with "/"), and
  may hold no "//" or backslash (either could make a browser read it as another host), no control
  characters or spaces (header splitting), only URL-safe characters, and at most 512 of them.
  """
  if not isinstance(raw, str) or not raw.startswith(base) or "//" in raw or "\\" in raw:
    return base
  return raw if _NEXT_CHARS.fullmatch(raw) else base


def with_query(path, **params):
  """path with params added to (or replacing in) its query string."""
  head, _, query = path.partition("?")
  pairs = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k not in params]
  return f"{head}?{urlencode(pairs + list(params.items()))}"


def lastfm_auth_url(api_key, public_origin, base, nonce):
  """Last.fm's web-auth page, sending the visitor back to our callback with the nonce in its path.

  The nonce goes in the path, not the query: Last.fm appends ?token=... to cb itself.
  """
  cb = f"{public_origin.rstrip('/')}{base}api/auth/callback/{nonce}"
  return f"{LASTFM_AUTH_URL}?{urlencode({'api_key': api_key, 'cb': cb})}"


def session_username(claims):
  """The username a verified session names, or None if it isn't one the api would accept."""
  u = (claims or {}).get("u")
  return u if isinstance(u, str) and USERNAME_RE.match(u) else None


# Answers for the sync request's metric line (AOTY-41), by status where the body can't tell them
# apart. 503 errors and 200 reasons are already short names.
_STATUS_OUTCOMES = {400: "bad_name", 403: "origin_refused", 404: "unknown_user", 415: "not_json"}


def sync_outcome(status, body, new=False):
  """One word for how a POST sync ended, for the api's EMF line: queued / new_user, a 200
  reason (cooldown, in_progress, paused), a 503 or 429 error (paused, busy, too_many_new,
  lastfm_unavailable, queue_unavailable, unavailable, history_paused, history_limit: AOTY-163), or one
  of _STATUS_OUTCOMES."""
  if status == 202:
    return "new_user" if new else "queued"
  if status in _STATUS_OUTCOMES:
    return _STATUS_OUTCOMES[status]
  body = body if isinstance(body, dict) else {}
  return str(body.get("reason") or body.get("error") or status)


# Sign-in outcomes that only a fault on our side can cause (AOTY-53's AuthFailures, a plain field since AOTY-171):
# the keys or secret unreadable, Last.fm failing for a reason that isn't the token, a name we refuse.
# Anyone can send the callback a bad state, no token or a made-up one, so those never count.
_OUR_AUTH_FAILURES = frozenset({"unavailable", "bad_name"})


def auth_failure(outcome, code=None):
  """True when a sign-in request's outcome (info["auth"]) is a failure of ours, not the visitor's.
  code: the Last.fm error code of a lastfm_failed, or None (a timeout, a network error)."""
  if outcome in _OUR_AUTH_FAILURES:
    return True
  return outcome == "lastfm_failed" and code not in TOKEN_CODES


def client_ip(headers, source_ip, trusted):
  """The viewer's IP for the per-IP limit.

  Only a request that carried kamp.fm's origin secret came through CloudFront (trusted): then the
  viewer is CloudFront-Viewer-Address (ip:port, set by CloudFront, if forwarded), else the last
  X-Forwarded-For entry that isn't the edge itself (requestContext's sourceIp). Anything earlier
  in X-Forwarded-For is whatever the client sent. Untrusted requests (sandbox, or execute-api
  before the lock is enforced) use sourceIp. headers has lowercase names (payload v2).
  """
  if trusted:
    viewer = (headers.get("cloudfront-viewer-address") or "").strip()
    if viewer:
      return viewer.rsplit(":", 1)[0].strip("[]")
    parts = [p.strip() for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]
    if parts and parts[-1] == source_ip:
      parts.pop()
    if parts:
      return parts[-1]
  return source_ip or ""


def ip_limit_key(ip, hour, prefix="ip"):
  """The guard table key counting one IP's new names in one hour. IPv6 is grouped by /64, since
  one subscriber usually holds a whole /64. Hashed: the table never stores an address."""
  try:
    addr = ipaddress.ip_address(ip)
    bucket = str(ipaddress.ip_network(f"{ip}/64", strict=False)) if addr.version == 6 else str(addr)
  except ValueError:
    bucket = ip
  return f"{prefix}#{hashlib.sha256(bucket.encode()).hexdigest()[:16]}#{hour}"


def ip_history_key(ip, hour):
  """The guard table key counting one IP's new names that asked for a past year (AOTY-163)."""
  return ip_limit_key(ip, hour, prefix="iphist")


def history_key(name, hour):
  """The guard table key holding one user's history years queued this hour (AOTY-163)."""
  return f"hist#{name_tag(name)}#{hour}"


def history_cost(row, years, now):
  """The history years among `years` this request would spend the user's hourly allowance on
  (AOTY-163): not the default or current year, not before registration, never synced to the end
  (no sync_finished_at: settled years cost no Last.fm call), and not queued or running already.
  An unknown registration counts from FIRST_SCROBBLE_YEAR (user decision, option A): an older row
  without registered_year would otherwise count from the window's year and never fit."""
  out = []
  for y in history_years(years, now, row.get("registered_year") or FIRST_SCROBBLE_YEAR):
    mine = yf.view(row, y)
    if not mine.get("sync_finished_at") and not _running(mine, now):
      out.append(y)
  return out


def owner_adds_key(owner, hour):
  """The guard table key counting one group owner's member adds in one hour (AOTY-53). Hashed, as
  the per-IP key: the guard table never stores a username."""
  return f"adds#{name_tag(owner)}#{hour}"


def name_tag(name):
  """The short hash of a username that the per-IP set holds."""
  return hashlib.sha256(name.encode()).hexdigest()[:12]


def _last_activity(row):
  return max(row.get("sync_requested_at") or 0, row.get("sync_started_at") or 0)


def _running(row, now, queue_depth=None):
  """A sync is queued or running, and not stuck: a dead one mustn't block the user for good.

  A queued row also counts as live while the sync queue holds messages (queue_depth > 0): in a
  long queue (AOTY-26) a real wait outlasts STUCK_AFTER, and treating it as dead would show the
  page an idle stage and let the next POST queue the user a second time. A row left queued by a
  crash between the update and the send is then freed once the queue drains.
  """
  state = row.get("state")
  if state not in ACTIVE:
    return False
  if now - _last_activity(row) < STUCK_AFTER:
    return True
  return state == "queued" and (queue_depth or 0) > 0


def decide_sync(row, now, cooldown, queue_depth=None):
  """queue, in_progress or cooldown, for a POST sync."""
  if _running(row, now, queue_depth):
    return "in_progress"
  requested = row.get("sync_requested_at") or 0
  if requested and now - requested < cooldown:
    return "cooldown"
  return "queue"


def stage(row, now, queue_depth=None, charted=True):
  """Where the user's update is: queued, reading, error, building, dating or idle.

  charted: whether a chart build follows this sync. Until AOTY-119 only the default year's does, so
  another year's finished sync is idle at once, never "building" a chart that isn't coming.
  """
  state = row.get("state")
  if _running(row, now, queue_depth):
    return "queued" if state == "queued" else "reading"
  if state in FAILED:
    return "error"
  finished, built = row.get("sync_finished_at"), row.get("chart_built_at")
  if charted and finished and (not built or built < finished) and now - finished < BUILDING_MAX:
    return "building"
  if (row.get("chart_pending") or 0) > 0 and built and finished and built >= finished:
    if now - built < DATING_FRESH:
      return "dating"
  return "idle"


def new_plays(row):
  """Plays the last sync found that the current chart doesn't have yet; 0 if none or unknown."""
  if row.get("state") != "done" or row.get("chart_plays") is None:
    return 0
  plays = (row.get("progress") or {}).get("plays") or 0
  return max(0, plays - row["chart_plays"])


_WALL_FIELDS = ("artist", "album", "art")


def preview_wall(raw):
  """The cover wall from the users row's preview JSON; [] when missing or malformed."""
  try:
    wall = json.loads(raw).get("wall") if raw else None
  except (ValueError, AttributeError):
    return []
  if not isinstance(wall, list):
    return []
  out = []
  for w in wall:
    if isinstance(w, dict) and all(isinstance(w.get(k), str) for k in _WALL_FIELDS):
      fallbacks = [u for u in w.get("fallbacks") or [] if isinstance(u, str)]
      out.append({**{k: w[k] for k in _WALL_FIELDS}, "fallbacks": fallbacks})
  return out


WAIT_MIN_SAMPLES = 20  # first syncs timed before a wait is estimated: a guess is worse than none


def queue_place(ticket, queue_depth, counters, concurrency):
  """{position, wait_s?} for a queued user (AOTY-26).

  ticket: the users row's queue_ticket, from the guard table's `queue` item's joined counter.
  counters: that item: started (tickets used up by syncs starting, or burnt by the api), and
  first_syncs / first_sync_seconds (clean first syncs, timed by the sync worker).

  position = tickets still ahead, this one included. SQS FIFO doesn't order across users, so it's
  approximate: it's clamped to 1..queue depth, and the page only shows it going down. wait_s is
  how long until this chart is pressed: whole rounds of `concurrency` syncs at the measured mean.
  """
  depth = max(queue_depth or 0, 1)
  position = max(1, min(ticket - (counters.get("started") or 0), depth))
  out = {"position": position}
  n = counters.get("first_syncs") or 0
  if n >= WAIT_MIN_SAMPLES:
    mean = (counters.get("first_sync_seconds") or 0) / n
    out["wait_s"] = math.ceil(math.ceil(position / max(1, concurrency)) * mean)
  return out


def complete_windows(row):
  """The user's finished charts (AOTY-142), [{year, all}] sorted: each listened year whose
  chart_ready (a yearfields field) is true, and each since-release window whose all_ready_<X> is. From
  the full row, never a year's view. A still-checking page offers one of these."""
  out = [
    {"year": y, "all": False} for y in yf.synced_years(row) if yf.view(row, y).get("chart_ready") is True
  ]
  for k, v in row.items():
    if k.startswith("all_ready_") and k[len("all_ready_") :].isdigit() and v is True:
      out.append({"year": int(k[len("all_ready_") :]), "all": True})
  return sorted(out, key=lambda w: (w["year"], w["all"]))


def status(row, now, cooldown, queue_depth=None, queue=None, concurrency=2, charted=True):
  """The status a page polls: stage, progress and timestamps. No usernames beyond the user's own.

  queue: the guard table's queue counters (queue_place), read only while the user is queued.
  """
  progress = row.get("progress") or {}
  total = row.get("chart_albums")
  pending = row.get("chart_pending") or 0
  requested = row.get("sync_requested_at") or 0
  out = {
    "stage": stage(row, now, queue_depth, charted),
    "display_name": row.get("display_name") or row.get("username"),
    "weeks": {"done": progress.get("weeks_done", 0), "total": progress.get("weeks_total", 0)},
    "scrobbles": progress.get("plays", 0),
    "albums": {
      "checked": max(0, total - pending) if total is not None else None,
      "total": total,
      "hits": row.get("chart_hits"),
    },
    "new_plays": new_plays(row),
    "last_synced_at": row.get("last_synced_at"),
    "finished_at": row.get("sync_finished_at"),
    "chart_built_at": row.get("chart_built_at"),
    "cooldown_until": requested + cooldown if requested and now - requested < cooldown else None,
  }
  if progress.get("top_plays"):
    out["so_far"] = {
      "albums": progress.get("albums", 0),
      "top": {"artist": progress.get("top_artist", ""), "album": progress.get("top_album", ""),
              "plays": progress["top_plays"]},
    }  # fmt: skip
  wall = preview_wall(row.get("preview"))
  if wall:
    out["wall"] = wall
  if out["stage"] == "error":
    out["reason"] = row.get("state")
  # The owner's page theme (AOTY-65), so a page with no chart to carry it yet (a first visit)
  # still shows it. Left out for the default or anything that isn't an allowlisted id.
  theme = row.get("theme")
  if themes.valid(theme) and theme != themes.DEFAULT:
    out["theme"] = theme
  # The page's background (AOTY-96), for the same reason: a first visit shows it before any chart.
  # Left out for none, or anything that isn't an engine.
  background = backgrounds.engine(row.get("background"))
  if background:
    out["background"] = background
  # The account's registration year (AOTY-118): the page opens a year before it on since release.
  registered = row.get("registered_year")
  if isinstance(registered, int) and not isinstance(registered, bool):
    out["registered_year"] = registered
  # The year picker's floor (AOTY-116); absent until an album is dated (the page uses FIRST_YEAR).
  earliest = row.get("earliest_year")
  if isinstance(earliest, int) and not isinstance(earliest, bool) and valid_year(earliest, now):
    out["earliest_year"] = earliest
  ticket = row.get("queue_ticket")
  if out["stage"] == "queued" and ticket is not None and queue is not None:
    out["queue"] = queue_place(ticket, queue_depth, queue, concurrency)
  return out


# ---- any listening year (AOTY-117) ------------------------------------------------------------


class BadYear(ValueError):
  """A sync body or status query with a year the app can't chart."""


def parse_window(year, all_, now):
  """(year, all) from a POST body's or a query's values: the default year when year is absent.
  Raises BadYear for anything that isn't a year from FIRST_YEAR to the current year."""
  if year in (None, ""):
    year = default_year(now)
  elif isinstance(year, str) and year.isdigit():
    year = int(year)
  if not valid_year(year, now):
    raise BadYear(year)
  flag = all_ in (True, 1, "1", "true")
  return year, flag and year < current_year(now)  # the current year's two windows are the same


_SLOWEST = {"queued": 0, "reading": 1, "building": 2, "error": 3, "dating": 4, "idle": 5}


def window_status(statuses, built_at=None, now=None, totals=None):
  """One status for a since-release window: the slowest year's (queued before reading, before
  building), plus years {done, total} (done: idle or dating, and synced at least once).

  built_at, now (AOTY-119): when the window's own chart was last built (the row's all_built_at_<X>).
  Once every year is synced, the window is "building" until that chart is newer than the last
  finish, within BUILDING_MAX, as one year's status is.

  totals (AOTY-146): the window chart's own {albums, pending, hits} (the row's all_albums_<X>,
  all_pending_<X>, all_hits_<X>). albums is the window's, never the slowest year's listened chart's
  (whose hits count albums dated that year, not X): reported only when that chart was built after every
  year's last finish, else all None (the page's "late"), since a build that read part of the window would
  give a false "none". scrobbles sums every year's; so_far (one year's running count) is left out;
  weeks and new_plays stay the slowest year's."""
  items = sorted(statuses.items(), key=lambda kv: (_SLOWEST.get(kv[1]["stage"], 9), -kv[0]))
  done = sum(1 for _, st in items if st["stage"] in ("idle", "dating") and st.get("last_synced_at"))
  slowest = dict(items[0][1])
  slowest["years"] = {"done": done, "total": len(items)}
  # The window's own chart, not one year's listened chart: the page refetches /all when it's newer (AOTY-118).
  slowest["chart_built_at"] = built_at
  slowest["scrobbles"] = sum(st.get("scrobbles") or 0 for _, st in items)
  slowest.pop("so_far", None)
  finishes = [st.get("finished_at") for _, st in items]
  fresh = bool(built_at) and all(finishes) and built_at >= max(finishes)
  total = totals.get("albums") if fresh and totals else None
  if total is None:
    slowest["albums"] = {"checked": None, "total": None, "hits": None}
  else:
    pending = totals.get("pending") or 0
    slowest["albums"] = {"checked": max(0, total - pending), "total": total, "hits": totals.get("hits")}
  if now is not None and done == len(items):
    finished = max((st.get("finished_at") or 0) for _, st in items)
    if finished and (not built_at or built_at < finished) and now - finished < BUILDING_MAX:
      slowest["stage"] = "building"
  return slowest

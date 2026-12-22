"""Preview the user page (AOTY-21) locally, the way kamp.fm serves it.

  .venv/bin/python tools/serve_shell.py                       # http://127.0.0.1:8000/toys/aoty/
  .venv/bin/python tools/serve_shell.py --sample alice        # also writes a synthetic chart
  .venv/bin/python tools/serve_shell.py --proxy staging       # real users: api/ and data/ from kamp.fm
  .venv/bin/python tools/serve_shell.py --proxy sandbox       # a branch's API in sandbox (aws creds)
  aws s3 cp s3://kamp-aoty-sandbox-site/toys/aoty-sandbox/data/users/<u>/2026/chart.json \
    data/shell_preview/users/<u>/2026/chart.json              # or preview a real chart

It builds the shell (scripts/build_shell.py) for the base path, then serves:
  <base>assets/*, <base>index.html      from the build
  <base>data/users/<u>/<year>[/all]/chart.json   from --data (default data/shell_preview/), else 404
  <base>api/users/<u>/{sync,status}     a stand-in API: POST sync starts a pretend 12 s sync
                                        (queued, reading, building, then idle, which bumps the
                                        chart's generated_at so the page repaints in place);
                                        a second POST within 10 min answers "cooldown". The
                                        intro's errors: nobody* (404), lastfm-down, busy-busy,
                                        broken (503s), private-* (a known private profile),
                                        capacity* (new users paused), too-many (the per-IP limit),
                                        throttled (API Gateway's 429). First visits (AOTY-24):
                                        newbie* (the cover wall, then charts that rank nothing,
                                        then fill in), nothing* (no albums from the year),
                                        caller* (a minute in line first, AOTY-26) and crowded*
                                        (throttled status polls that recover). late* (a chart
                                        late behind others, AOTY-143) and latecovers* (tiles, then
                                        the covers swap in place, AOTY-152). history-paused* and
                                        history-max* (AOTY-163) refuse a past year's POST:
                                        pause_history, and the per-user hourly limit. Other names only
                                        get a chart if --data has one. window-making*, -none*,
                                        -stalled*, -late* and -hits* answer a since-release window
                                        (user/<name>/2020/all, AOTY-165; see their block below). With
                                        --proxy, api/ and data/ go to that env instead: kamp.fm
                                        for staging and prod; for sandbox, its execute-api URL
                                        and its site bucket (it has no CloudFront path).
  <base>api/{me,auth/*,groups*}         fake sign-in and groups (AOTY-52, tools/preview_groups.py:
  <base>data/groups/<id>[/<year>[/all]]/chart.json   its docstring lists the special names and seeded groups).
                                        "sign in with last.fm" signs you in as alice;
                                        <base>api/auth/start?as=bob&next=<path> as anyone else.
                                        With --proxy sandbox --sign-in-as NAME, sign-in mints a
                                        real sandbox session for NAME instead (admin credentials).
  <base>api/users/<u>/theme             the owner's page theme (AOTY-65): signed in as <u> (alice
                                        for --sample alice), POST sets the preview chart's theme
                                        at once, as the chart builder's restyle would. A group's
                                        (AOTY-76, groups/<id>/theme) works the same for its owner
                                        (full-house is alice's, bobs-crew bob's).
  any other path under <base>           index.html, as kamp.fm's shell function does
with kamp.fm's Content-Security-Policy, so CSP violations show in the browser console.
data/ is git-ignored, so real charts copied there stay local.
"""

import argparse
import calendar
import subprocess
import http.server
import json
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# tools/ too (AOTY-129): preview_groups sits beside this script, and a module loaded by path (the
# tests' spec_from_file_location) doesn't get its folder on sys.path the way `python tools/x.py` does.
sys.path[:0] = [str(REPO), str(REPO / "tools"), str(REPO / "lambdas"), str(REPO / "lambdas" / "chart"),
                str(REPO / "lambdas" / "api")]  # fmt: skip

import api_core  # noqa: E402
import chart_core  # noqa: E402
import preview_groups  # noqa: E402  (tools/, beside this script)
from common import backgrounds, session, themes  # noqa: E402
from common.config import current_year, default_year, history_years, listening_years  # noqa: E402
from common import yearfields as yf  # noqa: E402
from common.albumkey import album_key, join_key  # noqa: E402
from scripts import build_shell  # noqa: E402

# As served by kamp.fm (response headers policy kamp-aoty-<env>-headers in kamp-site's
# infra/aoty.tf). https://archive.org is CAA's first redirect hop (kamp-site PR #22).
CSP = (
  "default-src 'self'; script-src 'self' https://www.googletagmanager.com; "
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
  "img-src 'self' data: https://lastfm.freetls.fastly.net https://coverartarchive.org https://archive.org "
  "https://*.archive.org "
  "https://*.google-analytics.com https://*.googletagmanager.com; "
  "connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com "
  "https://*.googletagmanager.com; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
)
OUT = REPO / "dist" / "web-preview"
DATA = REPO / "data" / "shell_preview"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript",
         ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png"}  # fmt: skip
# Names the fake API answers specially, so every intro message can be previewed (AOTY-23).
FAKE_OUTCOMES = {
  "nobody": (404, {"error": "unknown user"}),
  "lastfm-down": (503, {"error": "lastfm_unavailable"}),
  "busy-busy": (503, {"error": "busy"}),
  "broken": (503, {"error": "unavailable"}),
  # The guardrails' refusals (AOTY-26): the api's own, and API Gateway's throttle.
  "capacity": (503, {"error": "paused"}),
  "too-many": (429, {"error": "too_many_new"}),
  "throttled": (429, {"message": "Too Many Requests"}),
}


def fake_outcome(name, body=None, now=None):
  """(status, body) for a special preview name, else None. private-* is a known private profile;
  capacity* is new users paused (on the intro and on a chart page). AOTY-163: history-paused* and
  history-max* refuse a POST whose body names a history year (pause_history; the per-user hourly limit,
  with the api's retry_after to the hour's end), and answer this year's like anyone else."""
  if name.startswith(("history-paused", "history-max")):
    now = time.time() if now is None else now
    try:
      year, all_ = api_core.parse_window((body or {}).get("year"), (body or {}).get("all"), int(now))
    except api_core.BadYear:
      return None
    if not history_years(listening_years(year, all_, int(now)), int(now)):
      return None
    if name.startswith("history-paused"):
      return 503, {"error": "history_paused"}
    return 429, {"error": "history_limit", "retry_after": (int(now) // 3600 + 1) * 3600 - int(now)}
  if name.startswith("nobody"):
    return FAKE_OUTCOMES["nobody"]
  if name.startswith("capacity"):
    return FAKE_OUTCOMES["capacity"]
  if name.startswith("private-"):
    return 200, {"queued": False, "reason": "cooldown", "status": {"stage": "error", "reason": "private"}}
  return FAKE_OUTCOMES.get(name)


# The owner's page styles: field -> (its allowlist check, its ids, how a chart carries it).
STYLES = {
  "theme": (themes.valid, themes.IDS, chart_core.with_theme),  # AOTY-65
  "background": (backgrounds.valid, backgrounds.IDS, chart_core.with_background),  # AOTY-96
}


def fake_style(method, name, body, signed_in, data, field):
  """POST users/<name>/theme (AOTY-65) or users/<name>/background (AOTY-96), as the api answers
  them: only the signed-in owner (the preview cookie, api/auth/start?as=<name>), only an
  allowlisted id. The restyle is immediate here: the value goes straight into the preview chart.json."""
  valid, ids, apply = STYLES[field]
  if method != "POST":
    return 405, b'{"error":"method not allowed"}', "application/json"
  if not signed_in:
    return 401, b'{"error":"signed_out"}', "application/json"
  if signed_in.lower() != name:
    return 403, b'{"error":"not_owner"}', "application/json"
  if not valid(body.get(field)):
    return 400, json.dumps({"error": f"unknown_{field}", f"{field}s": sorted(ids)}).encode(), "application/json"
  # Every per-year chart, as the builder's restyle reaches every indexed chart (AOTY-119, AOTY-126).
  files = user_charts(data / "users" / name)
  if not files:
    return 404, b'{"error":"no_chart"}', "application/json"
  for f in files:
    chart = apply(json.loads(f.read_text(encoding="utf-8")), body[field])
    f.write_text(json.dumps(chart), encoding="utf-8")
  return 200, json.dumps({field: body[field]}).encode(), "application/json"


def user_charts(user_dir):
  """A preview user's chart files: data/users/<u>/<year>[/all]/chart.json (no yearless one, AOTY-126)."""
  return sorted(user_dir.glob("[0-9][0-9][0-9][0-9]/chart.json")) + sorted(
    user_dir.glob("[0-9][0-9][0-9][0-9]/all/chart.json")
  )


def default_chart(data, name):
  """The default year's listened chart file, the one a returning user's pretend sync rebuilds."""
  return data / "users" / name / str(preview_groups.YEAR) / "chart.json"


# Real albums with names Last.fm's URLs treat specially (AOTY-43), at the top of the sample, so
# their links can be followed: an edition shown as its root title but linked by its own name, a
# "/", a "+" (encoded twice), a "?", a "#" and an "'".
REAL = [("Taylor Swift", "1989 (Taylor's Version)"), ("AC/DC", "Back in Black"),
        ("+44", "When Your Heart Stops Beating"), ("Why?", "Alopecia"),
        ("Panic! at the Disco", "A Fever You Can't Sweat Out"),  # the 5th is a single, off the chart
        ("Pg.99", "Document #8")]  # fmt: skip


def sample_chart(username, n=120, background="borealis", year=2026):
  """A synthetic chart: n albums, a few singles, a few without covers or with a broken one. It
  starts with a background, as a new page does (AOTY-96). Two older albums (1967, 1994) give it an
  earliest_year, the year picker's floor (AOTY-116)."""
  store = {"version": 1, "year": year, "weeks": {"0": {"plays": {}}}, "albums": {}}
  items = {}
  for i in range(n):
    artist, album = REAL[i] if i < len(REAL) else (f"Sample Artist {i % 23}", f"Sample Album {i:03d}")
    k = join_key(album_key(artist, album))
    store["weeks"]["0"]["plays"][k] = 400 - 3 * i
    # Every 7th album has a Last.fm-style URL that 404s, to exercise the fallback chain.
    image = "https://lastfm.freetls.fastly.net/i/u/300x300/doesnotexist.jpg" if i % 7 == 0 else ""
    store["albums"][k] = {"artist": artist, "album": album, "mbid": "", "image": image}
    items[k] = {"year": year, "tracks": 4 + i % 11, "tracks_type": "Single" if i % 9 == 4 else "Album",
                "rg_mbid": None}  # fmt: skip
  for artist, album, old in (("The Velvet Underground", "The Velvet Underground & Nico", 1967), ("Portishead", "Dummy", 1994)):
    k = join_key(album_key(artist, album))
    store["weeks"]["0"]["plays"][k] = 2
    store["albums"][k] = {"artist": artist, "album": album, "mbid": "", "image": ""}
    items[k] = {"year": old, "tracks": 11, "tracks_type": "Album", "rg_mbid": None}
  now = calendar.timegm((year, 11, 22, 12, 0, 0))
  chart, _ = chart_core.build_chart(store, items, username=username.lower(), display_name=username,
                                    now=now, background=background)  # fmt: skip
  chart_core.with_earliest(chart, chart_core.earliest_year(items, now))
  chart["pending"] = 3
  return chart


FAKE_SYNC_S = (2, 8, 12)  # queued until 2 s, reading until 8 s, building until 12 s, then idle
COOLDOWN = 600
# The fake status goes through the real api_core.status(), from users rows like the ones sync
# and the chart builder write, so the preview can't drift from the API.


def _stamp(uts):
  return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(uts))


PRESIGNUP_YEAR = 2015  # presignup*'s registration year (AOTY-118)


def with_registration(name, status):
  """presignup*'s status carries its registration year, as the real API's does (AOTY-118)."""
  if isinstance(status, dict) and name.lower().startswith("presignup"):
    status["registered_year"] = PRESIGNUP_YEAR
  return status


def fake_status(started, now, chart_file):
  """The status API's answer for a returning user's pretend sync that began at `started` (AOTY-22).

  On reaching idle it stamps the chart's generated_at, so the page sees a newer chart and
  repaints it in place, as it would after a real sync.
  """
  e, s = now - started, int(started)
  q, r, b = FAKE_SYNC_S
  row = {"username": chart_file.parent.parent.name, "sync_requested_at": s, "chart_built_at": s - 3600,
         "chart_plays": 1000, "chart_albums": 120, "chart_pending": 0, "chart_hits": 120}  # fmt: skip
  if chart_file.is_file():  # the row's background and floor are the ones its chart carries (AOTY-96, -116)
    published = json.loads(chart_file.read_text(encoding="utf-8"))
    row["background"] = published.get("background", "none")
    if published.get("earliest_year"):
      row["earliest_year"] = published["earliest_year"]
  if e < q:
    row["state"] = "queued"
    return api_core.status(row, now, COOLDOWN, queue_depth=0)
  row.update(state="syncing", sync_started_at=s + q, last_synced_at=s + q)
  row["progress"] = {"weeks_done": min(4, int((e - q) / (r - q) * 4)), "weeks_total": 4, "plays": 1000}
  if e >= r:
    row.update(state="done", sync_finished_at=s + r)
    row["progress"] = {"weeks_done": 4, "weeks_total": 4, "plays": 1042}
  if e >= b:
    row["chart_built_at"], row["chart_plays"] = s + b, 1042
    if chart_file.is_file():
      chart = json.loads(chart_file.read_text(encoding="utf-8"))
      if chart.get("generated_at") != _stamp(s + b):
        chart["generated_at"] = _stamp(s + b)
        chart_file.write_text(json.dumps(chart), encoding="utf-8")
  return api_core.status(row, now, COOLDOWN)


# ---- first visits (AOTY-24) ---------------------------------------------------------------
#
# newbie*   a new user: queued, reading (the cover wall and running stats), building, then
#           release years checked with charts that rank nothing at first and fill in after.
# nothing*  the same, but none of their albums came out this year: it ends on that message.
# Both serve chart.json from the fake too (nothing is written under --data).
FIRST_S = {"queued": 2, "reading": 16, "building": 18, "dating": 40}  # each stage's end
FIRST_WEEKS, FIRST_ALBUMS, FIRST_PLAYS = 47, 640, 21_500
REBUILD_S = 4  # the chart builder's rebuilds while albums are dated


def first_visit_kind(name):
  # latecovers before late: it starts with it.
  kinds = ("newbie", "nothing", "caller", "crowded", "latecovers", "late")
  return next((k for k in kinds if name.startswith(k)), None)


# caller*   (AOTY-26) a new user who arrives with syncs backed up: CALLER_S seconds in line, the
#           place counting down from #37 with a measured wait, then the newbie flow.
# crowded*  the newbie flow, but the first CROWDED_429S status polls are throttled (API Gateway's
#           429), so the page's back-off can be seen not to give up.
CALLER_S, CALLER_FROM, CROWDED_429S = 60, 37, 2
# late*     (AOTY-143) the sync finished minutes ago but its chart is stuck behind others: idle with no
#           chart for LATE_S seconds ("making your chart", never "couldn't build"), then the chart lands.
LATE_S = 30
# latecovers* (AOTY-152) a chart the builder wrote before its cover lookups: the page loads it with
#           artist-name tiles and covers_pending, the status idle with nothing pending, then the same
#           chart with covers and a later build time lands LATE_COVERS_S seconds after the first load.
LATE_COVERS_S = 8


def _as_newbie(kind, started):
  """A queue preview continues as newbie*, with its clock shifted past the time in line."""
  if kind == "caller":
    return "newbie", started + CALLER_S - FIRST_S["queued"]
  if kind == "crowded":
    return "newbie", started
  return kind, started


def fake_caller_status(started, now, name):
  """In line: a queued row with a ticket, and queue counters that move it up to #1."""
  e = now - started
  ticket = 1000
  row = {"username": name, "state": "queued", "sync_requested_at": int(started), "queue_ticket": ticket}
  counters = {"started": ticket - CALLER_FROM + int(e * CALLER_FROM / CALLER_S),
              "first_syncs": 25, "first_sync_seconds": 25 * 90}  # fmt: skip
  return api_core.status(row, now, COOLDOWN, queue_depth=CALLER_FROM + 3, queue=counters)


def cover_svg(hue):
  """A coloured square cover. width/height as well as the viewBox: Firefox reports naturalWidth 0
  for an SVG with only a viewBox, and the wall's loader (AOTY-66) drops a cover with no width."""
  return (f"<svg xmlns='http://www.w3.org/2000/svg' width='300' height='300' viewBox='0 0 10 10'>"
          f"<defs><linearGradient id='g'><stop offset='0' stop-color='hsl({hue},60%,45%)'/>"
          f"<stop offset='1' stop-color='hsl({(hue + 60) % 360},70%,30%)'/></linearGradient></defs>"
          "<rect width='10' height='10' fill='url(#g)'/></svg>")  # fmt: skip


SLOW_COVER_MAX_MS = 10000


def fake_wall(n=60):
  """Covers for the wall. Most are coloured squares as data: URIs (the CSP allows data:). Since
  AOTY-66 the wall shows only covers that loaded, so these all stay off it:
    - a few with no cover at all
    - a few broken ones, whose only fallback is broken too
  A few arrive late: preview/slow-cover answers after a delay. The URL is relative to the page,
  <base>user/<name>, so it needs no base path here."""
  wall = []
  for i in range(n):
    artist, album = f"Sample Artist {i % 23}", f"Recent Album {i:02d}"
    art, fallbacks, hue = "", [], (i * 47) % 360
    if i % 9 == 4:
      art = "https://lastfm.freetls.fastly.net/i/u/300x300/doesnotexist.jpg"
      fallbacks = ["https://lastfm.freetls.fastly.net/i/u/174s/doesnotexist.jpg"]
    elif i % 13 == 5:
      art = f"../preview/slow-cover?ms={1500 + (i * 97) % 6000}&hue={hue}"
    elif i % 11 != 7:
      art = "data:image/svg+xml," + urllib.parse.quote(cover_svg(hue))
    wall.append({"artist": artist, "album": album, "art": art, "fallbacks": fallbacks})
  return wall


def slow_cover(query):
  """(delay in seconds, SVG bytes) for preview/slow-cover?ms=&hue=: a cover that arrives late."""
  q = dict(urllib.parse.parse_qsl(query))
  try:
    ms = min(max(int(q.get("ms", "2000")), 0), SLOW_COVER_MAX_MS)
    hue = int(q.get("hue", "0")) % 360
  except ValueError:
    ms, hue = 2000, 0
  return ms / 1000, cover_svg(hue).encode()


def _first_hits(kind, e):
  """This-year albums found by e seconds in: none for nothing*, else growing from 4 s into dating."""
  into = e - FIRST_S["building"] - 4
  if kind == "nothing" or into < 0:
    return 0
  return min(120, 6 + int(into * 6))


def _first_built(e):
  """The latest chart build at e seconds: right after building, then every REBUILD_S."""
  b = FIRST_S["building"]
  if e < b:
    return None
  return b + min(int((e - b) // REBUILD_S) * REBUILD_S, FIRST_S["dating"] - b)


def fake_first_status(kind, started, now, name):
  """The status API's answer for a pretend first visit (AOTY-24)."""
  if kind == "latecovers":
    s = int(started)
    row = {"username": name, "sync_requested_at": s - 420, "state": "done", "sync_started_at": s - 410,
           "last_synced_at": s - 410, "sync_finished_at": s - 400, "chart_albums": 40, "chart_hits": 40,
           "chart_pending": 0, "chart_plays": FIRST_PLAYS, "background": "none",
           "chart_built_at": s + (LATE_COVERS_S + 1 if now - started >= LATE_COVERS_S else 0)}  # fmt: skip
    return api_core.status(row, now, COOLDOWN)
  if kind == "late":
    s = int(started)
    row = {"username": name, "sync_requested_at": s - 420, "state": "done", "sync_started_at": s - 410,
           "last_synced_at": s - 410, "sync_finished_at": s - 400}  # past BUILDING_MAX already: idle  # fmt: skip
    if now - started >= LATE_S:
      row.update(chart_built_at=s + LATE_S, chart_albums=FIRST_ALBUMS, chart_hits=12, chart_pending=0,
                 chart_plays=FIRST_PLAYS)  # fmt: skip
    return api_core.status(row, now, COOLDOWN)
  if kind == "caller" and now - started < CALLER_S:
    return fake_caller_status(started, now, name)
  kind, started = _as_newbie(kind, started)
  e, s = now - started, int(started)
  # A new page's random start (AOTY-96), stored from its first sync on. Seeded by the name, so each
  # newbie keeps its engine across polls and different newbies get different ones.
  row = {"username": name, "sync_requested_at": s, "background": backgrounds.random_engine(random.Random(name))}
  if e < FIRST_S["queued"]:
    row["state"] = "queued"
    return api_core.status(row, now, COOLDOWN, queue_depth=3)
  read = min(1.0, (e - FIRST_S["queued"]) / (FIRST_S["reading"] - FIRST_S["queued"]))
  albums = int(FIRST_ALBUMS * read)
  row.update(state="syncing", sync_started_at=s + FIRST_S["queued"], last_synced_at=s + FIRST_S["queued"])
  row["progress"] = {"weeks_done": int(FIRST_WEEKS * read), "weeks_total": FIRST_WEEKS,
                     "plays": int(FIRST_PLAYS * read), "albums": albums, "top_artist": "Sample Artist 3",
                     "top_album": "Most Played So Far", "top_plays": int(212 * read)}  # fmt: skip
  row["preview"] = json.dumps({"wall": fake_wall()})
  if e >= FIRST_S["reading"]:
    row.update(state="done", sync_finished_at=s + FIRST_S["reading"])
  built = _first_built(e)
  if built is not None:
    at = built  # the chart as of its last build
    dated = min(1.0, (at - FIRST_S["building"]) / (FIRST_S["dating"] - FIRST_S["building"]))
    hits = _first_hits(kind, at)
    row.update(chart_built_at=s + built, chart_albums=FIRST_ALBUMS, chart_hits=hits,
               chart_pending=FIRST_ALBUMS - int(FIRST_ALBUMS * dated), chart_plays=FIRST_PLAYS)  # fmt: skip
    if hits:
      row.pop("preview")  # as the chart builder does once a chart ranks anything
  return api_core.status(row, now, COOLDOWN)


def fake_first_chart(kind, started, now, name):
  """chart.json for a pretend first visit: None (404) before the first build, then a chart
  stamped with its build time that ranks this year's albums found so far."""
  if kind == "latecovers":
    return late_covers_chart(started, now, name)
  if kind == "late":
    if now - started < LATE_S:
      return None
    chart = sample_chart(name, n=12)
    chart["generated_at"] = _stamp(int(started) + LATE_S)
    return chart
  kind, started = _as_newbie(kind, started)
  built = _first_built(now - started)
  if built is None:
    return None
  chart = sample_chart(name, n=_first_hits(kind, built))
  chart["generated_at"] = _stamp(int(started) + built)
  chart["pending"] = FIRST_ALBUMS - int(FIRST_ALBUMS * min(1.0, (built - FIRST_S["building"]) / (FIRST_S["dating"] - FIRST_S["building"])))
  return chart


def late_covers_chart(started, now, name):
  """latecovers* (AOTY-152): the chart's first write (tiles, covers_pending) until LATE_COVERS_S, then
  its second (coloured covers, as data: URIs the CSP allows, and a build a second later than the
  status's first stamp would allow), the ranking unchanged."""
  chart = sample_chart(name, n=40, background=None)
  late = now - started >= LATE_COVERS_S
  for i, album in enumerate(chart["albums"]):
    if late:
      album["art"], album["fallbacks"] = "data:image/svg+xml," + urllib.parse.quote(cover_svg((i * 47) % 360)), []
    else:
      album["art"], album["fallbacks"] = "", []  # the artist-name tile
  chart["pending"] = 0
  chart["generated_at"] = _stamp(int(started) + (LATE_COVERS_S + 1 if late else 0))
  if not late:
    chart["covers_pending"] = True
  return chart


# ---- since-release windows (AOTY-165) -----------------------------------------------------------
#
# window-<kind>* answers a window's status (user/<name>/<year>/all), from a users row in the shape the sync
# worker and chart builder write (per-year fields, all_*_<X>) through the real api_core.window_status, the
# way the api handler's _window_status does (tests/test_serve_shell.py keeps them equal). Registered 2015,
# so 2020/all spans 2020..now.
#   window-making*   the default year reads for WINDOW_READ_S, then every year is done with no chart yet:
#                    reading, then building ("making your chart")
#   window-none*     the window's chart is built and has 40 albums, none dated the year: "none"
#   window-stalled*  built, with 12 of its 40 albums still unchecked: "still checking release years"
#   window-late*     finished 20 minutes ago, its chart build older than that finish: no totals, "late"
#   window-hits*     built with 12 hits: the page paints data/users/<name>/<year>/all/chart.json, which
#                    is served once the pretend sync has started
WINDOW_KINDS = ("making", "none", "stalled", "late", "hits")
WINDOW_REGISTERED = 2015
WINDOW_READ_S = 15
WINDOW_ALBUMS, WINDOW_UNCHECKED, WINDOW_HITS = 40, 12, 12


def window_kind(name):
  """The since-release kind of a preview name (window-<kind>...), else None."""
  return next((k for k in WINDOW_KINDS if name.startswith(f"window-{k}")), None)


def window_row(kind, name, year, started, now):
  """The users row for window-<kind>* asked for year/all at `now`, its pretend sync begun at `started`."""
  s, row = int(started), {"username": name, "registered_year": WINDOW_REGISTERED}
  default = default_year(now)
  finished = now - 1200 if kind == "late" else s - 30  # late: past BUILDING_MAX
  for y in api_core.listening_years(year, True, now, WINDOW_REGISTERED):
    end = finished
    if kind == "making" and y == default:
      end = s + WINDOW_READ_S
    values = {"state": "done", "sync_requested_at": end - 20, "sync_started_at": end - 10,
              "last_synced_at": end - 10, "sync_finished_at": end, "progress": {"plays": 1000}}  # fmt: skip
    if kind == "making" and y == default and now < end:
      values.update(state="syncing", sync_requested_at=s, sync_started_at=s, last_synced_at=s)
      values.pop("sync_finished_at")
    row.update(yf.fields(values, y))
  if kind == "late":
    row[f"all_built_at_{year}"] = finished - 300  # a build that read part of the window
  elif kind != "making":
    row[f"all_built_at_{year}"] = finished + 20
    row[f"all_albums_{year}"] = WINDOW_ALBUMS
    row[f"all_pending_{year}"] = WINDOW_UNCHECKED if kind == "stalled" else 0
    row[f"all_hits_{year}"] = WINDOW_HITS if kind == "hits" else 0
  return row


def window_status_of(row, year, now):
  """api_core.window_status over the row, as the api handler's _window_status builds it."""
  years = api_core.listening_years(year, True, now, row.get("registered_year"))
  statuses = {y: api_core.status(yf.view(row, y), now, COOLDOWN, charted=False) for y in years}
  totals = None
  if row.get(f"all_albums_{year}") is not None:
    totals = {k: row.get(f"all_{k}_{year}") for k in ("albums", "pending", "hits")}
  return api_core.window_status(statuses, row.get(f"all_built_at_{year}"), now, totals)


def fake_window_status(kind, started, now, name, year):
  return window_status_of(window_row(kind, name, year, started, int(now)), year, int(now))


def window_chart(kind, started, name, year):
  """window-hits*'s chart for year/all, stamped with the window's build time."""
  chart = sample_chart(name, n=WINDOW_HITS, year=year)
  chart["all"] = True
  chart["generated_at"] = _stamp(int(started) - 10)
  return chart


KAMP = {"prod":"https://kamp.fm/toys/aoty/", "staging": "https://kamp.fm/toys/aoty-staging/"}
PROXIES = ("prod", "sandbox", "staging")


class KampProxy:
  """staging / prod: api/ and data/ both come from kamp.fm."""

  def __init__(self, base_url):
    self.base_url, self.label = base_url, base_url

  def api(self, method, rest, body, ctype, query=""):
    # No sign-in here: Last.fm would send you back to kamp.fm, so writes answer 401.
    return (*forward(self.base_url, method, rest, body, ctype, query), [])

  def data(self, rest):
    return forward(self.base_url, "GET", rest)


class SandboxProxy:
  """sandbox isn't on kamp.fm: api/ goes to its execute-api URL, data/ is read from its site
  bucket with the aws CLI (your credentials), as CloudFront would serve it."""

  def __init__(self, stack):
    self.api_base = f"{stack['api_endpoint']}{stack['base_path']}"
    self.base = None  # the preview's own base path (--base), set by sign_in_as
    self.bucket, self.prefix = stack["site_bucket_name"], stack["s3_key_prefix"]
    self.label = f"{self.api_base} and s3://{self.bucket}/{self.prefix}"
    self.session_name = None  # --sign-in-as: sign-in is simulated here (see SandboxSession)
    self.cookie = None  # the minted session while "signed in"

  @classmethod
  def from_terraform(cls):
    out = subprocess.run(["terraform", f"-chdir={REPO / 'infra' / 'envs' / 'sandbox'}", "output", "-json", "stack"],
                         capture_output=True, text=True)  # fmt: skip
    if out.returncode != 0:
      raise SystemExit(f"can't read sandbox's stack outputs (terraform init there first?):\n{out.stderr}")
    return cls(json.loads(out.stdout))

  def sign_in_as(self, name, base):
    """AOTY-52: Last.fm's sign-in would land on sandbox's own origin, not here, so with
    --sign-in-as the proxy mints a real session for name with sandbox's session_key (read from
    SSM with your admin credentials) and adds it to the api requests it forwards. auth/start
    and auth/signout are answered here; everything else is sandbox's real API."""
    out = subprocess.run(["aws", "ssm", "get-parameter", "--name", "/kamp-aoty/sandbox/session_key",
                          "--with-decryption", "--query", "Parameter.Value", "--output", "text"],
                         capture_output=True, text=True)  # fmt: skip
    if out.returncode != 0:
      raise SystemExit(f"can't read sandbox's session_key (admin credentials?):\n{out.stderr}")
    # Sign-in lands back on this preview, whose base (--base) needn't be sandbox's own.
    self.session_name, self._key, self.base = name.lower(), out.stdout.strip(), base

  def api(self, method, rest, body, ctype, query=""):
    if self.session_name:
      path = rest.rstrip("/")
      if path == "api/auth/start":
        self.cookie = session.new_session(self.session_name, self._key, time.time())
        landing = dict(urllib.parse.parse_qsl(query)).get("next") or self.base
        return 302, b"", "text/plain", [("Location", landing if landing.startswith(self.base) else self.base)]
      if path == "api/auth/signout" and dict(urllib.parse.parse_qsl(query)).get("everywhere") != "1":
        self.cookie = None
        return 200, b'{"signed_out": true}', "application/json", []
      if path == "api/auth/signout":  # everywhere (AOTY-57): sandbox really revokes, then we drop ours
        cookie, self.cookie = f"{session.SESSION_COOKIE}={self.cookie}" if self.cookie else None, None
        return (*forward(self.api_base, method, rest, body, ctype, query, cookie), [])
    cookie = f"{session.SESSION_COOKIE}={self.cookie}" if self.cookie else None
    return (*forward(self.api_base, method, rest, body, ctype, query, cookie), [])

  def data(self, rest):
    out = subprocess.run(["aws", "s3", "cp", f"s3://{self.bucket}/{self.prefix}{rest}", "-", "--only-show-errors"],
                         capture_output=True)  # fmt: skip
    if out.returncode == 0:
      return 200, out.stdout, "application/json"
    err = out.stderr.decode(errors="replace")
    if "404" in err or "NoSuchKey" in err or "Not Found" in err:
      return 404, b"{}", "application/json"
    return 502, json.dumps({"error": err.strip()[:300]}).encode(), "application/json"


def make_proxy(name):
  if name is None:
    return None
  return SandboxProxy.from_terraform() if name == "sandbox" else KampProxy(KAMP[name])


class _NoRedirect(urllib.request.HTTPRedirectHandler):
  def redirect_request(self, *args, **kwargs):
    return None  # a redirect comes back as an HTTPError, passed through like any other answer


_OPENER = urllib.request.build_opener(_NoRedirect)


def forward(target, method, rest, body=b"", ctype=None, query="", cookie=None):
  """(status, body, content type) from the real site for <target><rest>: errors pass through."""
  headers = {"User-Agent": "aoty-serve-shell/1", **({"Content-Type": ctype} if ctype else {}),
             **({"Cookie": cookie} if cookie else {})}  # fmt: skip
  url = f"{target}{rest}{'?' + query if query else ''}"
  req = urllib.request.Request(url, data=body if method != "GET" else None, method=method, headers=headers)
  try:
    with _OPENER.open(req, timeout=30) as r:
      return r.status, r.read(), r.headers.get("Content-Type", "application/json")
  except urllib.error.HTTPError as e:
    return e.code, e.read(), e.headers.get("Content-Type", "application/json")


def handler_for(base, out, data, proxy=None):
  syncs = {}  # username -> when its pretend sync started
  polls = {}  # username -> status polls so far (crowded*'s throttled ones)
  groups = preview_groups.FakeGroups()  # sign-in and groups (AOTY-52)

  class Handler(http.server.BaseHTTPRequestHandler):
    def proxied(self, method, rest, body=b""):
      if rest.startswith("data/"):
        status, payload, ctype = proxy.data(rest)
        return self.send(status, payload, ctype, "no-cache")
      status, payload, ctype, extra = proxy.api(method, rest, body, self.headers.get("Content-Type"), self.query)
      return self.send(status, payload, ctype, "no-store", extra)

    def cookies(self):
      out = {}
      for part in (self.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k:
          out[k] = v
      return out

    def api(self, method, rest, body=b""):
      """A stand-in for the API (AOTY-22): POST sync starts a pretend sync, status follows it.
      Sign-in and groups (AOTY-52) are preview_groups.FakeGroups'."""
      try:
        parsed = json.loads(body or b"{}")
      except ValueError:
        parsed = None
      if not isinstance(parsed, dict):
        return self.send(400, b'{"error":"send a JSON object"}', "application/json")
      query = dict(urllib.parse.parse_qsl(self.query))
      answer = groups.api(method, rest, query, parsed, self.headers.get("Content-Type"), self.cookies(), base)
      if answer is not None:
        status, payload, extra = answer
        raw = b"" if payload is None else json.dumps(payload).encode()
        return self.send(status, raw, "application/json", "no-store", extra)
      parts = rest.split("/")  # api, users, <name>, sync|status|theme|background
      if len(parts) != 4 or parts[:2] != ["api", "users"] or parts[3] not in ("sync", "status", *STYLES):
        return self.send(404, b'{"error":"not found"}', "application/json")
      name, action = parts[2].lower(), parts[3]
      if action in STYLES:
        signed_in = self.cookies().get(preview_groups.COOKIE)
        return self.send(*fake_style(method, name, parsed, signed_in, data, action))
      now = time.time()
      window = None  # (year, all) when a window-* name is asked for a since-release window
      if window_kind(name):
        asked = parsed if method == "POST" else query
        try:
          year_, all_ = api_core.parse_window(asked.get("year"), asked.get("all"), int(now))
          window = (year_, all_) if all_ else None
        except api_core.BadYear:
          return self.send(400, b'{"error":"bad year"}', "application/json")
      special = fake_outcome(name, parsed, now) if action == "sync" and method == "POST" else None
      if special:
        return self.send(special[0], json.dumps(special[1]).encode(), "application/json")
      def status_for(name):
        wkind = window_kind(name)
        if wkind and window:
          return fake_window_status(wkind, syncs[name], now, name, window[0])
        kind = first_visit_kind(name)
        if kind:
          return fake_first_status(kind, syncs[name], now, name)
        status = with_registration(name, fake_status(syncs[name], now, default_chart(data, name)))
        return {**status, "complete": fake_complete(data / "users" / name)}

      if action == "sync" and method == "POST":
        fresh = name not in syncs or now - syncs[name] > COOLDOWN
        if fresh:
          syncs[name] = now
        status = status_for(name)
        if fresh and window:
          body = {"queued": 1, "years": {str(y): "queued" for y in api_core.listening_years(window[0], True, int(now), WINDOW_REGISTERED)},
                  "status": status}  # fmt: skip
        elif fresh:
          body = {"queued": True, "status": status}
        else:
          body = {"queued": False, "reason": "in_progress" if status["stage"] != "idle" else "cooldown",
                  "status": status}  # fmt: skip
        return self.send(202 if fresh else 200, json.dumps(body).encode(), "application/json")
      if action == "status" and method == "GET":
        if name not in syncs:
          # AOTY-110's own-chart check for whoever is signed in: a sample user has a chart, and
          # syncing-* is mid first sync, without either having been visited in this session.
          row = None
          if name.startswith("syncing-"):
            row = {"username": name, "state": "queued", "sync_requested_at": int(now)}
          elif user_charts(data / "users" / name):
            row = {"username": name, "state": "done", "last_synced_at": int(now) - 7200,
                   "sync_finished_at": int(now) - 7000, "chart_built_at": int(now) - 6900}  # fmt: skip
          if row:
            return self.send(200, json.dumps(api_core.status(row, now, COOLDOWN, queue_depth=1)).encode(),
                             "application/json")  # fmt: skip
          return self.send(404, b'{"error":"unknown user"}', "application/json")
        polls[name] = polls.get(name, 0) + 1
        if first_visit_kind(name) == "crowded" and polls[name] <= CROWDED_429S:
          code, body = FAKE_OUTCOMES["throttled"]
          return self.send(code, json.dumps(body).encode(), "application/json")
        return self.send(200, json.dumps(status_for(name)).encode(), "application/json")
      return self.send(405, b'{"error":"method not allowed"}', "application/json")

    def presignup_chart(self, rest):
      """presignup* (AOTY-118): a user who registered in PRESIGNUP_YEAR, with a chart at any
      <year>[/all] path, so a listened year before it previews the rewrite to since release."""
      parts = rest.split("/")  # data, users, <name>, <year>, [all,] chart.json
      if len(parts) not in (5, 6) or parts[1] != "users" or not parts[2].lower().startswith("presignup"):
        return False
      chart = sample_chart(parts[2], year=int(parts[3]) if parts[3].isdigit() else 2026)
      chart["all"] = len(parts) == 6
      self.send(200, json.dumps(chart).encode(), "application/json", "no-cache")
      return True

    def window_chart_file(self, rest):
      """window-hits* (AOTY-165): its since-release chart.json, once the pretend sync has started."""
      parts = rest.split("/")  # data, users, <name>, <year>, all, chart.json
      if len(parts) != 6 or parts[1] != "users" or parts[4:] != ["all", "chart.json"] or not parts[3].isdigit():
        return False
      name = parts[2].lower()
      if window_kind(name) != "hits":
        return False
      chart = window_chart("hits", syncs[name], name, int(parts[3])) if name in syncs else None
      self.send(*((200, json.dumps(chart).encode()) if chart else (404, b"{}")), "application/json", "no-cache")
      return True

    def first_visit_chart(self, rest):
      """Serve chart.json for newbie* / nothing* from the fake: True if this path was one."""
      parts = rest.split("/")  # data, users, <name>[, <year>[, all]], chart.json (AOTY-118)
      if not 4 <= len(parts) <= 6 or parts[-1] != "chart.json" or not first_visit_kind(parts[2].lower()):
        return False
      name = parts[2].lower()
      if first_visit_kind(name) == "latecovers":
        syncs.setdefault(name, time.time())  # its clock starts at the first load: the chart is already there
      chart = fake_first_chart(first_visit_kind(name), syncs[name], time.time(), name) if name in syncs else None
      self.send(*((200, json.dumps(chart).encode()) if chart else (404, b"{}")), "application/json", "no-cache")
      return True

    def write(self, method):
      path, _, self.query = self.path.partition("?")
      body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
      if path.startswith(f"{base}api/"):
        rest = path[len(base) :]
        return self.proxied(method, rest, body) if proxy else self.api(method, rest, body)
      return self.send(405, b"", "text/plain")

    def do_POST(self):
      return self.write("POST")

    def do_PATCH(self):
      return self.write("PATCH")

    def do_DELETE(self):
      return self.write("DELETE")

    def do_PUT(self):  # me/settings (AOTY-49)
      return self.write("PUT")

    def do_GET(self):
      path, _, self.query = self.path.partition("?")
      if not path.startswith(base):
        return self.send(404, b"not under the base path\n", "text/plain")
      rest = path[len(base) :]
      if proxy and (rest.startswith("api/") or rest.startswith("data/")):
        return self.proxied("GET", rest)
      if rest.startswith("api/"):
        return self.api("GET", rest)
      if rest == "preview/slow-cover":  # the first-visit wall's late covers (AOTY-66)
        delay, svg = slow_cover(self.query)
        time.sleep(delay)  # ThreadingHTTPServer: only this request waits
        return self.send(200, svg, "image/svg+xml", "no-store")
      if rest.startswith("data/"):
        if self.window_chart_file(rest):
          return None
        if self.first_visit_chart(rest):
          return None
        if self.presignup_chart(rest):
          return None
        gparts = rest.split("/")  # data, groups, <slug>, [<year>, [all,]] chart.json (AOTY-122)
        window = gparts[3:-1]
        if (len(gparts) >= 4 and gparts[1] == "groups" and gparts[-1] == "chart.json" and gparts[2] in groups.groups
            and (not window or (window[0].isdigit() and len(window[0]) == 4 and window[1:] in ([], ["all"])))):
          chart = groups.chart(gparts[2], int(window[0]) if window else None, window[1:] == ["all"])
          return self.send(*((200, json.dumps(chart).encode()) if chart else (404, b"{}")), "application/json", "no-cache")
        f = data / rest[len("data/") :]
        return self.file(f, "no-cache") if f.is_file() else self.send(404, b"{}", "application/json")
      f = out / rest
      if rest and f.is_file():
        return self.file(f, "public, max-age=31536000, immutable")
      return self.file(out / "index.html", "no-cache")

    def file(self, f, cache, extra=()):
      self.send(200, f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"), cache, extra)

    def send(self, status, body, ctype, cache="no-store", extra=()):
      self.send_response(status)
      for k, v in extra:
        self.send_header(k, v)
      self.send_header("Content-Type", ctype)
      self.send_header("Content-Security-Policy", CSP)
      self.send_header("Cache-Control", cache)
      self.send_header("Content-Length", str(len(body)))
      self.end_headers()
      self.wfile.write(body)

  return Handler


def fake_now(day):
  """Epoch seconds for --now: a date (noon UTC) or a full ISO time."""
  if "T" not in day:
    day += "T12:00:00Z"
  return calendar.timegm(time.strptime(day.replace("Z", ""), "%Y-%m-%dT%H:%M:%S"))


def fake_complete(user_dir):
  """The status's finished charts (AOTY-142), from the preview's per-year chart files: ranked, nothing
  in the top still being checked, no year still waiting."""
  out = []
  for f in sorted(user_dir.glob("[0-9][0-9][0-9][0-9]/**/chart.json")):
    chart = json.loads(f.read_text(encoding="utf-8"))
    if chart.get("pending_top") or chart.get("waiting_years") or not chart.get("rankings", {}).get("album"):
      continue
    out.append({"year": int(f.relative_to(user_dir).parts[0]), "all": f.parent.name == "all"})
  return out


def set_checking_ms(index_html, ms):
  """Put <meta name="aoty-checking-ms"> in the served shell: the still-checking offer (AOTY-142) shows
  after `ms` instead of 30 minutes. Never in a real build."""
  html = index_html.read_text(encoding="utf-8")
  index_html.write_text(html.replace("<meta charset=\"utf-8\">", f'<meta charset="utf-8">\n<meta name="aoty-checking-ms" content="{int(ms)}">', 1), encoding="utf-8")


def set_page_clock(index_html, day):
  """Put <meta name="aoty-now"> in the served shell, which year.js reads as the page's clock."""
  ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(fake_now(day)))
  html = index_html.read_text(encoding="utf-8")
  index_html.write_text(html.replace("<meta charset=\"utf-8\">", f'<meta charset="utf-8">\n<meta name="aoty-now" content="{ts}">', 1), encoding="utf-8")


def main():
  p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  p.add_argument("--base", default="/toys/aoty/")
  p.add_argument("--port", type=int, default=8000)
  p.add_argument("--data", type=Path, default=DATA, help="holds users/<u>/<year>[/all]/chart.json")
  p.add_argument("--sample", metavar="NAME", help="write a synthetic chart for NAME first")
  p.add_argument("--proxy", choices=sorted(PROXIES),
                 help="send api/ and data/ to that environment (real users, real syncs); sandbox "
                      "reads data/ from its bucket with your AWS credentials")  # fmt: skip
  p.add_argument("--sign-in-as", metavar="NAME",
                 help="with --proxy sandbox: 'sign in with last.fm' signs you in as NAME with a real "
                      "session minted from sandbox's session_key (admin credentials), AOTY-52")  # fmt: skip
  p.add_argument("--ga-id", default="",
                 help="send analytics to this GA4 property (AOTY-38). Off kamp.fm every hit has "
                      "debug_mode, so it shows in DebugView and stays out of the reports")  # fmt: skip
  p.add_argument("--now", metavar="YYYY-MM-DD",
                 help="preview another day (AOTY-116): the page's clock (an aoty-now meta in the served shell, "
                      "never in a real build) and the sample charts' year follow it")  # fmt: skip
  p.add_argument("--checking-ms", type=int, metavar="MS",
                 help="show the still-checking offer (AOTY-142) after MS instead of 30 minutes. With --sample, "
                      "user/<sample>/2019 stays still checking, and 2020 is finished")  # fmt: skip
  p.add_argument("--short-host", default="",
                 help="share links on this short host (AOTY-84; only aoty.kamp.fm, with the prod base). "
                      "Off by default: its links lead to prod, where the preview's users don't exist")  # fmt: skip
  args = p.parse_args()
  if args.sign_in_as and args.proxy != "sandbox":
    p.error("--sign-in-as works only with --proxy sandbox")
  build_shell.build(args.base, out=OUT, ga_id=args.ga_id, short_host=args.short_host)
  if args.checking_ms:
    set_checking_ms(OUT / "index.html", args.checking_ms)
  year = 2026
  if args.now:
    now = fake_now(args.now)
    year = default_year(now)
    preview_groups.YEAR = year  # the fake groups' charts follow the clock too
    set_page_clock(OUT / "index.html", args.now)
    print(f"page clock: {args.now} (default year {year}, current {current_year(now)})")
  if args.sample:
    f = default_chart(args.data, args.sample.lower())
    # The per-year paths the page reads (AOTY-118; the only ones since AOTY-126): the default year, a
    # past year and its since-release window.
    for y, all_ in ((year, False), (2020, False), (2020, True)):
      g = args.data / "users" / args.sample.lower() / str(y) / ("all" if all_ else "") / "chart.json"
      g.parent.mkdir(parents=True, exist_ok=True)
      chart = sample_chart(args.sample, year=y)
      chart["all"] = all_
      g.write_text(json.dumps(chart), encoding="utf-8")
    # A past year still being checked (AOTY-142's preview): its top waits on two albums for good.
    g = args.data / "users" / args.sample.lower() / "2019" / "chart.json"
    g.parent.mkdir(parents=True, exist_ok=True)
    g.write_text(json.dumps({**sample_chart(args.sample, year=2019), "pending": 2, "pending_top": 2}), encoding="utf-8")
    print(f"sample chart: {f}")
  proxy = make_proxy(args.proxy)
  if args.sign_in_as:
    proxy.sign_in_as(args.sign_in_as, args.base)
  if proxy:
    print(f"api/ and data/ go to {proxy.label}: syncs are real (the API's cooldown still applies)")
  server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(args.base, OUT, args.data, proxy))
  who = args.sample or "<name>"
  print(f"serving http://127.0.0.1:{args.port}{args.base}user/{who}  (ctrl-c to stop)")
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass


if __name__ == "__main__":
  main()

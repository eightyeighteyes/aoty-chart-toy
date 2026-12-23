"""The chart builder's pure core (AOTY-21): one user's store + albums items -> chart.json.

No I/O here (handler.py does it), so tests and tools/chart_check.py drive it directly.

Inputs:
  store: the sync worker's weeks.json.gz object (lambdas/sync/sync_core.py has the shape).
  items: {key: albums-table item as plain values} for the store's keys that have one, where
    key is common.albumkey.join_key((artist_key, title_key)), the same key the store uses.

Rules (M0's, CLAUDE.md; user decisions 2026-11-22):
  - Only albums whose item says year == the store's year are ranked. The year comes from the
    albums table at build time, never copied into the store, so mb lane corrections show up.
  - One ranking, By Play ("album"): plays / track count, singles left out
    (common.mbmatch.is_single: Album in at any length, Single out, anything else out under 4
    tracks; no count at all counts as a single). Ties: plays, then key. By Track is gone, and with it singles (user, 2026-11-25,
    AOTY-63); By Listener and Weighted equal By Play for one listener, so only groups have them.
  - The ranking is a strict top TOP_N: albums tied with the last one shown are dropped.
  - Covers: the scrobbles' Last.fm image, else album.getInfo's (the handler looks those up for
    shown albums only, cover_lookups), then that image's other sizes, then the Cover Art
    Archive. CAA has no art for many small (e.g. Bandcamp-only) releases, which Last.fm has.

chart.json (CHART_VERSION 1):
  {"version", "username", "display_name", "year", "generated_at", "pending", "pending_top", "top", "featured",
   "albums": [{"artist", "album", "lastfm", "plays", "tracks", "single", "art", "fallbacks": [...]}],
   "rankings": {"album": [[album index, album plays]]},
   "theme"?: the owner's page theme, a common.themes id; absent for the default (AOTY-65),
   "background"?: the page's background, a common.backgrounds engine; absent for none (AOTY-96),
   "earliest_year"?: the earliest release year among the user's dated albums so far, the year
     picker's floor; absent while none is dated (AOTY-116, see earliest_year),
   "all": since release (plays from year to now, summed) or listened that year (AOTY-119),
   "years"?: a since-release chart's listening years, "waiting_years"?: those not synced yet,
   "covers_pending"?: true on a chart written before its cover lookups; the handler sets it, and
     rewrites the chart without it once they're done (AOTY-152)}
albums holds each album once, only if the ranking shows it, by plays. "album" is the root title
shown (base_title); "lastfm" is the Last.fm album name the store kept for the key, which the page
links to (AOTY-43): the root title can be another album's page ("1989 (Taylor's Version)" vs
"1989"). Charts built before AOTY-43 have no "lastfm"; the page links "album" then. Charts built
before AOTY-63 also carry a "track" ranking, which the page ignores.
"""

import time
from collections import Counter

from common import backgrounds, themes
from common.albumkey import base_title
from common.config import FIRST_YEAR, current_year
from common.covers import cover
from common.mbmatch import is_single, needs_tracks

CHART_VERSION = 1
TOP_N = 100
FEATURED_N = 10
MODES = ("album",)
COVER_RETRY_AFTER = 30 * 86400  # re-ask Last.fm about an album it had no cover for
# sync_core.HOT_N (tests check they match): the user's top albums by plays, dated first.
HOT_N = 150


def year_plays(store):
  """{key: plays} over every week in the store (as sync_core.year_plays)."""
  total = Counter()
  for week in store["weeks"].values():
    total.update(week["plays"])
  return {k: n for k, n in total.items() if n > 0}


def pending_keys(plays, items):
  """Keys the user played that have no albums item yet: the mb lane hasn't answered."""
  return sorted(k for k in plays if k not in items)


def counting_keys(plays, items, year):
  """Keys the user played whose item is dated `year` but has never had a track lookup (AOTY-124):
  they can rank once counted, and until then is_single leaves them out. A lookup that found nothing
  stores tracks as null, which counts as done (mbmatch.needs_tracks), so nothing waits on it."""
  return sorted(k for k in plays if needs_tracks(items.get(k)) and items[k].get("year") == year)


def top_keys(plays, n=HOT_N):
  """The user's top n albums by plays: what sync sends to mb-hot (sync_core.split_hot_cold)."""
  return [k for k, _ in sorted(plays.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def pending_top(plays, items, n=HOT_N, hot=None, counting=()):
  """Undated albums among the top n, and those dated the year still waiting on a track count
  (`counting`, AOTY-124). Only these can move a chart much; the cold tail behind them fills in quietly
  (past years' cold counts come from the release dump, AOTY-141), so pages show "still checking" only
  while this is > 0.

  hot (a since-release chart, AOTY-119): the keys sync actually sent to mb-hot, the union of each
  listening year's own top n. An album that's only in the summed top n went cold, so it isn't
  waited on.
  """
  counting = set(counting)
  return sum(1 for k in top_keys(plays, n) if (k not in items or k in counting) and (hot is None or k in hot))


def merge_stores(stores, year):
  """One pseudo-store for a since-release chart of `year` (AOTY-119): each listening year's plays as
  one bucket, so year_plays sums them, and every album's metadata, the first non-empty value of
  each field winning (an image from any year serves them all)."""
  merged = {"version": 1, "year": year, "weeks": {}, "albums": {}}
  for s in stores:
    merged["weeks"][str(s["year"])] = {"plays": year_plays(s)}
    for k, m in s.get("albums", {}).items():
      known = merged["albums"].setdefault(k, {})
      for field, value in m.items():
        if value and not known.get(field):
          known[field] = value
  return merged


def hot_keys(stores, n=HOT_N, years=None):
  """The union of each store's own top n: what sync sent to mb-hot for these listening years.

  years (AOTY-163): the hot years (config.hot_years for the chart's year). Sync sends any other store's
  albums all to mb-cold, so its top isn't counted here, as sync's _queue_for_mb."""
  hot = [s for s in stores if years is None or s["year"] in years]
  return set().union(*(top_keys(year_plays(s), n) for s in hot)) if hot else set()


def year_hits(plays, items, year):
  """How many of the user's played albums are known to be from `year`."""
  return sum(1 for k in plays if (items.get(k) or {}).get("year") == year)


def earliest_year(items, now, known=()):
  """The earliest release year among dated items and any known value, or None (AOTY-116).

  The year picker's floor: the earliest year among the albums a user has played, not their
  signup year. Years outside FIRST_YEAR..the current year are ignored (a bad match or a bad
  value must not move the floor). known: earlier answers, such as the users row's, so a build that
  reads fewer albums never publishes a later floor than one already found.
  """
  top = current_year(now)
  years = [item.get("year") for item in items.values()] + list(known)
  ok = [
    int(y)
    for y in years
    if isinstance(y, (int, float)) and not isinstance(y, bool) and FIRST_YEAR <= y <= top
  ]
  return min(ok) if ok else None


def with_earliest(chart, year):
  """Set chart["earliest_year"], or leave it out while nothing is dated."""
  if year is None:
    chart.pop("earliest_year", None)
  else:
    chart["earliest_year"] = year
  return chart


def track_info(item):
  """What is_single reads: the matched release's track count and its group's type."""
  return {"tracks": item.get("tracks"), "type": item.get("tracks_type")}


def rank(plays, items, year, n=TOP_N):
  """{"album": [(key, plays / tracks)]}, a strict top n."""
  dated = [k for k in plays if (items.get(k) or {}).get("year") == year]
  albums = [k for k in dated if not is_single(track_info(items[k]))]
  by_album = sorted(
    ((k, plays[k] / items[k]["tracks"]) for k in albums), key=lambda kv: (-kv[1], -plays[kv[0]], kv[0])
  )
  return {"album": by_album[:n]}


def shown_keys(store, items, n=TOP_N):
  """The albums a chart shows, by plays."""
  plays = year_plays(store)
  rankings = rank(plays, items, store["year"], n)
  shown = list(dict.fromkeys(k for mode in MODES for k, _ in rankings[mode]))
  return sorted(shown, key=lambda k: (-plays[k], k))


def cover_lookups(shown, store, cache, now):
  """Shown albums that need an album.getInfo cover lookup, in chart order.

  Only albums whose scrobbles carried no cover (the store's "image"), and that the cache
  hasn't answered: a found URL is kept for good, "none" is retried after COVER_RETRY_AFTER.
  cache is {key: {"url": str, "at": uts}}.
  """
  meta = store.get("albums", {})
  out = []
  for k in shown:
    if (meta.get(k) or {}).get("image"):
      continue
    hit = cache.get(k)
    if hit is None or (not hit.get("url") and now - hit.get("at", 0) >= COVER_RETRY_AFTER):
      out.append(k)
  return out


def with_theme(chart, theme):
  """chart with its owner's page theme (AOTY-65) set, or removed for the default or anything that
  isn't a common.themes id. Returns the chart (changed in place)."""
  if themes.valid(theme) and theme != themes.DEFAULT:
    chart["theme"] = theme
  else:
    chart.pop("theme", None)
  return chart


def with_background(chart, background):
  """chart with its page's background (AOTY-96) set, or removed for none or anything that isn't an
  engine now (one since removed shows nothing). Returns the chart (changed in place)."""
  shown = backgrounds.engine(background)
  if shown:
    chart["background"] = shown
  else:
    chart.pop("background", None)
  return chart


def build_chart(store, items, *, username, display_name, now, n=TOP_N, images=None, theme=None,
                background=None, all_=False, years=None, waiting_years=None, hot=None):  # fmt: skip
  """(chart dict, (undated keys, counting keys)) for one user. display_name falls back to the username.

  Pending (AOTY-124): "pending" counts both the undated keys and the counting ones (dated the year,
  no track count yet); "pending_top" is both among the top n (AOTY-141: it counted every counting key
  until past years' cold counts moved to the release dump), so the page says "still checking" while
  its top can still change, rather than showing a short chart as final.

  all_ (AOTY-119): a since-release chart; store is merge_stores' pseudo-store of the listening years
  `years`, and waiting_years the ones not synced yet (the page waits while there are any). hot: the
  keys sent to mb-hot, for pending_top.

  images: {key: cover URL} from album.getInfo, used when the store has no image for a key.
  theme: the users row's theme (AOTY-65), published as "theme" unless it's the default.
  background: the users row's background (AOTY-96), published as "background" when an engine.
  """
  year = store["year"]
  plays = year_plays(store)
  rankings = rank(plays, items, year, n)
  shown = shown_keys(store, items, n)
  index = {k: i for i, k in enumerate(shown)}
  meta = store.get("albums", {})
  images = images or {}
  albums = []
  for k in shown:
    item, m = items[k], meta.get(k, {})
    art, fallbacks = cover(m.get("image") or images.get(k), item.get("rg_mbid"))
    albums.append({
      "artist": m.get("artist") or "",
      "album": base_title(m.get("album") or ""),  # the root album: editions share its key
      "lastfm": m.get("album") or "",  # Last.fm's name, for the album's link (AOTY-43)
      "plays": plays[k],
      "tracks": item.get("tracks"),
      "single": is_single(track_info(item)),
      "art": art,
      "fallbacks": fallbacks,
    })  # fmt: skip
  pending = pending_keys(plays, items)
  counting = counting_keys(plays, items, year)
  chart = {
    "version": CHART_VERSION,
    "username": username,
    "display_name": display_name or username,
    "year": year,
    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
    "pending": len(pending) + len(counting),
    "pending_top": pending_top(plays, items, hot=hot, counting=counting),
    "all": bool(all_),
    "top": n,
    "featured": FEATURED_N,
    "albums": albums,
    "rankings": {mode: [[index[k], round(s, 3)] for k, s in rankings[mode]] for mode in MODES},
  }
  if all_:
    chart["years"] = sorted(years or [])
    if waiting_years:
      chart["waiting_years"] = sorted(waiting_years)
  return with_background(with_theme(chart, theme), background), (pending, counting)

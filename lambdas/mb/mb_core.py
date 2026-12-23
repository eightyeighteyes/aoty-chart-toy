"""The mb lane's pure core (AOTY-19): albums in, albums-table items out. No AWS, no HTTP.

The handler passes in the I/O as callables:

  search(entity, query, limit) -> list | None   one MusicBrainz search; None = failed
  lastfm_tracks(artist, album) -> int | None    Last.fm tracklist length; raises on failure
  year_from_index(album) -> Hit | None          the AOTY-20 release index (common.releaseindex);
                                                may raise, which counts as an index error

and gets back `Result(items, failed, stats)`. An album is either resolved (an item, written
and never looked up again) or failed (nothing written, so a later run retries it). A
confirmed miss is resolved, with year None, exactly like M0's null cache entries.

Lookups follow M0 (aoty.lookup_years, build_page.lookup_releases), so the M0 cold-run set
gets the same answers:
  0. The release index, when there is one. A trusted hit is used: an untrusted one, a
     miss or an error goes on to the live search, because the dump lags (releaseindex). If
     the live search then confirms a miss, an untrusted hit is used after all, and the item
     gets year_source "index_fallback" (AOTY-108): nothing newer turned up, and the phrase
     search misses some joined credits and editions the index matches.
     Past listening years (AOTY-138, user decision 2026-12-19): when every year a key's
     messages name had ended INDEX_FINAL_DAYS before the dump was made, the dump has the album
     if MusicBrainz does under that name, so a miss is final (year_source "index_miss") and an
     untrusted hit no newer than those years, and at least OLD_YEARS old, is used
     ("index_old"), with no live search. Re-checks, and keys whose messages name no year or a
     recent one, keep the rules above.
  1. Year: one release-group search per MB_BATCH_SIZE albums, then one search per miss.
  2. Track count, for albums a chart can rank: `track_years` (the default and current years), an
     album dated a year one of its messages names (hot or cold: AOTY-36, AOTY-124), a track-only
     album, and any album whose stored item already has a count: one release search per
     MB_TRACK_BATCH_SIZE albums, one per miss, then Last.fm's tracklist. A re-check
     (`previous` holds the stored item) keeps the stored count when the release group is
     the same, so correcting a year costs no track lookup.
An album whose year was found but whose track lookup failed is failed as a whole; the
`year_wasted` stat counts how often that costs a repeated year lookup.

Queries use the Last.fm display names; items are keyed by the message's own keys, never
recomputed, because the sync worker looks them up by those exact keys.
"""

import calendar
import time
from dataclasses import dataclass, field

from common.mbmatch import pick_release, pick_release_group, release_clause, rg_clause

MB_BATCH_SIZE = 20  # release groups per search (AOTY-10: fastest of 10/20/40)
INDEX_FINAL_DAYS = 30  # a year that ended this long before the dump was made is final in it (AOTY-138)
OLD_YEARS = 2  # an untrusted hit at least this many years old is used for a past key (AOTY-138)
# A cold past-year album's count waits for the release dump (AOTY-141), but not forever: once its item is
# this old, sync's next weekly re-send gets the live lookup (a null settles one nothing can count).
COLD_LIVE_AFTER_S = 3 * 86400
MB_TRACK_BATCH_SIZE = 10  # releases per search: each album has many editions
RG_LIMIT, RG_RETRY_LIMIT = 100, 25
REL_LIMIT, REL_RETRY_LIMIT = 100, 50


@dataclass
class Result:
  items: dict = field(default_factory=dict)  # key -> albums-table item
  failed: set = field(default_factory=set)  # keys to leave on the queue
  stats: dict = field(default_factory=dict)


def key_of(album):
  return album["artist_key"], album["title_key"]


def is_past(years, dump_time):
  """True when `years` (the listening years a key's messages name) is non-empty and each had ended
  INDEX_FINAL_DAYS before dump_time (the release dump's own date: a stale index never makes a miss
  final). None dump_time: never."""
  if not years or dump_time is None:
    return False
  final = INDEX_FINAL_DAYS * 86400
  return all(dump_time >= calendar.timegm((int(y) + 1, 1, 1, 0, 0, 0)) + final for y in years)


def resolve(albums, *, search, lastfm_tracks, track_years, now, year_from_index=None, previous=None,
            msg_years=None, tracks_only=None, dump_time=None, recheck=None, hot=None):  # fmt: skip
  """Resolve a batch of queue messages (dicts with artist_key, title_key, artist, album, mbid).

  previous: key -> the stored albums-table item (plain values), for re-checked albums.
  msg_years (AOTY-36, AOTY-124): key -> the set of years its messages name (the stores sync was
    reading), from either queue. An album dated one of them gets a track count whatever the year:
    it can rank on that year's chart.
  tracks_only (AOTY-36): key -> the stored item of an album that's dated but has no `tracks`
    (mbmatch.needs_tracks). Its year, release group and type are kept as they are (no index, no
    year search); only the track lookup runs, and the item is written back with the count added.
  dump_time (AOTY-138): when the release index's dump was made (epoch seconds), or None to never
    treat a key as past. recheck: keys with a re-check message in the batch, which are never past.
  hot (AOTY-141): the keys that came from mb-hot. A year a message names gets a live count only for
    those (a year's top 150): the rest wait for the release dump. None: every key, as before.
  """
  unique = {}
  for a in albums:
    unique.setdefault(key_of(a), a)  # the first message for a key wins; order is kept
  albums = list(unique.values())
  previous = previous or {}
  # Ints for the past rule (AOTY-138), strings for the dated-year comparisons below.
  past_years = {k: {int(y) for y in ys} for k, ys in (msg_years or {}).items()}
  msg_years = {k: {str(y) for y in ys} for k, ys in (msg_years or {}).items()}
  recheck = set(recheck or ())
  this_year = time.gmtime(now).tm_year
  tracks_only = tracks_only or {}
  stats = {"albums": len(albums), "index_hits": 0, "index_untrusted": 0, "index_misses": 0,
           "index_errors": 0, "index_fallbacks": 0, "year_wasted": 0, "tracks_reused": 0,
           "tracks_only": 0, "index_final_misses": 0, "index_old_trusted": 0, "index_only": 0}  # fmt: skip
  years, failed = {}, set()

  todo, untrusted, final_miss, old = [], {}, set(), set()
  for a in albums:
    stored = tracks_only.get(key_of(a))
    if stored is not None:
      years[key_of(a)] = {
        "year": str(stored["year"]),
        "id": stored.get("rg_mbid"),
        "type": stored.get("primary_type"),
      }
      stats["tracks_only"] += 1
      continue
    hit, answered = None, False
    if year_from_index:
      try:
        hit = year_from_index(a)
      except Exception:
        stats["index_errors"] += 1
      else:
        answered = True
        stats["index_misses" if hit is None else "index_hits" if hit.trusted else "index_untrusted"] += 1
    k = key_of(a)
    played = past_years.get(k)
    past = answered and k not in recheck and is_past(played, dump_time)
    if hit and hit.trusted:
      years[k] = hit.as_match()
    elif past and hit is None:
      years[k] = {}  # a past year's miss is final (AOTY-138): no live search
      final_miss.add(k)
    elif past and int(hit.year) <= max(played) and int(hit.year) <= this_year - OLD_YEARS:
      years[k] = hit.as_match()  # an old untrusted hit, for an album played no earlier than it
      old.add(k)
    else:
      todo.append(a)
      if hit:
        untrusted[key_of(a)] = hit
  _lookup_years(todo, search, years, failed)
  # A live search that confirms a miss can't beat the index's untrusted hit: nothing newer turned
  # up, and the phrase query misses some credits and titles the index matches (AOTY-108).
  fallbacks = set()
  for k, hit in untrusted.items():
    if years.get(k) == {}:
      years[k] = hit.as_match()
      fallbacks.add(k)
  stats["index_fallbacks"] = len(fallbacks)
  stats["index_final_misses"], stats["index_old_trusted"] = len(final_miss), len(old)
  # Answers no live year search made (AOTY-163), to take out of the lane's rate (infra/README.md, mb-slow).
  stats["index_only"] = len(albums) - stats["tracks_only"] - len(todo)

  tracks = {}
  wanted = {str(y) for y in track_years}

  def wants(a):
    """Track counts are for albums a chart can rank: the default and current years, an album dated
    a year its messages name that came hot (AOTY-141: cold ones wait for the release dump), a
    track-only album, and any album that already has a count (a re-check must never drop one: the
    write replaces the whole item)."""
    k = key_of(a)
    year = (years.get(k) or {}).get("year")
    if not year:
      return False
    if year in wanted or k in tracks_only:
      return True
    if year in msg_years.get(k, ()) and (hot is None or k in hot):
      return True
    return "tracks" in (previous.get(k) or {})

  want_tracks = [a for a in albums if wants(a)]
  for a in want_tracks:
    prev = previous.get(key_of(a))
    if prev and "tracks" in prev and prev.get("rg_mbid") and prev["rg_mbid"] == years[key_of(a)].get("id"):
      tracks[key_of(a)] = {"tracks": prev["tracks"], "type": prev.get("tracks_type"),
                           "source": prev.get("tracks_source")}  # fmt: skip
      stats["tracks_reused"] += 1
  need_tracks = [a for a in want_tracks if key_of(a) not in tracks]
  _lookup_tracks(need_tracks, search, lastfm_tracks, tracks, failed)
  stats["year_wasted"] = sum(1 for a in need_tracks if key_of(a) in failed)

  result = Result(failed=failed, stats=stats)
  for a in albums:
    k = key_of(a)
    if k in failed or k not in years:
      continue
    if k in tracks_only:
      # Only the count is new: the stored year, its source and when it was looked up all stay.
      t = tracks[k]
      result.items[k] = {
        **tracks_only[k],
        "tracks": t["tracks"],
        "tracks_type": t["type"],
        "tracks_source": t["source"],
      }
      continue
    result.items[k] = build_item(a, years[k], tracks.get(k), now)
    if k in fallbacks:
      result.items[k]["year_source"] = "index_fallback"  # findable, should one prove wrong
    elif k in final_miss:
      result.items[k]["year_source"] = "index_miss"  # the index build's stale-miss retry skips these
    elif k in old:
      result.items[k]["year_source"] = "index_old"
  stats.update(
    resolved=len(result.items),
    missed=sum(1 for i in result.items.values() if i["year"] is None),
    failed=len(failed),
  )
  return result


def _lookup_years(albums, search, years, failed):
  """years[key] = pick_release_group's match, or {} for a confirmed miss; failures -> failed."""
  misses = []
  for i in range(0, len(albums), MB_BATCH_SIZE):
    batch = albums[i : i + MB_BATCH_SIZE]
    rgs = search("release-group", " OR ".join(rg_clause(a["artist"], a["album"]) for a in batch), RG_LIMIT)
    for a in batch:
      match = pick_release_group(a["artist"], a["album"], rgs or [])
      if match:
        years[key_of(a)] = match
      else:
        misses.append(a)  # a failed batch retries every album on its own, as in M0

  # A batch can miss an album whose near-misses crowded it out of the results, so give each
  # miss its own search before concluding there's no match.
  for a in misses:
    rgs = search("release-group", rg_clause(a["artist"], a["album"]), RG_RETRY_LIMIT)
    if rgs is None:
      failed.add(key_of(a))
    else:
      years[key_of(a)] = pick_release_group(a["artist"], a["album"], rgs) or {}


def _lookup_tracks(albums, search, lastfm_tracks, tracks, failed):
  """tracks[key] = {"tracks", "type", "source"}; failures -> failed."""
  misses = []
  for i in range(0, len(albums), MB_TRACK_BATCH_SIZE):
    batch = albums[i : i + MB_TRACK_BATCH_SIZE]
    rels = search("release", " OR ".join(release_clause(a["artist"], a["album"]) for a in batch), REL_LIMIT)
    for a in batch:
      info = pick_release(a["artist"], a["album"], rels or [])
      if info:
        tracks[key_of(a)] = {**info, "source": "musicbrainz"}
      else:
        misses.append(a)

  for a in misses:
    rels = search("release", release_clause(a["artist"], a["album"]), REL_RETRY_LIMIT)
    if rels is None:
      failed.add(key_of(a))
      continue
    info = pick_release(a["artist"], a["album"], rels)
    if info:
      tracks[key_of(a)] = {**info, "source": "musicbrainz"}
      continue
    try:
      count = lastfm_tracks(a["artist"], a["album"])
    except Exception:
      failed.add(key_of(a))
      continue
    tracks[key_of(a)] = {"tracks": count, "type": None, "source": "lastfm" if count else None}


def build_item(album, rg, tracks, now):
  """The albums-table item, as plain Python (the handler converts it to DynamoDB types).

  year is an int, or None for a confirmed miss. tracks / tracks_type / tracks_source exist
  only for target-year albums: tracks_type is the matched release's group type, which is
  what the singles rule reads (common.mbmatch.is_single).
  """
  item = {
    "artist_key": album["artist_key"],
    "title_key": album["title_key"],
    "artist": album.get("artist", ""),
    "album": album.get("album", ""),
    "year": int(rg["year"]) if rg.get("year") else None,
    "rg_mbid": rg.get("id") or None,
    "primary_type": rg.get("type"),
    "lastfm_mbid": album.get("mbid") or None,
    "looked_up_at": int(now),
  }
  if tracks is not None:
    item.update(tracks=tracks["tracks"], tracks_type=tracks["type"], tracks_source=tracks["source"])
  return item

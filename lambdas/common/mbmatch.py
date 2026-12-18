"""MusicBrainz matching rules shared by M0 (aoty.py, build_page.py) and the mb Lambda (AOTY-19).

Pure functions over MusicBrainz search results: no I/O, standard library only. M0 re-exports
these under their old names, so the two can't drift. The lessons behind each rule are in
CLAUDE.md ("MusicBrainz — hard-won lessons").
"""

from common.albumkey import base_title, norm

# Singles are left out of the per-album rankings (user decision 2026-11-20). A release group
# typed Album is in at any length and one typed Single is out; anything else (EP, Other,
# Broadcast, or untyped: a Last.fm fallback count) is out under MIN_ALBUM_TRACKS (AOTY-82).
MIN_ALBUM_TRACKS = 4

TYPE_RANK = {"Album": 0, "EP": 1}
STATUS_RANK = {"Official": 0}


def lucene_escape(s):
  """Escape chars that would break a quoted Lucene phrase (e.g. an album with a " in it)."""
  return s.replace("\\", "\\\\").replace('"', '\\"')


def rg_clause(artist, album):
  """One album's clause in a release-group search (query with the edition-stripped title)."""
  e = lucene_escape
  return f'(artist:"{e(artist)}" AND releasegroup:"{e(base_title(album))}")'


def release_clause(artist, album):
  """One album's clause in a release search (for track counts)."""
  e = lucene_escape
  return f'(artist:"{e(artist)}" AND release:"{e(base_title(album))}")'


def credit_names(entity):
  """Every way the entity's artist credit can be read: the joined credit and each name."""
  credits = entity.get("artist-credit", [])
  joined = "".join(c.get("name", "") + c.get("joinphrase", "") for c in credits)
  return {norm(joined)} | {norm(c.get("name", "")) for c in credits}


def _drop_the(name):
  """A normalized name without a leading "the ", or None when nothing would be left but "the"."""
  if name.startswith("the "):
    rest = name[4:]
    return rest if rest and rest != "the" else None
  return name or None


def artist_tier(artist, entity):
  """How a MusicBrainz credit matches a Last.fm artist: 0 exactly, 1 but for a leading "The" (on
  either side), None not at all.

  MusicBrainz credits "The Pictish Trail" where Last.fm has "Pictish Trail" (AOTY-107), and the
  phrase search finds it. Callers sort on this before the title, so an exact credit always beats a
  "The" one: picking another band is a worse error than picking an edition. Aliases aren't matched:
  search results don't carry them.
  """
  want = norm(artist)
  names = credit_names(entity)
  if want in names:
    return 0
  loose = _drop_the(want)
  if loose and loose in {_drop_the(n) for n in names}:
    return 1
  return None


def title_tier(album, title):
  """How a MusicBrainz title matches a Last.fm one: 0 exactly, 1 edition-stripped, None not at all.

  Callers sort on this first, so an exact match always beats a stripped one. Without that,
  "1989 (Taylor's Version)" (stripped to "1989") took the 2014 "1989" release group's year
  over its own 2023 one. Deluxe editions still resolve to the original: MusicBrainz keeps them
  in the original release group, under the original title.
  """
  have = norm(title)
  if have == norm(album):
    return 0
  if have == norm(base_title(album)):
    return 1
  return None


def pick_release_group(artist, album, release_groups):
  """{"year", "id", "type"} of the release group matching this artist + title, or None.

  A search hit is not a match: the phrase "1989" also hits "1989 [nightcore]", so compare
  the titles ourselves. An exact credit beats a "The" one (artist_tier), then an exact title
  beats an edition-stripped one (title_tier); then, when several match (an album and a
  same-named single, say), prefer Album, then EP, then the earliest date.
  """
  matches = []
  for i, rg in enumerate(release_groups):
    date = rg.get("first-release-date", "")
    if len(date) < 4:
      continue
    tier = title_tier(album, rg.get("title", ""))
    if tier is None:
      continue
    who = artist_tier(artist, rg)
    if who is None:
      continue
    # i breaks exact ties in search order, so the dicts below never get compared.
    matches.append((who, tier, TYPE_RANK.get(rg.get("primary-type"), 2), date, i, rg))
  if not matches:
    return None
  *_, date, _, rg = min(matches)
  return {"year": date[:4], "id": rg.get("id", ""), "type": rg.get("primary-type") or None}


def pick_year(artist, album, release_groups):
  """Year (a string) of the release group matching this artist + title, or None."""
  match = pick_release_group(artist, album, release_groups)
  return match["year"] if match else None


def pick_release(artist, album, releases):
  """{"tracks", "type"} of the release matching this artist + title, or None.

  Same matching rule as pick_release_group (artist tier, then title tier). Among matches,
  prefer Official, then a release group typed Album > EP > other, then the earliest date,
  which is usually the standard edition rather than a later deluxe.
  """
  matches = []
  for rel in releases:
    count = rel.get("track-count")
    if not count:
      continue
    tier = title_tier(album, rel.get("title", ""))
    if tier is None:
      continue
    who = artist_tier(artist, rel)
    if who is None:
      continue
    rg_type = rel.get("release-group", {}).get("primary-type")
    matches.append(
      (
        who,
        tier,
        STATUS_RANK.get(rel.get("status"), 1),
        TYPE_RANK.get(rg_type, 2),
        rel.get("date") or "9999",
        count,
        rg_type or "",
      )
    )
  if not matches:
    return None
  *_, tracks, rg_type = min(matches)
  return {"tracks": tracks, "type": rg_type or None}


def is_single(info):
  """A Single is out and an Album is in at any length (The Necks, Dopesmoker). Every other type
  (EP, Other, Broadcast) and an untyped Last.fm fallback count is out under MIN_ALBUM_TRACKS:
  a 1-track remix EP or a 1-track "(acoustic)" typed Other otherwise scored a whole album's
  plays from one play (AOTY-82)."""
  if not info["tracks"]:
    return True  # no count: can't be scored per album
  if info["type"] == "Album":
    return False
  if info["type"] == "Single":
    return True
  return info["tracks"] < MIN_ALBUM_TRACKS


def needs_tracks(item):
  """An albums-table item that's dated but has never had a track lookup (AOTY-36): its year isn't
  null and it has no `tracks` attribute at all. A lookup that found nothing stores tracks as null,
  which counts as done (is_single reads it as a single), so such an album is never re-sent."""
  return bool(item) and item.get("year") is not None and "tracks" not in item

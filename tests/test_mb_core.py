"""The mb lane's pure core (lambdas/mb/mb_core.py): lookups in M0's order, items, failures."""

import calendar

import pytest

import mb_core as core
from common.mbmatch import is_single
from common.releaseindex import Hit

NOW = 1_795_000_000


def msg(artist, album, artist_key=None, title_key=None, mbid=""):
  return {
    "artist_key": artist_key or artist.lower(),
    "title_key": title_key or album.lower(),
    "artist": artist,
    "album": album,
    "mbid": mbid,
  }


def rg(title, date, type_="Album", artist="Artist", id_="rg"):
  return {
    "id": id_,
    "title": title,
    "first-release-date": date,
    "primary-type": type_,
    "artist-credit": [{"name": artist, "joinphrase": ""}],
  }


def rel(title, tracks, type_="Album", artist="Artist", date="2026-01-01"):
  return {
    "title": title,
    "status": "Official",
    "date": date,
    "track-count": tracks,
    "release-group": {"primary-type": type_},
    "artist-credit": [{"name": artist, "joinphrase": ""}],
  }


class FakeMB:
  """Answers searches from a list of (entity, predicate on the query, results or None)."""

  def __init__(self, *rules):
    self.rules, self.calls = list(rules), []

  def __call__(self, entity, query, limit):
    self.calls.append((entity, query, limit))
    for ent, match, results in self.rules:
      if ent == entity and match(query):
        return results
    return []


def has(text):
  return lambda q: text in q


def single(text):
  """Only an individual search (one clause) for this title."""
  return lambda q: text in q and " OR " not in q


def resolve(albums, mb, lastfm=lambda a, b: None, **kw):
  return core.resolve(albums, search=mb, lastfm_tracks=lastfm, track_years={2026}, now=NOW, **kw)


def test_target_year_album_gets_year_ids_and_tracks_in_two_batched_searches():
  mb = FakeMB(
    ("release-group", has("X"), [rg("X", "2026-03-01", id_="rg-x")]),
    ("release", has("X"), [rel("X", 9)]),
  )
  out = resolve([msg("Artist", "X")], mb)
  assert out.failed == set()
  assert out.items[("artist", "x")] == {
    "artist_key": "artist",
    "title_key": "x",
    "artist": "Artist",
    "album": "X",
    "year": 2026,
    "rg_mbid": "rg-x",
    "primary_type": "Album",
    "lastfm_mbid": None,
    "looked_up_at": NOW,
    "tracks": 9,
    "tracks_type": "Album",
    "tracks_source": "musicbrainz",
  }
  assert [c[0] for c in mb.calls] == ["release-group", "release"]


def test_every_year_in_track_years_gets_tracks_and_others_dont():
  # AOTY-116: in January the lane counts tracks for last year (the default) and the new year.
  mb = FakeMB(
    ("release-group", has("Old"), [rg("Old", "1999-03-01", id_="rg-o")]),
    ("release-group", has("Last"), [rg("Last", "2026-03-01", id_="rg-l")]),
    ("release-group", has("New"), [rg("New", "2027-01-09", id_="rg-n")]),
    ("release", has("Last"), [rel("Last", 8)]),
    ("release", has("New"), [rel("New", 11)]),
  )
  albums = [msg("Artist", "Old"), msg("Artist", "Last"), msg("Artist", "New")]
  out = core.resolve(albums, search=mb, lastfm_tracks=lambda a, b: None, track_years={2026, 2027}, now=NOW)
  assert out.items[("artist", "last")]["tracks"] == 8
  assert out.items[("artist", "new")]["tracks"] == 11
  assert "tracks" not in out.items[("artist", "old")]


def test_a_the_credit_is_dated_with_its_tracks(mb_fixture):
  # AOTY-107: both searches come back credited "The Pictish Trail" for Last.fm's "Pictish Trail".
  groups = [{**g, "id": "d0e6faf1"} for g in mb_fixture("rg_pictish_trail_life_slime")]
  mb = FakeMB(
    ("release-group", has("Life Slime"), groups),
    ("release", has("Life Slime"), mb_fixture("rel_pictish_trail_life_slime")),
  )
  item = resolve([msg("Pictish Trail", "Life Slime")], mb).items[("pictish trail", "life slime")]
  assert (item["year"], item["rg_mbid"], item["tracks"], item["tracks_source"]) == (
    2026,
    "d0e6faf1",
    10,
    "musicbrainz",
  )


def test_other_years_get_no_track_lookup():
  mb = FakeMB(("release-group", has("Old"), [rg("Old", "1994-05-10")]))
  out = resolve([msg("Artist", "Old")], mb)
  assert out.items[("artist", "old")]["year"] == 1994
  assert "tracks" not in out.items[("artist", "old")]
  assert [c[0] for c in mb.calls] == ["release-group"]


def test_twenty_albums_share_one_search_and_the_21st_gets_the_next():
  albums = [msg("Artist", f"T{i:02}") for i in range(21)]
  mb = FakeMB(("release-group", lambda q: True, [rg(f"T{i:02}", "1990") for i in range(21)]))
  resolve(albums, mb)
  rg_calls = [c for c in mb.calls if c[0] == "release-group"]
  assert len(rg_calls) == 2 and rg_calls[0][1].count(" OR ") == 19 and rg_calls[0][2] == 100


def test_a_batch_miss_gets_its_own_search_before_it_is_a_confirmed_miss():
  mb = FakeMB(("release-group", single("Gone"), []), ("release-group", has("Here"), [rg("Here", "1999")]))
  out = resolve([msg("Artist", "Here"), msg("Artist", "Gone")], mb)
  assert out.items[("artist", "gone")]["year"] is None  # confirmed miss: written, year null
  assert out.items[("artist", "gone")]["rg_mbid"] is None
  assert ("release-group", '(artist:"Artist" AND releasegroup:"Gone")', 25) in mb.calls
  assert out.stats["missed"] == 1


def test_a_failed_individual_search_is_failed_not_a_miss():
  mb = FakeMB(("release-group", single("Gone"), None), ("release-group", has("Here"), [rg("Here", "1999")]))
  out = resolve([msg("Artist", "Here"), msg("Artist", "Gone")], mb)
  assert out.failed == {("artist", "gone")}
  assert ("artist", "gone") not in out.items
  assert ("artist", "here") in out.items


def test_a_failed_batch_retries_every_album_on_its_own():
  mb = FakeMB(
    ("release-group", has(" OR "), None),
    ("release-group", single("A1"), [rg("A1", "1990")]),
    ("release-group", single("A2"), [rg("A2", "1991")]),
  )
  out = resolve([msg("Artist", "A1"), msg("Artist", "A2")], mb)
  assert {k: i["year"] for k, i in out.items.items()} == {("artist", "a1"): 1990, ("artist", "a2"): 1991}


def test_track_miss_falls_back_to_lastfm():
  mb = FakeMB(("release-group", has("X"), [rg("X", "2026")]), ("release", has("X"), []))
  out = resolve([msg("Artist", "X")], mb, lastfm=lambda a, b: 7)
  item = out.items[("artist", "x")]
  assert (item["tracks"], item["tracks_type"], item["tracks_source"]) == (7, None, "lastfm")


def test_no_count_anywhere_is_resolved_with_tracks_none():
  mb = FakeMB(("release-group", has("X"), [rg("X", "2026")]), ("release", has("X"), []))
  item = resolve([msg("Artist", "X")], mb).items[("artist", "x")]
  assert (item["tracks"], item["tracks_source"]) == (None, None)


def test_track_lookup_failure_fails_the_whole_album_and_counts_the_wasted_year():
  def boom(a, b):
    raise RuntimeError("Last.fm down")

  mb = FakeMB(("release-group", has("X"), [rg("X", "2026")]), ("release", has("X"), []))
  out = resolve([msg("Artist", "X")], mb, lastfm=boom)
  assert out.failed == {("artist", "x")} and out.items == {}
  assert out.stats["year_wasted"] == 1

  mb = FakeMB(("release-group", has("X"), [rg("X", "2026")]), ("release", single("X"), None))
  assert resolve([msg("Artist", "X")], mb).failed == {("artist", "x")}


def test_tracks_type_is_the_matched_release_groups_type_for_the_singles_rule(mb_fixture):
  mb = FakeMB(
    ("release-group", has("Dopesmoker"), [rg("Dopesmoker", "2026", "Album", artist="Sleep")]),
    ("release", has("Dopesmoker"), mb_fixture("rel_sleep_dopesmoker")),
  )
  item = resolve([msg("Sleep", "Dopesmoker")], mb).items[("sleep", "dopesmoker")]
  assert (item["tracks"], item["tracks_type"]) == (2, "Album")


def test_items_use_the_messages_keys_never_recomputed():
  # Sync's album_key falls back to the casefolded name for all-punctuation titles; recomputing
  # with norm() would give "" and a key the sync worker never asks for.
  mb = FakeMB(("release-group", has("!!!"), [rg("!!!", "1999", artist="!!!")]))
  out = resolve([msg("!!!", "!!!", artist_key="!!!", title_key="!!!")], mb)
  assert list(out.items) == [("!!!", "!!!")]


def test_duplicate_messages_are_looked_up_once():
  mb = FakeMB(("release-group", has("X"), [rg("X", "1999")]))
  out = resolve([msg("Artist", "X"), msg("Artist", "X")], mb)
  assert len(out.items) == 1 and mb.calls[0][1].count("releasegroup:") == 1


def hit(year, trusted=True, id_="rg-i", type_="Album"):
  return Hit(year=year, id=id_, type=type_, trusted=trusted)


def test_index_hit_skips_the_year_search_but_not_the_track_lookup():
  mb = FakeMB(("release", has("X"), [rel("X", 11)]))
  out = resolve([msg("Artist", "X")], mb, year_from_index=lambda a: hit("2026"))
  assert [c[0] for c in mb.calls] == ["release"]
  item = out.items[("artist", "x")]
  assert (item["tracks"], item["year"], item["rg_mbid"]) == (11, 2026, "rg-i")
  assert out.stats["index_hits"] == 1


def test_an_untrusted_index_hit_goes_to_the_live_search():
  # The dump's 2025 single "X"; MusicBrainz already has the 2026 album.
  mb = FakeMB(("release-group", has("X"), [rg("X", "2026-03-01", id_="rg-album")]), ("release", has("X"), []))
  out = resolve(
    [msg("Artist", "X")], mb, year_from_index=lambda a: hit("2025", trusted=False, type_="Single")
  )
  assert out.items[("artist", "x")]["year"] == 2026 and out.items[("artist", "x")]["rg_mbid"] == "rg-album"
  assert (out.stats["index_hits"], out.stats["index_untrusted"]) == (0, 1)


def test_a_live_miss_falls_back_to_the_untrusted_index_hit():
  # AOTY-108: the phrase search can't find "APT." under "Rosé, Bruno Mars"; the index can. A
  # confirmed live miss means nothing newer turned up, so the index's answer is stored.
  mb = FakeMB(("release-group", has("APT"), []))
  out = resolve([msg("Rosé, Bruno Mars", "APT.")], mb,
                year_from_index=lambda a: hit("2024", trusted=False, id_="rg-apt", type_="Single"))  # fmt: skip
  item = next(iter(out.items.values()))
  assert (item["year"], item["rg_mbid"], item["primary_type"]) == (2024, "rg-apt", "Single")
  assert item["year_source"] == "index_fallback"
  assert "tracks" not in item  # not the target year
  assert (out.stats["index_fallbacks"], out.stats["missed"]) == (1, 0)


def test_a_live_match_beats_the_untrusted_hit_and_isnt_a_fallback():
  mb = FakeMB(
    ("release-group", has("X"), [rg("X", "2026-03-01", id_="rg-live")]), ("release", has("X"), [rel("X", 9)])
  )
  out = resolve(
    [msg("Artist", "X")], mb, year_from_index=lambda a: hit("2025", trusted=False, type_="Single")
  )
  item = out.items[("artist", "x")]
  assert item["rg_mbid"] == "rg-live" and "year_source" not in item
  assert out.stats["index_fallbacks"] == 0


def test_a_failed_live_search_stays_failed_with_no_fallback():
  mb = FakeMB(("release-group", has("X"), None))
  out = resolve([msg("Artist", "X")], mb, year_from_index=lambda a: hit("2025", trusted=False, type_="EP"))
  assert out.failed == {("artist", "x")} and not out.items
  assert out.stats["index_fallbacks"] == 0


def test_a_target_year_fallback_gets_tracks_and_the_singles_rule_decides():
  # Typed Single in the index: it still gets a track lookup, and is_single keeps it off the chart.
  mb = FakeMB(("release-group", has("X"), []), ("release", has("X"), [rel("X", 2, type_="Single")]))
  out = resolve(
    [msg("Artist", "X")], mb, year_from_index=lambda a: hit("2026", trusted=False, type_="Single")
  )
  item = out.items[("artist", "x")]
  assert (item["year"], item["tracks"], item["tracks_type"], item["year_source"]) == (
    2026,
    2,
    "Single",
    "index_fallback",
  )
  assert is_single({"tracks": item["tracks"], "type": item["tracks_type"]})


def test_trusted_hits_carry_no_year_source():
  mb = FakeMB(("release", has("X"), [rel("X", 11)]))
  item = resolve([msg("Artist", "X")], mb, year_from_index=lambda a: hit("2026")).items[("artist", "x")]
  assert "year_source" not in item


def test_index_misses_and_errors_go_live_and_are_counted():
  def index(a):
    if a["album"] == "Broken":
      raise OSError("S3 down")
    return None

  mb = FakeMB(("release-group", lambda q: True, [rg("Gone", "1999"), rg("Broken", "1998")]))
  out = resolve([msg("Artist", "Gone"), msg("Artist", "Broken")], mb, year_from_index=index)
  assert {k: i["year"] for k, i in out.items.items()} == {
    ("artist", "gone"): 1999,
    ("artist", "broken"): 1998,
  }
  assert (out.stats["index_misses"], out.stats["index_errors"]) == (1, 1)


def test_a_recheck_keeps_stored_tracks_when_the_release_group_is_unchanged():
  prev = {
    ("artist", "x"): {"rg_mbid": "rg-i", "tracks": 12, "tracks_type": "Album", "tracks_source": "musicbrainz"}
  }
  mb = FakeMB()
  out = resolve([msg("Artist", "X")], mb, year_from_index=lambda a: hit("2026"), previous=prev)
  assert mb.calls == []
  item = out.items[("artist", "x")]
  assert (item["tracks"], item["tracks_type"], item["tracks_source"]) == (12, "Album", "musicbrainz")
  assert out.stats["tracks_reused"] == 1


def test_a_recheck_with_a_new_release_group_looks_tracks_up_again():
  prev = {
    ("artist", "x"): {
      "rg_mbid": "rg-old",
      "tracks": 12,
      "tracks_type": "Album",
      "tracks_source": "musicbrainz",
    }
  }
  mb = FakeMB(("release", has("X"), [rel("X", 9)]))
  out = resolve([msg("Artist", "X")], mb, year_from_index=lambda a: hit("2026"), previous=prev)
  assert out.items[("artist", "x")]["tracks"] == 9 and out.stats["tracks_reused"] == 0


def test_a_recheck_never_drops_a_stored_count():
  # AOTY-36 reversed the old rule (a re-check that left the target year dropped tracks): counts are
  # for every year now, and the index build's cold re-checks replace the whole item.
  prev = {
    ("artist", "x"): {"rg_mbid": "rg-i", "tracks": 12, "tracks_type": "Album", "tracks_source": "musicbrainz"}
  }
  mb = FakeMB()
  out = resolve([msg("Artist", "X")], mb, year_from_index=lambda a: hit("2019"), previous=prev)
  item = out.items[("artist", "x")]
  assert item["year"] == 2019 and item["tracks"] == 12 and mb.calls == []  # same release group: reused


@pytest.mark.parametrize("mbid", ["", "abc-123"])
def test_lastfm_mbid_is_stored_not_used(mbid):
  mb = FakeMB(("release-group", has("X"), [rg("X", "1999")]))
  item = resolve([msg("Artist", "X", mbid=mbid)], mb).items[("artist", "x")]
  assert item["lastfm_mbid"] == (mbid or None)


# ---- track counts for any year (AOTY-36) -------------------------------------------------------


def test_a_hot_album_dated_the_year_it_was_hot_in_gets_tracks_and_catalog_doesnt():
  mb = FakeMB(
    ("release-group", has("Old"), [rg("Old", "2019-05-01", id_="rg-o")]),
    ("release-group", has("Cat"), [rg("Cat", "1994-05-01", id_="rg-c")]),
    ("release", has("Old"), [rel("Old", 9, date="2019-05-01")]),
    ("release", has("Cat"), [rel("Cat", 10, date="1994-05-01")]),
  )
  albums = [msg("Artist", "Old"), msg("Artist", "Cat")]
  hot = {("artist", "old"): {2019}, ("artist", "cat"): {2019}}  # both from a 2019 store
  out = resolve(albums, mb, msg_years=hot)
  assert out.items[("artist", "old")]["tracks"] == 9
  assert "tracks" not in out.items[("artist", "cat")]  # 1994 can't rank on the 2019 chart: no lookup


def test_any_of_a_keys_message_years_can_match_its_date():
  """AOTY-124: two stores sent the album with different years; the one it's dated wins."""
  mb = FakeMB(
    ("release-group", has("Old"), [rg("Old", "2019-05-01")]), ("release", has("Old"), [rel("Old", 9)])
  )
  out = resolve([msg("Artist", "Old")], mb, msg_years={("artist", "old"): {2024, 2019}})
  assert out.items[("artist", "old")]["tracks"] == 9


def test_an_album_with_no_message_year_still_gets_no_lookup():
  mb = FakeMB(
    ("release-group", has("Old"), [rg("Old", "2019-05-01")]), ("release", has("Old"), [rel("Old", 9)])
  )
  out = resolve([msg("Artist", "Old")], mb)
  assert "tracks" not in out.items[("artist", "old")]
  assert [c[0] for c in mb.calls] == ["release-group"]


def test_the_track_only_path_keeps_the_stored_year_and_adds_the_count():
  stored = {"artist_key": "artist", "title_key": "old", "artist": "Artist", "album": "Old", "year": 2019,
            "rg_mbid": "rg-o", "primary_type": "Album", "lastfm_mbid": None, "looked_up_at": 111,
            "year_source": "index_fallback"}  # fmt: skip
  mb = FakeMB(("release", has("Old"), [rel("Old", 9, date="2019-05-01")]))
  out = resolve([msg("Artist", "Old")], mb, tracks_only={("artist", "old"): stored},
                year_from_index=lambda a: pytest.fail("no index lookup on the track-only path"))  # fmt: skip
  item = out.items[("artist", "old")]
  assert item == {**stored, "tracks": 9, "tracks_type": "Album", "tracks_source": "musicbrainz"}
  assert [c[0] for c in mb.calls] == ["release"]  # no year search
  assert out.stats["tracks_only"] == 1


def test_a_failed_track_only_lookup_writes_nothing():
  stored = {"artist_key": "artist", "title_key": "old", "artist": "Artist", "album": "Old", "year": 2019,
            "rg_mbid": "rg-o", "primary_type": "Album"}  # fmt: skip
  mb = FakeMB(("release", has("Old"), None))  # the search failed
  out = resolve([msg("Artist", "Old")], mb, tracks_only={("artist", "old"): stored})
  assert out.items == {} and ("artist", "old") in out.failed


def test_needs_tracks_means_dated_and_never_looked_up():
  from common.mbmatch import needs_tracks

  assert needs_tracks({"year": 2019})
  assert not needs_tracks({"year": 2019, "tracks": None})  # looked up, nothing found: done
  assert not needs_tracks({"year": None})
  assert not needs_tracks({})


# ---- past listening years from the index alone (AOTY-138) -----------------------------------------

DUMP = calendar.timegm((2026, 12, 18, 0, 0, 0))  # a fresh dump: 2025 ended more than 30 days before it
KEY = ("artist", "x")


def past(mb, index, years, **kw):
  return resolve([msg("Artist", "X")], mb, year_from_index=index, msg_years={KEY: set(years)},
                 dump_time=DUMP, **kw)  # fmt: skip


def test_a_past_years_index_miss_is_final_with_no_live_search():
  mb = FakeMB()
  out = past(mb, lambda a: None, {2019})
  assert mb.calls == []
  item = out.items[KEY]
  assert (item["year"], item["year_source"]) == (None, "index_miss")
  assert (out.stats["index_final_misses"], out.stats["missed"]) == (1, 1)


def test_the_same_miss_for_a_recent_year_still_searches_live():
  """The control on the other side of the rule: the default year, or one recent year among old ones."""
  for years in ({2026}, {2019, 2026}, {2025, 2026}):
    mb = FakeMB()
    out = past(mb, lambda a: None, years)
    assert mb.calls and out.items[KEY].get("year_source") is None, years
  mb = FakeMB()
  past(mb, lambda a: None, {2019}, recheck={KEY})  # a re-check is never final
  assert mb.calls


def test_no_year_named_or_no_dump_date_keeps_todays_rules():
  mb = FakeMB()
  resolve([msg("Artist", "X")], mb, year_from_index=lambda a: None, dump_time=DUMP)
  assert mb.calls
  mb = FakeMB()
  resolve([msg("Artist", "X")], mb, year_from_index=lambda a: None, msg_years={KEY: {2019}})
  assert mb.calls


def test_a_stale_dump_never_makes_a_miss_final():
  """A dump made before 2025 had ended a month: its 2025 misses aren't final (builds may be failing)."""
  mb = FakeMB()
  resolve([msg("Artist", "X")], mb, year_from_index=lambda a: None, msg_years={KEY: {2025}},
          dump_time=calendar.timegm((2026, 1, 15, 0, 0, 0)))  # fmt: skip
  assert mb.calls


def test_an_index_error_goes_live_even_for_a_past_year():
  def broken(a):
    raise OSError("shard")

  mb = FakeMB()
  out = past(mb, broken, {2019})
  assert mb.calls and out.stats["index_errors"] == 1


def test_an_old_untrusted_hit_is_used_for_a_past_year():
  mb = FakeMB()
  out = past(mb, lambda a: hit("2015", trusted=False, type_="EP"), {2019, 2021})
  assert mb.calls == []
  item = out.items[KEY]
  assert (item["year"], item["year_source"], item["primary_type"]) == (2015, "index_old", "EP")
  assert (out.stats["index_old_trusted"], out.stats["index_untrusted"]) == (1, 1)


def test_index_only_counts_the_answers_no_live_search_made():
  """AOTY-163: AlbumsResolved includes index-only answers, so the lane's live rate is
  (AlbumsResolved - index_only) / RunSeconds. Trusted hits, final misses and old hits count; a live
  search (even one the index's untrusted hit then answers) doesn't."""
  assert past(FakeMB(), lambda a: None, {2019}).stats["index_only"] == 1  # a final miss
  assert past(FakeMB(), lambda a: hit("2015", trusted=False, type_="EP"), {2019}).stats["index_only"] == 1
  assert past(FakeMB(), lambda a: hit("2019"), {2019}).stats["index_only"] == 1  # a trusted hit
  assert past(FakeMB(), lambda a: None, {2026}).stats["index_only"] == 0  # searched live
  assert resolve([msg("Artist", "X")], FakeMB()).stats["index_only"] == 0  # no index at all


def test_an_untrusted_hit_newer_than_any_year_played_or_too_recent_goes_live():
  for hit_year, years in (("2022", {2019, 2021}), ("2025", {2025})):  # played before it; under 2 years old
    mb = FakeMB()
    past(mb, lambda a, y=hit_year: hit(y, trusted=False), years)
    assert mb.calls, (hit_year, years)


def test_is_past_needs_every_year_to_have_ended_thirty_days_before_the_dump():
  jan31 = calendar.timegm((2026, 1, 31, 0, 0, 0))
  assert core.is_past({2025}, jan31) and not core.is_past({2025}, jan31 - 1)
  assert not core.is_past({2024, 2025}, jan31 - 1) and not core.is_past(set(), DUMP)
  assert not core.is_past({2019}, None) and core.is_past({"2019"}, DUMP)


def test_a_year_a_message_names_is_counted_live_only_for_hot_keys():
  """AOTY-141: hot (a year's top 150) is counted; the same album from mb-cold waits for the dump."""
  for hot, calls in ((None, ["release-group", "release"]), ({KEY}, ["release-group", "release"]),
                     (set(), ["release-group"])):  # fmt: skip
    mb = FakeMB(("release-group", has("X"), [rg("X", "2019-04-01")]), ("release", has("X"), [rel("X", 9)]))
    resolve([msg("Artist", "X")], mb, msg_years={KEY: {2019}}, hot=hot)
    assert [c[0] for c in mb.calls] == calls, hot

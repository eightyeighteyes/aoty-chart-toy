"""The load test's stand-in Last.fm (lambdas/common/fakelastfm.py, AOTY-26), through the real client."""

import calendar
import json
import urllib.request

import pytest

import sync_core
from common import fakelastfm, lastfm


@pytest.fixture
def fake(monkeypatch):
  monkeypatch.setattr(fakelastfm, "LATENCY_S", 0)
  monkeypatch.setenv("LASTFM_FAKE", "1")
  monkeypatch.setenv("AOTY_ENV", "sandbox")
  return lastfm.Client("KEY", min_interval=0, sleep=lambda s: None)


@pytest.mark.parametrize("env", ["staging", "prod", "", "Sandbox"])
def test_only_sandbox_can_switch_it_on(monkeypatch, env):
  monkeypatch.setenv("LASTFM_FAKE", "1")
  monkeypatch.setenv("AOTY_ENV", env)
  assert not fakelastfm.enabled()
  assert lastfm.Client("KEY")._urlopen is urllib.request.urlopen


def test_off_unless_asked(monkeypatch):
  monkeypatch.delenv("LASTFM_FAKE", raising=False)
  monkeypatch.setenv("AOTY_ENV", "sandbox")
  assert lastfm.Client("KEY")._urlopen is urllib.request.urlopen


def test_load_test_users_exist_and_nobody_else(fake):
  assert fake.user_info("loadtest-0042") == "loadtest-0042"
  assert fake.user_info("alice") is None


def test_charts_are_deterministic_per_user_and_week(fake):
  a = fake.weekly_album_chart("loadtest-1", 1000, 2000)
  assert a == fake.weekly_album_chart("loadtest-1", 1000, 2000)
  assert 1 <= len(a) <= 4 and all(int(r["playcount"]) > 0 for r in a)
  assert {r["name"] for r in a} <= {album for _, album in fakelastfm.ALBUMS}


def test_recent_tracks_are_one_dated_page(fake):
  tracks, pages = fake.recent_tracks("loadtest-1", 1000)
  assert pages == 1 and tracks and all(int(t["date"]["uts"]) >= 1000 for t in tracks)


def test_album_info_has_tracks_and_no_cover(fake):
  assert fake.album_track_count("Load Test Artist 1", "Load Test Album 01") == 10
  assert fake.album_image("Load Test Artist 1", "Load Test Album 01") == ""


def test_history_users_are_registered_in_the_year_their_name_gives(fake):
  """AOTY-164: loadtest-h<YYYY>-... and the heavy loadtest-hx<YYYY>-... registered on Jan 1 of YYYY, so a
  since-release request syncs YYYY..now. Other load-test users carry no registration, as before."""
  jan1 = calendar.timegm((2004, 1, 1, 0, 0, 0))
  assert fake.user_profile("loadtest-h2004-0001") == {"name": "loadtest-h2004-0001", "registered": jan1}
  assert fake.user_profile("loadtest-hx2004-g01-m02")["registered"] == jan1
  assert fake.user_profile("loadtest-0001") == {"name": "loadtest-0001", "registered": None}
  assert fake.user_profile("loadtest-hzzzz-1")["registered"] is None  # no year in the name


def test_a_heavy_history_hits_the_row_cap_and_splits_like_a_heavy_member(fake):
  """A heavy user's long ranges come back capped, so sync splits a whole year into 8 ranges (15 calls,
  about AOTY-115's heaviest member over 22 years). The capped answers are thrown away: the rows kept
  are still the fake's 30 albums, so the mb lane has nothing new to look up."""
  frm, to = calendar.timegm((2004, 1, 1, 0, 0, 0)), calendar.timegm((2005, 1, 1, 0, 0, 0))
  albums = {album for _, album in fakelastfm.ALBUMS}
  for user, calls in (("loadtest-h2004-0001", 1), ("loadtest-hx2004-0001", 15)):
    before = fake.calls
    rows = sync_core.fetch_range(lambda f, t, u=user: fake.weekly_album_chart(u, f, t), frm, to)
    assert fake.calls - before == calls, user
    assert rows and {r["name"] for r in rows} <= albums
  assert len(fake.weekly_album_chart("loadtest-hx2004-0001", frm, to)) >= sync_core.CAP_ROWS


def test_every_call_is_counted(fake, capsys):
  fake.user_info("loadtest-1")
  fake.weekly_album_chart("loadtest-1", 0, 1)
  lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
  assert [x["FakeLastfmCalls"] for x in lines] == [1, 1] and {x["Environment"] for x in lines} == {"sandbox"}

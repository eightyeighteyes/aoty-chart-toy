"""AOTY-163 end to end: a history's in-between years never use mb-hot.

The real sync and mb handlers through test_track_counts_e2e's in-memory AWS. A since-release request for
2017 syncs 2019 among its years; before AOTY-163, 2019's unresolved top 150 went to mb-hot and sat ahead of
every other user's top albums for the length of the history. Now it goes to mb-cold, the lane still answers
it, and the same store synced for its own year's chart (the control) still sends its top hot.
"""

import calendar

import pytest
from test_track_counts_e2e import (
  ENV,
  NOW,
  YEAR,
  Clock,
  Context,
  FakeMB,
  NoLastfm,
  handlers,  # noqa: F401 (the fixture)
  key,
  name,
  world,
)

from common.albumkey import split_key

UNDATED = range(12)  # the store's top albums, with no albums item yet


N_ALBUMS = 200


class YearLastfm(NoLastfm):
  """Last.fm for a first sync of 2019: one whole-year range chart (album i has N_ALBUMS - i plays)."""

  def weekly_album_chart(self, user, frm, to):
    return [{"artist": {"#text": name(i)[0]}, "name": name(i)[1], "mbid": "", "playcount": str(N_ALBUMS - i)}
            for i in range(N_ALBUMS)]  # fmt: skip

  def user_profile(self, user):
    return {"name": "alice", "registered": calendar.timegm((2010, 6, 1, 0, 0, 0))}


def history_world():
  """test_track_counts_e2e's world, but 2019 never synced (so it's fetched, and its albums go to the
  lane), and its top 12 albums never looked up."""
  aws = world(N_ALBUMS, {})
  del aws.objects[("store", f"users/alice/{YEAR}/weeks.json.gz")]
  for i in UNDATED:
    del aws.albums[split_key(key(i))]
  return aws


def sync(handlers, aws, chart):  # noqa: F811
  sync_h = handlers[0]
  deps = sync_h.Deps(s3=aws, ddb=aws, sqs=aws, lambda_=aws, lastfm_client=YearLastfm(), env=ENV,
                     clock=lambda: NOW, sleep=lambda s: None)  # fmt: skip
  assert sync_h.sync_user({"username": "alice", "year": YEAR, "chart": chart}, None, deps) == "done"


def titles(aws, url):
  return sorted(m["title_key"] for m in aws.messages(url) if not m.get("tracks_only"))


@pytest.mark.parametrize("chart", [{"year": 2017, "all": True}, {"year": 2010, "all": True}])
def test_an_in_between_years_top_goes_cold_and_the_lane_still_answers_it(handlers, chart):  # noqa: F811
  aws = history_world()
  sync(handlers, aws, chart)
  assert titles(aws, "q/hot") == []
  assert titles(aws, "q/cold") == sorted(split_key(key(i))[1] for i in UNDATED)
  assert all(m["year"] == YEAR for m in aws.messages("q/cold"))
  # The lane drains mb-cold as before: every one of them gets an item (a miss here: FakeMB knows none).
  mb_h, clock = handlers[1], Clock()
  mb_deps = mb_h.Deps(sqs=aws, ddb=aws, lambda_=aws, mb=FakeMB(clock, {}), lastfm_client=NoLastfm(), env=ENV,
                      clock=lambda: NOW, mono=clock, sleep=lambda s: None)  # fmt: skip
  aws.take("mb")
  mb_h.handler({}, Context(clock), mb_deps)
  assert all(split_key(key(i)) in aws.albums for i in UNDATED)
  assert not aws.queues["q/cold"]


def test_the_same_store_for_its_own_years_chart_still_sends_its_top_hot(handlers):  # noqa: F811
  """The control: 2019 is the chart's year, so its top is what the page waits on."""
  for chart in ({"year": YEAR, "all": False}, {"year": YEAR, "all": True}):
    aws = history_world()
    sync(handlers, aws, chart)
    assert titles(aws, "q/hot") == sorted(split_key(key(i))[1] for i in UNDATED)
    assert titles(aws, "q/cold") == []

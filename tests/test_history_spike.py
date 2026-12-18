"""tools/history_spike.py (AOTY-115): the pure parts of the history cost spike."""

import calendar
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import history_spike as hs  # noqa: E402

from common.releaseindex import Hit  # noqa: E402


def ts(y, m=1, d=1):
  return calendar.timegm((y, m, d, 0, 0, 0))


def test_listening_years_run_from_the_registration_year_to_now_clipped():
  now = ts(2026, 6, 1)
  years = hs.listening_years(ts(2024, 9, 15), now)
  assert [y for y, _, _ in years] == [2024, 2025, 2026]
  assert years[0][1] == ts(2024)  # the whole registration year: imports can predate the signup day
  assert years[1] == (2025, ts(2025), ts(2026))
  assert years[-1][2] == now


def test_labels_are_by_plays_lightest_first_in_terciles():
  out = hs.labels({"c": 300, "a": 100, "b": 200})
  assert out == {"a": ("m01", "light"), "b": ("m02", "medium"), "c": ("m03", "heavy")}


def test_marginal_counts_what_each_set_adds():
  assert hs.marginal([{1, 2, 3}, {2, 3, 4}, {1, 4}]) == [(3, 3), (1, 4), (0, 4)]


def test_top_keys_breaks_ties_by_key():
  assert hs.top_keys({"b": 5, "a": 5, "c": 9}, n=2) == {"c", "a"}


def hit(trusted, type_="Album", year=2000):
  return Hit(year=year, id="x", type=type_, trusted=trusted, candidate_ids=frozenset())


def test_hit_year_is_an_int_whatever_the_record_carries():
  assert hs.hit_year(hit(True, year="1994")) == 1994
  assert hs.hit_year(hit(True, year=1994)) == 1994
  assert hs.hit_year(hit(True, year="")) is None
  assert hs.hit_year(None) is None


def test_classify_and_reasons():
  assert hs.classify(None) == "miss"
  assert hs.classify(hit(True)) == "trusted"
  assert hs.classify(hit(False)) == "untrusted"
  assert hs.untrusted_reason(hit(False, "Album")) == "edition-stripped title"
  assert hs.untrusted_reason(hit(False, "EP")) == "type EP"
  assert hs.untrusted_reason(hit(False, None)) == "type none"


def test_lane_hours_counts_requests_as_mb_core_issues_them():
  answers = {f"t{i}": "trusted" for i in range(5)}
  answers |= {f"u{i}": "untrusted" for i in range(30)}
  answers |= {f"m{i}": "miss" for i in range(10)}
  h = hs.lane_hours(answers, answers)
  assert h["albums"] == 45
  assert h["year_searches"] == 40  # untrusted + misses go live
  assert h["year_requests"] == 2 + 10  # ceil(40/20) batches, plus a retry per miss
  assert h["track_lookups"] == 35  # trusted + untrusted end up dated
  assert h["year_hours"] == pytest.approx(12 * hs.S_PER_REQUEST / 3600)
  assert h["track_hours_low"] == pytest.approx(4 * hs.S_PER_REQUEST / 3600)
  assert h["track_hours_high"] == pytest.approx(35 * hs.TRACK_LOOKUP_S / 3600)


def test_lane_hours_skips_known_albums():
  answers = {"a": "miss", "b": "trusted"}
  h = hs.lane_hours(answers, answers, known={"a"})
  assert (h["albums"], h["year_searches"], h["track_lookups"]) == (1, 0, 1)


def test_week_calls_match_syncs_store_format():
  assert hs.week_calls(2025, ts(2027)) in (53, 54)  # a stub first week plus Sunday-noon weeks
  assert hs.week_calls(2026, ts(2026, 1, 3)) == 1


def test_dump_pass_is_hours_not_days():
  assert 2 < hs.dump_pass_hours() < 4

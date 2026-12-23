"""The year rules (AOTY-116): common/config.py, and web/src/year.js kept equal to it."""

import calendar
import re
from pathlib import Path

import pytest

from common import config

YEAR_JS = Path(__file__).resolve().parent.parent / "web" / "src" / "year.js"


def at(y, mo=1, d=1, h=0, mi=0):
  return calendar.timegm((y, mo, d, h, mi, 0))


@pytest.mark.parametrize(
  "now, current, default",
  [
    (at(2026, 12, 31, 23, 59), 2026, 2026),
    (at(2027, 1, 1), 2027, 2026),  # the new year is current, but pages open on last year
    (at(2027, 1, 15), 2027, 2026),
    (at(2027, 1, 31, 23, 59), 2027, 2026),
    (at(2027, 2, 1), 2027, 2027),  # the cutoff: Feb 1 00:00 UTC
    (at(2027, 2, 2), 2027, 2027),
  ],
)
def test_current_and_default_years_at_the_edges(now, current, default):
  assert config.current_year(now) == current
  assert config.default_year(now) == default


def test_valid_years_run_from_the_phonograph_to_this_year():
  now = at(2027, 1, 15)
  assert config.valid_year(1877, now) and config.valid_year(2027, now)
  for bad in (1876, 2028, "2020", 2020.0, True, None):
    assert not config.valid_year(bad, now), bad


def test_hot_years_are_the_default_and_current_years_plus_the_charts():  # AOTY-163
  assert config.hot_years(at(2026, 12, 22)) == {2026}
  assert config.hot_years(at(2027, 1, 15)) == {2026, 2027}
  assert config.hot_years(at(2026, 12, 22), 1994) == {1994, 2026}
  assert config.hot_years(at(2027, 1, 15), 2026) == {2026, 2027}


def test_history_years_leave_out_the_hot_years_and_those_before_registration():
  now = at(2027, 1, 15)
  assert config.history_years([2026, 2027], now) == []
  assert config.history_years([2026, 2027, 2025, 2024, 2023], now) == [2025, 2024, 2023]
  assert config.history_years([2026, 2027, 2025, 2024, 2023], now, registered_year=2024) == [2025, 2024]
  assert config.history_years([1994], at(2026, 12, 22), registered_year=2010) == []  # free: empty and settled


def js_const(name):
  m = re.search(rf"const {name} = (.+?);", YEAR_JS.read_text())
  assert m, f"{name} not found in year.js"
  return m.group(1)


def test_year_js_uses_the_same_constants():
  assert int(js_const("FIRST_YEAR")) == config.FIRST_YEAR
  month, day = (int(n) for n in re.findall(r"\d+", js_const("DEFAULT_YEAR_GRACE")))
  assert (month, day) == config.DEFAULT_YEAR_GRACE

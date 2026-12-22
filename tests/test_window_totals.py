"""A since-release window's album totals are its own chart's (AOTY-146), end to end.

The window status copied its slowest year's whole status, `albums` included: that year's listened chart's
totals and hits (albums dated that year, not the window's X). A 2024/all page whose 2026 listened chart had
nothing dated 2026 was told "no 2024 albums here yet" while its own chart ranked 2024 albums.

This builds a member's charts with the real chart handler from in-memory stores, copies the users row to
the real api handler, and reads GET status for the window. The positive control puts the old window status
back and must fail.
"""

import calendar
import copy
import importlib.util

import pytest
import test_api_handler as tah
import test_chart_handler as tch

from common import yearfields as yf

NOW = calendar.timegm((2026, 12, 22, 12, 0, 0))  # default year = current year = 2026
YEARS = (2024, 2025, 2026)


@pytest.fixture
def api(monkeypatch):
  monkeypatch.setenv("BASE_PATH", tah.BASE)
  spec = importlib.util.spec_from_file_location("api_handler_window_totals", tah.HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


@pytest.fixture(scope="module")
def chart():
  spec = importlib.util.spec_from_file_location("chart_handler_window_totals", tch.HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def world(synced=YEARS):
  """2024 and 2025 played albums dated 2024 and 2025; 2026 played only a 2019 album, so 2026's own listened
  chart has no hits. `synced`: the years whose sync has finished (and whose store exists)."""
  s3, ddb = tch.FakeS3(), tch.FakeDDB()
  stores = {
    2024: {("A", "Early"): 5, ("B", "Next"): 2},
    2025: {("A", "Early"): 3, ("C", "Later"): 4},
    2026: {("D", "Old"): 9},
  }
  for y in synced:
    s3.put_store(stores[y], year=y)
  ddb.add_album("A", "Early", year=2024)
  ddb.add_album("B", "Next", year=2025)
  ddb.add_album("C", "Later", year=2025)
  ddb.add_album("D", "Old", year=2019)
  row = {"username": "alice", "registered_year": 2015}
  for y in synced:
    row.update(yf.fields({"state": "done", "sync_requested_at": NOW - 900, "last_synced_at": NOW - 800,
                          "sync_finished_at": NOW - 700, "progress": {"plays": sum(stores[y].values())}},
                         y))  # fmt: skip
  ddb.users["alice"] = row
  return s3, ddb


def window_status(api, chart, synced=YEARS):
  """Build 2026's listened chart and the 2024/all chart, then GET status?year=2024&all=1 on that row."""
  s3, ddb = world(synced)
  chart.handler({"username": "alice", "year": 2026}, None, tch.Deps(s3, ddb, clock=NOW - 600))
  out = chart.handler(
    {"username": "alice", "year": 2026, "chart": {"year": 2024, "all": True}}, None,
    tch.Deps(s3, ddb, clock=NOW - 500),
  )  # fmt: skip
  assert out["built"] >= 1
  built = s3.json(("site", "toys/aoty-test/data/users/alice/2024/all/chart.json"))
  d = tah.deps(api, now=NOW)
  d.ddb.rows["alice"] = copy.deepcopy(ddb.users["alice"])
  code, body = tah.status(api, d, year=2024, all=1)
  assert code == 200
  return body, built, ddb.users["alice"]


def test_a_window_reports_its_own_charts_albums_not_its_slowest_years(api, chart):
  body, built, row = window_status(api, chart)
  assert row["chart_hits"] == 0  # 2026's listened chart: nothing dated 2026, so the old status said "none"
  assert body["stage"] == "idle" and body["years"] == {"done": 3, "total": 3}
  assert body["albums"]["hits"] == 1  # A "Early", the one album dated 2024
  assert body["albums"]["total"] == 4 and body["albums"]["checked"] == 4 - built["pending"]
  assert built["albums"] and built["albums"][0]["album"] == "Early"  # the chart ranks what the status counts
  assert body["scrobbles"] == 7 + 7 + 9  # every year's plays, read for the "none" line's "we read N plays"
  assert "so_far" not in body


def test_a_window_built_while_a_year_waited_reports_no_totals(api, chart):
  # 2025 never synced: the build read part of the window, so its counts aren't the window's.
  body, built, _ = window_status(api, chart, synced=(2024, 2026))
  assert built["waiting_years"] == [2025]
  assert body["albums"] == {"checked": None, "total": None, "hits": None}


# ---- the positive control: the window status as it was before AOTY-146 ------------------------------


_SLOWEST = {"queued": 0, "reading": 1, "building": 2, "error": 3, "dating": 4, "idle": 5}


def old_window_status(statuses, built_at=None, now=None, totals=None):
  """api_core.window_status before AOTY-146, less its "building" clause (this row's chart is newer)."""
  items = sorted(statuses.items(), key=lambda kv: (_SLOWEST.get(kv[1]["stage"], 9), -kv[0]))
  done = sum(1 for _, st in items if st["stage"] in ("idle", "dating") and st.get("last_synced_at"))
  slowest = dict(items[0][1])
  slowest["years"] = {"done": done, "total": len(items)}
  slowest["chart_built_at"] = built_at
  return slowest


def test_the_positive_control_the_old_window_status_says_none(api, chart, monkeypatch):
  monkeypatch.setattr(api.core, "window_status", old_window_status)
  body, _, _ = window_status(api, chart)
  # 2026's listened totals: every album checked, no hits, idle: the page's false "none".
  assert body["stage"] == "idle"
  assert body["albums"] == {"checked": 1, "total": 1, "hits": 0}
  with pytest.raises(AssertionError):
    test_a_window_reports_its_own_charts_albums_not_its_slowest_years(api, chart)

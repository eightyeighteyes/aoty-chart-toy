"""One readiness rule for a group window (AOTY-160): GET api/groups/<id> and the chart builder agree.

The page's banner counted `total - ready` from the api while its sub line showed the chart's `waiting`, and
the two used different rules (the api's re-sync clause, unavailable members, a since-release window's
"any year private"). This replays a 21-member group's load, step by step, through both real handlers
(the api's projecting fake, the builder's S3 and DynamoDB fakes) and checks, for every window at every step:
the api's ready is the chart's ranked members, its waiting and unavailable are the chart's, and
`_needs_sync` (AOTY-158) is true exactly while someone the visit would sync is waiting.

The positive control replays the same load with the rules as they were before (the api's member_state with
its re-sync clause, the builder's _window_state reading every synced year's state) and must diverge.
"""

import calendar
import copy
import importlib.util

import pytest
import test_api_groups as tag
import test_chart_handler as tch

from common import groups as grp
from common import yearfields as yf

NOW = calendar.timegm((2026, 12, 22, 12, 0, 0))  # default year = current year = 2026
MEMBERS = [f"m{i:02d}" for i in range(21)]
SERVE_SHELL = "m14"  # tools/serve_shell.py's mid-sync shape: last_synced_at set, no sync_finished_at
PRIVATE = "m15"  # hidden in every year
PRIVATE_ELSEWHERE = "m16"  # hidden in 2019 only, a year no window here reads
LATE = "m17"  # registered in 2025: 2023/all reads 2025..2026 for them
GROUP_ONLY = MEMBERS[18:]  # synced only by group visits: no chart of their own
WINDOWS = [(2026, False), (2023, True), (2024, False)]
YEARS = range(2023, 2027)
# queued -> the default year in -> every year in -> a visit re-syncs the current year -> it runs -> done
STEPS = ["queued", "default", "history", "resync", "resyncing", "settled"]


@pytest.fixture
def api(monkeypatch):
  monkeypatch.setenv("BASE_PATH", tag.BASE)
  spec = importlib.util.spec_from_file_location("api_handler_readiness", tag.HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


@pytest.fixture(scope="module")
def chart():
  spec = importlib.util.spec_from_file_location("chart_handler_readiness", tch.HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def _year(row, y, **fields):
  row.update(yf.fields(fields, y))


def rows_at(step):
  """Every member's users row at one step of the load."""
  rows = {}
  for m in MEMBERS:
    row = rows[m] = {"username": m, "registered_year": 2025 if m == LATE else 2015}
    if m == PRIVATE:
      for y in YEARS:
        _year(row, y, state="private", sync_requested_at=NOW - 900)
      continue
    if m == PRIVATE_ELSEWHERE:
      _year(row, 2019, state="private", sync_requested_at=NOW - 9e4, last_synced_at=NOW - 9e4,
            sync_finished_at=NOW - 89990)  # fmt: skip
    for y in YEARS:
      done = step not in ("queued", "default") or (step == "default" and y == 2026 and m != SERVE_SHELL)
      if done:
        _year(row, y, state="done", sync_requested_at=NOW - 600, last_synced_at=NOW - 500,
              sync_finished_at=NOW - 400)  # fmt: skip
        if y == 2026 and m not in GROUP_ONLY:
          _year(row, y, chart_built_at=NOW - 300)  # their own page's chart
      elif step == "queued":
        _year(row, y, state="queued", sync_requested_at=NOW - 60)
      elif m == SERVE_SHELL and y == 2026:
        _year(row, y, state="syncing", sync_requested_at=NOW - 60, sync_started_at=NOW - 50,
              last_synced_at=NOW - 50)  # fmt: skip
      else:
        _year(row, y, state="syncing", sync_requested_at=NOW - 60, sync_started_at=NOW - 50)
      if y == 2026 and step == "resync":
        _year(row, y, state="queued", sync_requested_at=NOW - 5)
      if y == 2026 and step == "resyncing":
        _year(row, y, state="syncing", sync_requested_at=NOW - 5, sync_started_at=NOW - 3)
  return rows


def api_counts(api, rows, year, all_):
  d = tag.deps(api)
  d.clock = lambda: NOW
  d.ddb.seed("g", MEMBERS[0], MEMBERS)
  d.ddb.rows = copy.deepcopy(rows)
  status, info = tag.call(api, d, "GET", f"groups/g?year={year}{'&all=1' if all_ else ''}", user=None)
  assert status == 200
  return info, api._needs_sync(copy.deepcopy(rows), MEMBERS, year, all_, NOW)


def chart_counts(chart, rows, year, all_, no_store=()):
  """The built chart for one window. no_store: (member, year)s with no store though finished (a terminal
  error: sync writes sync_finished_at and saves nothing)."""
  s3, ddb = tch.FakeS3(), tch.FakeDDB()
  ddb.add_group("g", MEMBERS)
  ddb.users = copy.deepcopy(rows)
  ddb.add_album("A", "X", year=year)
  for m, row in rows.items():
    for y in YEARS:
      if (m, y) in no_store:
        continue
      if yf.view(row, y).get("sync_finished_at"):  # sync saves the store before sync_finished_at
        s3.put_store({("A", "X"): 3}, username=m, year=y)
  out = chart.handler(
    {"group": "g", "chart": {"year": year, "all": all_}}, None, tch.Deps(s3, ddb, clock=NOW)
  )
  assert out["built"] == 1
  return s3.json(("site", f"toys/aoty-test/data/groups/g/{year}/{'all/' if all_ else ''}chart.json"))


def compare(api, chart, rows, year, all_, no_store=()):
  """(api's (ready, waiting, unavailable, needs_sync), the chart's) for one window."""
  info, needs = api_counts(api, rows, year, all_)
  built = chart_counts(chart, rows, year, all_, no_store)
  got = (info["ready"], info.get("waiting"), info.get("unavailable"), needs)
  want = (len(built["members"]), built["waiting"], built["unavailable"], built["waiting"] > 0)
  return got, want, built


def divergences(api, chart):
  """[(step, year, all, api's (ready, waiting, unavailable, needs_sync), the chart's)] where they differ."""
  out = []
  for step in STEPS:
    rows = rows_at(step)
    for year, all_ in WINDOWS:
      got, want, _ = compare(api, chart, rows, year, all_)
      if got != want:
        out.append((step, year, all_, got, want))
  return out


def test_the_api_and_the_builder_count_every_window_the_same_at_every_step(api, chart):
  assert divergences(api, chart) == []


ERRORED = "m05"


def test_a_finished_error_year_resyncing_counts_the_same(api, chart):
  """A year whose sync ended hidden (error_code, sync_finished_at, no store) and is re-syncing: ready to
  window_state, so the builder ranks the member with no plays for it rather than counting them waiting
  (AOTY-168). LATE has no store in any year a since-release window reads, so it covers that branch too."""
  rows = rows_at("settled")
  no_store = {(ERRORED, 2026), (LATE, 2025), (LATE, 2026)}
  for m, y in no_store:
    _year(rows[m], y, state="syncing", error_code="17", sync_requested_at=NOW - 5, sync_started_at=NOW - 3)
  for year, all_ in WINDOWS:
    got, want, built = compare(api, chart, rows, year, all_, no_store)
    assert got == want, (year, all_)
    if year == 2026 or all_:
      assert {ERRORED, LATE} <= set(built["members"]), (year, all_)


# ---- the positive control: the rules as they were before AOTY-160 -----------------------------------


def old_member_state(view):
  state = view.get("state")
  if state in grp.UNAVAILABLE:
    return "unavailable"
  if not view.get("sync_finished_at"):
    return "waiting"
  if state in grp.ACTIVE and not view.get("chart_built_at"):
    return "waiting"  # the re-sync clause
  return "ready"


def old_api_rule(row, year, all_, now):
  """group_get's: ready when every window year's member_state is ready (unavailable counted as not ready)."""
  states = [
    old_member_state(yf.view(row, y))
    for y in grp.listening_years(year, all_, now, row.get("registered_year"))
  ]
  if "unavailable" in states:
    return "unavailable"
  return "ready" if all(s == "ready" for s in states) else "waiting"


def old_builder_rule(row, year, all_, now):
  """build_group's: member_state for a listened chart; _window_state (any synced year's state, then each
  listening year's last_synced_at) for since release."""
  if not all_:
    return old_member_state(yf.view(row, year))
  if {yf.view(row, y).get("state") for y in yf.synced_years(row)} & grp.UNAVAILABLE:
    return "unavailable"
  years = range(max(year, row.get("registered_year") or year), 2027)
  return "ready" if all(yf.view(row, y).get("last_synced_at") for y in years) else "waiting"


class OldGroups:
  """common.groups with window_state swapped for one side's old rule (both handlers share the module)."""

  def __init__(self, rule):
    self.window_state = rule

  def __getattr__(self, name):
    return getattr(grp, name)


def test_the_positive_control_the_old_rules_diverge(api, chart, monkeypatch):
  monkeypatch.setattr(api, "grp", OldGroups(old_api_rule))
  monkeypatch.setattr(chart, "grp", OldGroups(old_builder_rule))
  found = divergences(api, chart)
  semantic = [
    (step, year, all_) for step, year, all_, got, want in found if (got[0], got[3]) != (want[0], want[3])
  ]
  # hidden in 2019 only: the old builder read every synced year, the api only the window's
  assert ("history", 2023, True) in semantic
  # a visit re-syncing the current year: the old api's re-sync clause dropped group-only members
  assert ("resync", 2023, True) in semantic and ("resyncing", 2023, True) in semantic


def test_the_counts_say_what_the_page_shows(api, chart):
  """The page's "N of M still loading": N = waiting, M = ready + waiting (the chart's members plus its
  waiting), unavailable members in neither (AOTY-160)."""
  rows = rows_at("default")
  info, needs = api_counts(api, rows, 2026, False)
  # the serve_shell member is mid-sync (last_synced_at, no sync_finished_at): loading on both sides
  assert (info["ready"], info["waiting"], info["unavailable"], info["total"]) == (19, 1, 1, 21) and needs
  built = chart_counts(chart, rows, 2026, False)
  assert info["ready"] + info["waiting"] == len(built["members"]) + built["waiting"] == 20
  # a visit re-syncing the current year: group-only members stay ranked and are not loading (decision 1)
  rows = rows_at("resync")
  info, needs = api_counts(api, rows, 2026, False)
  assert (info["ready"], info["waiting"], info["unavailable"]) == (20, 0, 1) and not needs
  assert set(GROUP_ONLY) <= set(chart_counts(chart, rows, 2026, False)["members"])
  # hidden in a year no window reads: counted in since release (both sides read only the window's years)
  info, _ = api_counts(api, rows_at("history"), 2023, True)
  assert (info["ready"], info["waiting"], info["unavailable"]) == (20, 0, 1)

"""The groups table's pure rules (lambdas/common/groups.py, AOTY-48)."""

import calendar

import pytest

from common import groups
from common import yearfields as yf


@pytest.mark.parametrize(
  ("name", "slug"),
  [
    ("New Bands for Old Heads!", "new-bands-for-old-heads"),
    ("  The   Server ", "the-server"),
    ("Café Société", "cafe-societe"),
    ("日本", ""),
    ("---", ""),
    ("x" * 70, "x" * 50),
    ("a" * 49 + " b", "a" * 49),  # truncation never leaves a trailing dash
  ],
)
def test_slugify(name, slug):
  assert groups.slugify(name) == slug
  assert slug == "" or groups.SLUG_RE.match(slug)


def test_clean_name_trims_collapses_and_bounds():
  assert groups.clean_name("  the   server ") == "the server"
  assert groups.clean_name("x" * 60) == "x" * 60
  for bad in ("", "   ", "x" * 61, "tab\x07bell", None, 5):
    assert groups.clean_name(bad) is None


def test_slug_for_prefers_a_requested_slug_and_refuses_unusable_ones():
  assert groups.slug_for("The Server") == "the-server"
  assert groups.slug_for("日本") is None
  assert groups.slug_for("日本", "nihon") == "nihon"
  assert groups.slug_for("The Server", " Server-2 ") == "server-2"
  assert groups.slug_for("The Server", "-bad") is None
  assert groups.slug_for("The Server", "../users") is None


def test_keys_round_trip():
  assert groups.pk("the-server") == "group#the-server"
  assert groups.slug_of("group#the-server") == "the-server"
  assert groups.slug_of("group#../x") is None
  assert groups.slug_of("user#x") is None


def test_split_items():
  items = [
    {"pk": "group#g", "sk": "member#bob"},
    {"pk": "group#g", "sk": "meta", "name": "g", "owner": "alice"},
    {"pk": "group#g", "sk": "member#Alice"},
  ]
  meta, members = groups.split_items(items)
  assert meta["owner"] == "alice"
  assert members == ["Alice", "bob"]
  assert groups.split_items([]) == (None, [])


NOW = calendar.timegm((2026, 12, 22, 12, 0, 0))  # default and current year 2026


def _years(row, *years, **fields):
  for y in years:
    row.update(yf.fields(fields, y))
  return row


@pytest.mark.parametrize(
  ("row", "state"),
  [
    ({}, "waiting"),  # never synced
    ({"state": "syncing"}, "waiting"),
    ({"state": "syncing", "last_synced_at": 1}, "waiting"),  # serve_shell's mid-sync row: not finished
    ({"state": "syncing", "sync_finished_at": 1}, "ready"),  # a re-sync, no chart of their own (AOTY-160)
    ({"state": "queued", "sync_finished_at": 1, "chart_built_at": 2}, "ready"),  # a re-sync
    ({"state": "done", "sync_finished_at": 1}, "ready"),
    ({"state": "private", "sync_finished_at": 1}, "unavailable"),
    ({"state": "not_found"}, "unavailable"),
  ],
)
def test_window_state_listened(row, state):
  assert groups.window_state(row, 2026, False, NOW) == state


def test_window_state_since_release_reads_each_listening_year_and_nothing_else():
  done = {"state": "done", "sync_finished_at": 1}
  row = _years({"registered_year": 2015}, 2023, 2024, 2025, 2026, **done)
  assert groups.window_state(row, 2023, True, NOW) == "ready"
  assert groups.window_state(_years(dict(row), 2024, sync_finished_at=None), 2023, True, NOW) == "waiting"
  # a year before the window (2019) or before registration is never read: not even a hidden one
  assert groups.window_state(_years(dict(row), 2019, state="private"), 2023, True, NOW) == "ready"
  assert groups.window_state(_years(dict(row), 2024, state="private"), 2023, True, NOW) == "unavailable"
  late = _years({"registered_year": 2025}, 2025, 2026, **done)
  assert groups.window_state(late, 2023, True, NOW) == "ready"  # 2023 and 2024 predate their account
  assert groups.window_state(late, 2024, False, NOW) == "waiting"  # but a listened window reads its year

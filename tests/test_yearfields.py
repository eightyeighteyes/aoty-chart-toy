"""common/yearfields.py (AOTY-117): per-year fields on the users row."""

import pytest

from common import yearfields as yf


def test_2026_keeps_its_names_and_other_years_get_a_suffix():
  assert yf.field("state", 2026) == "state"
  assert yf.field("state", 2027) == "state_2027"
  assert yf.field("progress", "2020") == "progress_2020"
  with pytest.raises(ValueError):
    yf.field("theme", 2020)  # account-level


def test_view_shows_one_year_and_the_account():
  row = {
    "username": "alice", "theme": "beach-house", "registered_year": 2009,
    "state": "done", "sync_requested_at": 10, "chart_built_at": 12,
    "state_2020": "syncing", "sync_requested_at_2020": 20,
  }  # fmt: skip
  assert yf.view(row, 2026) == {"username": "alice", "theme": "beach-house", "registered_year": 2009,
                                "state": "done", "sync_requested_at": 10, "chart_built_at": 12}  # fmt: skip
  assert yf.view(row, 2020) == {"username": "alice", "theme": "beach-house", "registered_year": 2009,
                                "state": "syncing", "sync_requested_at": 20}  # fmt: skip
  assert yf.view(row, 2015) == {"username": "alice", "theme": "beach-house", "registered_year": 2009}


def test_fields_suffixes_only_per_year_names():
  assert yf.fields({"state": "queued", "display_name": "Alice"}, 2020) == {
    "state_2020": "queued", "display_name": "Alice",
  }  # fmt: skip
  assert yf.fields({"state": "queued"}, 2026) == {"state": "queued"}


def test_new_means_no_year_ever_synced():
  assert yf.is_new({"username": "alice", "state": "queued"})
  assert not yf.is_new({"last_synced_at": 5})
  assert not yf.is_new({"last_synced_at_2019": 5})
  assert yf.synced_years({"last_synced_at": 1, "last_synced_at_2019": 2, "last_synced_at_x": 3}) == {
    2026,
    2019,
  }

"""tools/delete_legacy_charts.py (AOTY-126) against a fake aws CLI: never a live call."""

import calendar
import importlib.util
import json
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "delete_legacy_charts.py"
NOW = calendar.timegm((2026, 12, 22, 12, 0, 0))  # the default year is 2026
P = "toys/aoty-staging/data/"


@pytest.fixture
def dl():
  spec = importlib.util.spec_from_file_location("delete_legacy_charts", TOOL)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


# alice and the-crew have their 2026 chart; bob (a failed rebuild) has only the legacy one; carol never had
# a legacy chart; dave has only the legacy og files.
BUCKET = [
  f"{P}users/alice/chart.json", f"{P}users/alice/og.html", f"{P}users/alice/og.png",
  f"{P}users/alice/2026/chart.json", f"{P}users/alice/2026/og.html", f"{P}users/alice/2020/all/chart.json",
  f"{P}users/bob/chart.json", f"{P}users/bob/og.html",
  f"{P}users/carol/2026/chart.json",
  f"{P}users/dave/og.html", f"{P}users/dave/2026/chart.json",
  f"{P}groups/the-crew/chart.json", f"{P}groups/the-crew/og.html", f"{P}groups/the-crew/2026/chart.json",
  f"{P}groups/the-crew/chart_x.json",
]  # fmt: skip


class FakeAws:
  def __init__(self, keys=BUCKET):
    self.keys, self.calls, self.deleted = list(keys), [], []

  def __call__(self, args):
    self.calls.append(args)
    if args[:2] == ["s3api", "list-objects-v2"]:
      assert args[args.index("--bucket") + 1] == "kamp-aoty-staging-site" or "prod" in args[3]
      prefix = args[args.index("--prefix") + 1]
      return {"Contents": [{"Key": k} for k in self.keys if k.startswith(prefix)]}
    if args[:2] == ["s3api", "delete-objects"]:
      body = json.loads(args[args.index("--delete") + 1])
      self.deleted += [o["Key"] for o in body["Objects"]]
      return {}
    raise AssertionError(args)


def _run(dl, aws, **kw):
  logs = []
  out = dl.run(aws, kw.pop("env", "staging"), now=NOW, log=logs.append, **kw)
  return out, "\n".join(logs)


def test_a_dry_run_deletes_nothing_and_reports_the_orphan(dl):
  aws = FakeAws()
  out, log = _run(dl, aws)
  assert aws.deleted == [] and not any(c[1] == "delete-objects" for c in aws.calls)
  assert out == {"deleted": 0, "would_delete": 2, "orphans": 1}
  assert "DRY RUN" in log and "orphan, kept: user " in log and "bob" not in log  # users by hash only


def _check_yes(dl):
  aws = FakeAws()
  out, _ = _run(dl, aws, yes=True)
  # Only the legacy chart.json of those with a 2026 chart; og files, per-year files and bob's kept.
  assert sorted(aws.deleted) == [f"{P}groups/the-crew/chart.json", f"{P}users/alice/chart.json"]
  assert out["deleted"] == 2 and out["orphans"] == 1


def test_yes_deletes_only_legacy_charts_with_a_per_year_sibling(dl):
  _check_yes(dl)


def test_positive_control_without_the_sibling_check_the_orphan_would_go(dl, monkeypatch):
  monkeypatch.setattr(dl, "has_year", lambda *a: True)
  with pytest.raises(AssertionError):
    _check_yes(dl)


def test_og_files_go_only_with_og(dl):
  aws = FakeAws()
  _run(dl, aws, yes=True, og=True)
  assert sorted(aws.deleted) == sorted([
    f"{P}users/alice/chart.json", f"{P}users/alice/og.html", f"{P}users/alice/og.png",
    f"{P}users/dave/og.html",
    f"{P}groups/the-crew/chart.json", f"{P}groups/the-crew/og.html",
  ])  # fmt: skip
  assert f"{P}users/bob/og.html" not in aws.deleted  # an orphan keeps every file


def test_prod_needs_the_typed_env_name(dl):
  prod = [k.replace("toys/aoty-staging/", "toys/aoty/") for k in BUCKET]
  aws = FakeAws(prod)
  with pytest.raises(dl.RefuseError):
    _run(dl, aws, env="prod", yes=True, ask=lambda prompt: "staging")
  assert aws.deleted == []
  _run(dl, aws, env="prod", ask=lambda prompt: pytest.fail("a dry run never asks"))
  assert aws.deleted == []
  _run(dl, aws, env="prod", yes=True, ask=lambda prompt: "prod")
  assert sorted(aws.deleted) == [
    "toys/aoty/data/groups/the-crew/chart.json",
    "toys/aoty/data/users/alice/chart.json",
  ]


def test_deletes_are_batched_under_the_s3_limit(dl, monkeypatch):
  monkeypatch.setattr(dl, "DELETE_OBJECTS_MAX", 1)
  aws = FakeAws()
  _run(dl, aws, yes=True)
  assert sum(c[1] == "delete-objects" for c in aws.calls) == 2


def test_the_default_year_follows_the_clock(dl):
  # After Feb 1 2027 the sibling must be 2027's: alice's 2026 chart no longer clears her legacy one.
  aws = FakeAws()
  out = dl.run(aws, "staging", now=calendar.timegm((2027, 2, 2, 0, 0, 0)), log=lambda s: None)
  assert out["would_delete"] == 0 and out["orphans"] == 3  # alice, bob and the-crew

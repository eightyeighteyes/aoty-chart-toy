"""The uptime check (lambdas/uptime, AOTY-27): its rules, and the handler with fakes."""

import importlib.util
import json
from pathlib import Path

import pytest
import uptime_core

HANDLER = Path(__file__).resolve().parent.parent / "lambdas" / "uptime" / "handler.py"


@pytest.fixture
def mods():
  # Every Lambda's entry point is handler.py, so load this one under its own name.
  spec = importlib.util.spec_from_file_location("uptime_handler", HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return uptime_core, module


BASE = "/toys/aoty-staging/"
SHELL = b'<html><head><base href="/toys/aoty-staging/"></head></html>'
HEALTH = json.dumps({"ok": True, "source": "lambdas/api"}).encode()
CHART = json.dumps({"version": 1, "rankings": {"track": [], "album": []}}).encode()


def test_urls_include_chart_only_with_a_user(mods):
  core, _ = mods
  assert core.urls("https://kamp.fm/", BASE, None, 2026) == {
    "shell": "https://kamp.fm/toys/aoty-staging/",
    "health": "https://kamp.fm/toys/aoty-staging/api/health",
  }
  # The per-year path (AOTY-126): the legacy yearless chart.json is no longer written.
  assert core.urls("https://kamp.fm", BASE, "alice", 2026)["chart"] == (
    "https://kamp.fm/toys/aoty-staging/data/users/alice/2026/chart.json"
  )


@pytest.mark.parametrize(
  "check,status,body,expected",
  [
    ("shell", 200, SHELL, None),
    ("shell", 200, b"<html>/toys/aoty/</html>", "not this env's shell"),
    ("shell", 503, SHELL, "status 503"),
    ("health", 200, HEALTH, None),
    ("health", 200, json.dumps({"source": "placeholder"}).encode(), "not the deployed api"),
    ("health", 200, b"<html>", "not a JSON object"),
    ("health", None, b"", "status None"),
    ("chart", 200, CHART, None),
    ("chart", 200, b"[]", "not a JSON object"),
    ("chart", 200, b"{}", "no rankings"),
    ("chart", 404, b"", "status 404"),
  ],
)
def test_judge(mods, check, status, body, expected):
  core, _ = mods
  assert core.judge(check, BASE, status, body) == expected


DEC_2026 = 1797724800.0  # 2026-12-20 00:00 UTC: the default year is 2026
JAN_2027 = 1798934400.0  # 2027-01-03 00:00 UTC: still 2026 (the default turns over on Feb 1)
FEB_2027 = 1801612800.0  # 2027-02-03 00:00 UTC: the default year is 2027


def _deps(handler, answers, user="alice", now=DEC_2026):
  fetched = []

  def fetch(url):
    fetched.append(url)
    for suffix, answer in answers.items():
      if url.endswith(suffix):
        return answer
    raise AssertionError(url)

  env = {"BASE_PATH": BASE, "AOTY_ENV": "staging"}
  return handler.Deps(env=env, fetch=fetch, user=lambda: user, clock=lambda: now), fetched


def _emf(capsys):
  lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if '"_aws"' in x]
  assert len(lines) == 1
  return lines[0]


GOOD = {"aoty-staging/": (200, SHELL), "api/health": (200, HEALTH), "chart.json": (200, CHART)}


def test_all_up_emits_zero_failures(mods, capsys):
  _, handler = mods
  deps, fetched = _deps(handler, GOOD)
  out = handler.handler({}, None, deps)
  assert out["failures"] == 0 and len(fetched) == 3
  line = _emf(capsys)
  assert (line["UptimeFailures"], line["Environment"]) == (0, "staging")
  # One uptime metric (AOTY-171): uptime-silent counts UptimeFailures' samples, so a 0 is still written.
  assert line["_aws"]["CloudWatchMetrics"][0]["Metrics"] == [{"Name": "UptimeFailures", "Unit": "Count"}]
  assert "UptimeChecks" not in line


@pytest.mark.parametrize(("tier", "declared"), [("full", True), ("basic", True), ("none", False)])
def test_the_metric_follows_the_alarm_tier(mods, capsys, monkeypatch, tier, declared):
  _, handler = mods
  monkeypatch.setenv("AOTY_METRICS", tier)
  deps, _ = _deps(handler, GOOD)
  handler.handler({}, None, deps)
  (line,) = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
  assert ("_aws" in line) == declared and line["UptimeFailures"] == 0


def test_the_chart_check_reads_the_default_years_chart(mods, capsys):
  _, handler = mods
  for now, year in ((DEC_2026, 2026), (JAN_2027, 2026)):
    deps, fetched = _deps(handler, GOOD, now=now)
    assert handler.handler({}, None, deps)["failures"] == 0
    assert [u for u in fetched if u.endswith("chart.json")] == [
      f"https://kamp.fm/toys/aoty-staging/data/users/alice/{year}/chart.json"
    ]


@pytest.mark.parametrize("missing", [404, 403])
def test_a_missing_default_year_falls_back_to_the_year_before(mods, capsys, missing):
  # After Feb 1 the uptime user's new year has no chart until they sync it; last year's is settled.
  _, handler = mods
  answers = {"/2027/chart.json": (missing, b""), **GOOD}
  deps, fetched = _deps(handler, answers, now=FEB_2027)
  out = handler.handler({}, None, deps)
  assert out["failures"] == 0 and out["results"]["chart"] is None
  assert [u.rsplit("/users/", 1)[1] for u in fetched if u.endswith("chart.json")] == [
    "alice/2027/chart.json",
    "alice/2026/chart.json",
  ]


def test_a_broken_default_year_chart_does_not_fall_back(mods, capsys):
  _, handler = mods
  deps, fetched = _deps(handler, {**GOOD, "chart.json": (200, b"{}")}, now=FEB_2027)
  assert handler.handler({}, None, deps)["results"]["chart"] == "no rankings"
  assert sum(u.endswith("chart.json") for u in fetched) == 1


def test_both_years_missing_fails_with_the_fallbacks_status(mods, capsys):
  _, handler = mods
  deps, _ = _deps(handler, {**GOOD, "chart.json": (404, b"")}, now=FEB_2027)
  assert handler.handler({}, None, deps)["results"]["chart"] == "status 404"


def test_failed_checks_are_counted_and_the_user_is_never_logged(mods, capsys, caplog):
  _, handler = mods
  deps, _ = _deps(handler, {**GOOD, "chart.json": (404, b""), "api/health": (502, b"")})
  assert handler.handler({}, None, deps)["failures"] == 2
  assert _emf(capsys)["UptimeFailures"] == 2
  assert "alice" not in caplog.text


def test_no_user_skips_the_chart_without_failing(mods, capsys):
  _, handler = mods
  deps, fetched = _deps(handler, GOOD, user=None)
  out = handler.handler({}, None, deps)
  assert out["failures"] == 0 and out["results"]["chart"] == "skipped"
  assert not any(u.endswith("chart.json") for u in fetched)


def test_a_crash_still_emits_and_counts_as_a_failure(mods, capsys):
  _, handler = mods

  def boom():
    raise RuntimeError("ssm down")

  deps = handler.Deps(env={"BASE_PATH": BASE, "AOTY_ENV": "prod"}, fetch=None, user=boom, clock=lambda: 1.0)
  assert handler.handler({}, None, deps)["failures"] == 1
  line = _emf(capsys)
  assert line["UptimeFailures"] == 1

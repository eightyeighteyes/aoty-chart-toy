"""The CloudWatch metric budget (AOTY-170, AOTY-155's findings).

Custom metrics are billed per name per env for every hour that gets a datapoint, and 82% of the bill was
the mb lane's empty 5-minute runs declaring ~20 names. The rule: a kamp-aoty EMF metric name is declared
only where an alarm in infra/modules/stack/alarms.tf reads it; every other value stays a plain field on
the same line (Logs Insights reads those free). An empty mb run declares none at all.

Every emitter is run here with fakes and its printed lines collected, so the checks see what the code
really prints, and alarms.tf and dashboard.tf are parsed so nothing an alarm or a widget reads can stop
being written.
"""

import importlib.util
import json
import re
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_mb_handler as tmb

import build as index_build
from common import fakelastfm, guardrails, lastfm

ROOT = Path(__file__).resolve().parent.parent
STACK = ROOT / "infra" / "modules" / "stack"
NOW = 1_795_000_000

# Read by no alarm: tools/load_test.py reads it with get-metric-data, and only the sandbox load test's
# fake Last.fm writes it.
NOT_ALARMED_OK = {"FakeLastfmCalls"}
MAX_NAMES = 13

# Files that print an EMF line. A new one must be run by `emitted_lines` below (test_every_emitter_...).
EMITTERS = {
  "lambdas/mb/handler.py",
  "lambdas/chart/handler.py",
  "lambdas/sync/handler.py",
  "lambdas/api/handler.py",
  "lambdas/uptime/handler.py",
  "lambdas/common/emf.py",
  "lambdas/common/lastfm.py",
  "lambdas/common/guardrails.py",
  "lambdas/common/fakelastfm.py",
  "jobs/index/build.py",
}

# A tidy busy-run metric set: exactly what mb-slow and mb-throttled read.
MB_ALARMED = {"MbRequests", "MbThrottled", "AlbumsResolved", "AlbumsMissed", "AlbumsFailed", "RunSeconds"}


def load(name, rel):
  spec = importlib.util.spec_from_file_location(name, ROOT / rel)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def printed(capsys):
  return [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]


def declared(line):
  """The metric names a line declares ([] when it has no _aws block)."""
  return [m["Name"] for d in line.get("_aws", {}).get("CloudWatchMetrics", []) for m in d["Metrics"]]


# ---- the emitters, run with fakes -----------------------------------------------------------


def mb_run(capsys, *, messages):
  h = load("mb_handler_budget", "lambdas/mb/handler.py")
  deps, sqs, clock = tmb.world(h, years={f"A{i}": "2026-02-02" for i in range(messages)})
  for i in range(messages):
    sqs.send("q/cold", tmb.msg(f"A{i}"))
  out = h.handler({}, tmb.Context(clock, 900), deps)
  assert out["messages"] == messages
  return printed(capsys)[-1]


def emitted_lines(capsys, monkeypatch):
  """{emitter: [lines]} for every code path that prints an EMF line."""
  lines = defaultdict(list)
  env = {"AOTY_ENV": "test"}
  clock = lambda: NOW  # noqa: E731

  lines["mb (busy)"].append(mb_run(capsys, messages=2))
  lines["mb (empty)"].append(mb_run(capsys, messages=0))
  # With a usable index, which the fake world above hasn't got (IndexAgeHours is left out without one).
  mb = load("mb_handler_budget", "lambdas/mb/handler.py")
  mb_deps = SimpleNamespace(env=env, clock=clock, mb=SimpleNamespace(summary=lambda: defaultdict(int)))
  mb._emit(mb_deps, defaultdict(int, messages=1, resolved=1), {"hot": 3}, 2.0, False, False, index_age=5.0)
  lines["mb (index)"] += printed(capsys)

  chart = load("chart_handler_budget", "lambdas/chart/handler.py")
  chart._emit(SimpleNamespace(env=env, clock=clock), defaultdict(int, built=2, failed=1), 3.2, lastfm_calls=4)
  lines["chart"] += printed(capsys)

  sync = load("sync_handler_budget", "lambdas/sync/handler.py")
  for outcome in ("done", "failed", "partial"):
    sync._emit(SimpleNamespace(env=env, clock=clock), outcome, {"weeks": 3}, 1.5, 2)
  lines["sync"] += printed(capsys)

  monkeypatch.setenv("AOTY_ENV", "test")
  api = load("api_handler_budget", "lambdas/api/handler.py")
  for action in ("sync", "group_create", "group_sync", "auth_callback", "me"):

    def dispatch(event, context, deps, info, action=action):
      info.update(action=action, lastfm_calls=1)
      return {"statusCode": 200, "body": "{}"}

    monkeypatch.setattr(api, "_dispatch", dispatch)
    api.handler({}, None)
  lines["api"] += printed(capsys)

  uptime = load("uptime_handler_budget", "lambdas/uptime/handler.py")
  uptime._emit(SimpleNamespace(env=env, clock=clock), 1)
  lines["uptime"] += printed(capsys)

  monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "kamp-aoty-test-sync")
  lastfm._emit_error("user.getInfo", 8)
  guardrails._emit_bad("test", 1)
  fakelastfm._emit("user.getInfo")
  lines["common"] += printed(capsys)

  deps = SimpleNamespace(env=env, clock=clock)
  index_build.emit(deps, {"skipped": True, "dump": "20261101-000000"}, 1.0)
  index_build.emit(deps, {"dump": "20261101-000000", "records": 5, "titles": 4, "rechecks_changed": 1}, 9.0)
  lines["index build"] += printed(capsys)
  return lines


@pytest.fixture
def lines(capsys, monkeypatch):
  return emitted_lines(capsys, monkeypatch)


def all_declared(lines):
  return {n for ls in lines.values() for line in ls for n in declared(line)}


def all_keys(lines):
  return {k for ls in lines.values() for line in ls for k in line}


# ---- what infra reads ------------------------------------------------------------------------


def alarm_metrics():
  """kamp-aoty metric names alarms.tf reads: simple `metric = "X"` and math `tomap({ k = "X" })`."""
  text = (STACK / "alarms.tf").read_text(encoding="utf-8")
  names = set()
  starts = [m.start() for m in re.finditer(r'namespace\s*=\s*"kamp-aoty"', text)]
  for start in starts:
    nxt = text.find("namespace", start + 10)
    block = text[start : nxt if nxt != -1 else len(text)]
    if m := re.search(r'\bmetric\s*=\s*"(\w+)"', block):
      names.add(m.group(1))
    if m := re.search(r"\bmetrics\s*=\s*tomap\(\{(.*?)\}\)", block, re.S):
      names |= set(re.findall(r'"(\w+)"', m.group(1)))
  assert {"MbRequests", "RunSeconds", "UptimeChecks", "ChartFailures"} <= names  # the parse found them
  return names


def dashboard_text():
  return (STACK / "dashboard.tf").read_text(encoding="utf-8")


def dashboard_metrics():
  return set(re.findall(r'\["kamp-aoty",\s*"(\w+)"', dashboard_text()))


def dashboard_log_fields():
  """CamelCase fields the dashboard's Logs Insights queries read (sum(X), pct(X, ...), ispresent(X),
  `fields @timestamp, X`)."""
  text = dashboard_text()
  return set(re.findall(r"\b(?:sum|pct|max|min|avg|latest|ispresent)\(([A-Z]\w*)", text)) | set(
    re.findall(r"fields @timestamp, ([A-Z]\w*)", text)
  )


# ---- tests -----------------------------------------------------------------------------------


def test_an_empty_mb_run_declares_no_metric_and_keeps_its_fields(capsys):
  line = mb_run(capsys, messages=0)
  assert declared(line) == [] and "_aws" not in line
  assert line["messages"] == 0 and line["MbRequests"] == 0 and line["Environment"] == "test"


def test_a_busy_mb_run_declares_exactly_what_mb_slow_and_mb_throttled_read(capsys):
  line = mb_run(capsys, messages=2)
  assert set(declared(line)) == MB_ALARMED
  assert line["AlbumsResolved"] == 2 and line["RunSeconds"] >= 0
  # The rest stay on the line as plain fields, for Logs Insights and the dashboard.
  assert {"IndexHits", "MbDeadlineStops", "TracksReused", "LastfmCalls", "HotQueueDepth"} <= set(line)


def test_every_declared_metric_is_read_by_an_alarm(lines):
  unread = all_declared(lines) - alarm_metrics() - NOT_ALARMED_OK
  assert not unread, f"metrics no alarm reads (make them plain fields): {sorted(unread)}"


def test_at_most_thirteen_metric_names_across_every_emitter(lines):
  names = all_declared(lines)
  assert len(names) <= MAX_NAMES, sorted(names)


def test_every_metric_an_alarm_or_dashboard_widget_reads_is_still_emitted(lines):
  emitted = all_declared(lines)
  missing = (alarm_metrics() | dashboard_metrics()) - emitted
  assert not missing, f"read by an alarm or widget but never emitted: {sorted(missing)}"
  # The one kamp-aoty metric no code emits: the access-log filter's, with the env in its name.
  assert "api_server_errors_metric" in (STACK / "api.tf").read_text(encoding="utf-8")


def test_every_field_a_dashboard_query_reads_is_on_some_line(lines):
  missing = dashboard_log_fields() - all_keys(lines)
  assert not missing, f"Logs Insights widgets read fields nothing writes: {sorted(missing)}"


def test_every_emitter_is_in_the_budget_harness():
  found = set()
  for top in ("lambdas", "jobs"):
    for path in (ROOT / top).rglob("*.py"):
      text = path.read_text(encoding="utf-8")
      if "node_modules" not in path.parts and (
        "CloudWatchMetrics" in text or re.search(r"emf\.(emit|line)\(", text)
      ):
        found.add(path.relative_to(ROOT).as_posix())
  assert found == EMITTERS

"""The shared EMF line (lambdas/common/emf.py, AOTY-41)."""

import json

import pytest

from common import emf


@pytest.fixture(autouse=True)
def no_tier(monkeypatch):
  monkeypatch.delenv("AOTY_METRICS", raising=False)


def test_line_has_metrics_as_cloudwatch_metrics_and_fields_as_plain_properties():
  out = emf.line("prod", {"UptimeFailures": (1, "Count"), "ChartFailures": (7, "Count")}, clock=lambda: 2.5,
                 outcome="done", weeks=4)  # fmt: skip
  assert out["_aws"]["Timestamp"] == 2500
  (directive,) = out["_aws"]["CloudWatchMetrics"]
  assert directive == {
    "Namespace": "kamp-aoty",
    "Dimensions": [["Environment"]],
    "Metrics": [{"Name": "UptimeFailures", "Unit": "Count"}, {"Name": "ChartFailures", "Unit": "Count"}],
  }
  assert (out["Environment"], out["UptimeFailures"], out["ChartFailures"]) == ("prod", 1, 7)
  assert (out["outcome"], out["weeks"]) == ("done", 4)


@pytest.mark.parametrize(
  ("tier", "names"),
  [("full", ["UptimeFailures", "ChartFailures"]), ("basic", ["UptimeFailures"]), ("none", [])],
)
def test_the_metric_tier_decides_what_is_declared_and_the_rest_stay_fields(monkeypatch, tier, names):
  # AOTY-171: AOTY_METRICS is the env's alarm tier; a metric that tier's alarms don't read is a plain field.
  monkeypatch.setenv("AOTY_METRICS", tier)
  out = emf.line("prod", {"UptimeFailures": (0, "Count"), "ChartFailures": (2, "Count")}, clock=lambda: 1)
  got = [m["Name"] for m in out.get("_aws", {}).get("CloudWatchMetrics", [{"Metrics": []}])[0]["Metrics"]]
  assert got == names and ("_aws" in out) == bool(names)
  assert (out["UptimeFailures"], out["ChartFailures"]) == (0, 2)


def test_a_name_no_tier_has_is_never_declared():
  # The tiers are the registry: an unalarmed name can't become a billed metric by being passed as one.
  out = emf.line("prod", {"SyncsDone": (1, "Count")}, clock=lambda: 1)
  assert out == {"Environment": "prod", "SyncsDone": 1}


def test_an_unset_tier_is_full():
  # Tests and laptop tools; Terraform sets AOTY_METRICS on every function.
  out = emf.line("prod", {"UptimeFailures": (0, "Count"), "ChartFailures": (2, "Count")}, clock=lambda: 1)
  assert [m["Name"] for m in out["_aws"]["CloudWatchMetrics"][0]["Metrics"]] == [
    "UptimeFailures",
    "ChartFailures",
  ]


def test_a_line_with_no_metrics_is_plain_fields_with_no_aws_block():
  # AOTY-170: a metric is billed per hour it gets a datapoint, so a line with nothing alarmed declares
  # nothing (an empty directive is pointless, and an unread name is ~$0.30/month per env).
  out = emf.line("prod", {}, clock=lambda: 2.5, outcome="done", SyncsDone=1)
  assert out == {"Environment": "prod", "outcome": "done", "SyncsDone": 1}


def test_emit_prints_one_compact_json_line(capsys):
  emf.emit("staging", {"ChartFailures": (1, "Count")}, clock=lambda: 0, outcome="done")
  (text,) = capsys.readouterr().out.splitlines()
  assert json.loads(text)["ChartFailures"] == 1 and ", " not in text

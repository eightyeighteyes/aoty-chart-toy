"""The shared EMF line (lambdas/common/emf.py, AOTY-41)."""

import json

from common import emf


def test_line_has_metrics_as_cloudwatch_metrics_and_fields_as_plain_properties():
  out = emf.line("prod", {"SyncsDone": (1, "Count"), "LastfmCalls": (7, "Count")}, clock=lambda: 2.5,
                 outcome="done", weeks=4)  # fmt: skip
  assert out["_aws"]["Timestamp"] == 2500
  (directive,) = out["_aws"]["CloudWatchMetrics"]
  assert directive == {
    "Namespace": "kamp-aoty",
    "Dimensions": [["Environment"]],
    "Metrics": [{"Name": "SyncsDone", "Unit": "Count"}, {"Name": "LastfmCalls", "Unit": "Count"}],
  }
  assert (out["Environment"], out["SyncsDone"], out["LastfmCalls"]) == ("prod", 1, 7)
  assert (out["outcome"], out["weeks"]) == ("done", 4)


def test_a_line_with_no_metrics_is_plain_fields_with_no_aws_block():
  # AOTY-170: a metric is billed per hour it gets a datapoint, so a line with nothing alarmed declares
  # nothing (an empty directive is pointless, and an unread name is ~$0.30/month per env).
  out = emf.line("prod", {}, clock=lambda: 2.5, outcome="done", SyncsDone=1)
  assert out == {"Environment": "prod", "outcome": "done", "SyncsDone": 1}


def test_emit_prints_one_compact_json_line(capsys):
  emf.emit("staging", {"X": (1, "Count")}, clock=lambda: 0)
  (text,) = capsys.readouterr().out.splitlines()
  assert json.loads(text)["X"] == 1 and ", " not in text

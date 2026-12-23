"""One CloudWatch Embedded Metric Format line (AOTY-41): namespace kamp-aoty, dimension Environment.

  emf.emit(env, {"ChartFailures": (0, "Count")}, outcome="done", ChartsBuilt=2)

metrics become CloudWatch metrics; fields are plain properties, searchable with Logs Insights but free.
**A metric name only where an alarm reads it** (AOTY-170): a name is billed (~$0.30/month per env past
the free 10) for every hour it gets a datapoint, so a value only the dashboard shows is a field, drawn by
a Logs Insights widget. tests/test_metric_budget.py holds every emitter to infra's alarms. A line with no
metrics has no `_aws` block at all. Never put a username in a field: use the logs' hash. lastfm,
guardrails, uptime and fakelastfm build their one-metric lines by hand.
"""

import json
import time

NAMESPACE = "kamp-aoty"


def line(env, metrics, *, clock=time.time, **fields):
  """The line as a dict. metrics: {name: (value, unit)}; with none, plain fields only."""
  out = {}
  if metrics:
    out["_aws"] = {
      "Timestamp": int(clock() * 1000),
      "CloudWatchMetrics": [
        {
          "Namespace": NAMESPACE,
          "Dimensions": [["Environment"]],
          "Metrics": [{"Name": n, "Unit": u} for n, (_, u) in metrics.items()],
        }
      ],
    }
  return {**out, "Environment": env, **fields, **{n: v for n, (v, _) in metrics.items()}}


def emit(env, metrics, *, clock=time.time, flush=False, **fields):
  print(json.dumps(line(env, metrics, clock=clock, **fields), separators=(",", ":")), flush=flush)

"""One CloudWatch Embedded Metric Format line (AOTY-41): namespace kamp-aoty, dimension Environment.

  emf.emit(env, {"ChartFailures": (0, "Count")}, outcome="done", ChartsBuilt=2)

metrics become CloudWatch metrics; fields are plain properties, searchable with Logs Insights but free.
**A metric name only where an alarm reads it** (AOTY-170), **and only in an env that has that alarm**
(AOTY-171): a name is billed (~$0.30/month per env past the free 10) for every hour it gets a datapoint.
`AOTY_METRICS` is the env's alarm tier (Terraform sets it from the same value as `alarms`), and `TIERS`
says which names each tier declares; any other metric passed in is written as a plain field under the
same name. tests/test_metric_budget.py holds every tier to the alarms in infra's alarms.tf. A line with
no metric declared has no `_aws` block at all. Never put a username in a field: use the logs' hash.
"""

import json
import os
import time

NAMESPACE = "kamp-aoty"
TIER_VAR = "AOTY_METRICS"
TIERS = {
  # chart-failures and the two uptime alarms; FakeLastfmCalls is the sandbox load test's (it sets full).
  "full": frozenset({"ChartFailures", "UptimeFailures", "FakeLastfmCalls"}),
  "basic": frozenset({"UptimeFailures"}),  # uptime-failing and uptime-silent
  "none": frozenset(),
}


def tier_metrics():
  """The names this env declares. Unset is full: tests and laptop tools (every function has it set)."""
  return TIERS.get(os.environ.get(TIER_VAR) or "full", TIERS["full"])


def line(env, metrics, *, clock=time.time, **fields):
  """The line as a dict. metrics: {name: (value, unit)}; those the tier doesn't declare are fields."""
  declared = tier_metrics()
  names = [(n, u) for n, (_, u) in metrics.items() if n in declared]
  out = {}
  if names:
    out["_aws"] = {
      "Timestamp": int(clock() * 1000),
      "CloudWatchMetrics": [
        {
          "Namespace": NAMESPACE,
          "Dimensions": [["Environment"]],
          "Metrics": [{"Name": n, "Unit": u} for n, u in names],
        }
      ],
    }
  return {**out, "Environment": env, **fields, **{n: v for n, (v, _) in metrics.items()}}


def emit(env, metrics, *, clock=time.time, flush=False, **fields):
  print(json.dumps(line(env, metrics, clock=clock, **fields), separators=(",", ":")), flush=flush)

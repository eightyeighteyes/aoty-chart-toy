"""The alarm set (AOTY-171, AOTY-155's option F1, user decision 2026-12-22).

The account's first 10 alarm units are free, so prod keeps F1's ten, plus one deliberate eleventh,
dlq-sync-history (AOTY-164, user decision 2026-12-22, ~$0.10/month), and staging and sandbox none.
alarms.tf is parsed here (no Terraform run): each `*_alarms` local's entries, the DLQ for_each expanded
from queues.tf's queues, and each env's `alarms` tier. A metric-math alarm bills per inner metric, so
none is left. test_metric_budget.py uses the same parse for the metrics each tier's alarms read.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STACK = ROOT / "infra" / "modules" / "stack"
ENVS = ROOT / "infra" / "envs"

F1 = {
  "dlq-chart",
  "dlq-sync",
  "dlq-mb-hot",
  "dlq-mb-cold",
  "uptime-failing",
  "uptime-silent",
  "chart-backlog",
  "api-5xx",
  "chart-failures",
  "mb-hot-age",
}
# The one deliberate addition to F1's ten (AOTY-164, user decision 2026-12-22, option A): the history
# sync queue's own DLQ alarm, the 11th unit (~$0.10/month).
PROD = F1 | {"dlq-sync-history"}
# The locals whose entries every tier but "none" has; any other `*_alarms` local's are "full" only.
BASIC_SECTIONS = {"dlq_alarms", "basic_alarms"}


def _read(path):
  return path.read_text(encoding="utf-8")


def queue_keys():
  text = _read(STACK / "queues.tf").split("queues = {", 1)[1].split("\n  }", 1)[0]
  return re.findall(r"^    ([a-z][a-z0-9-]*) = \{", text, re.M)


def _names(head):
  """The alarm names one entry's head makes: `name = {`, or a for over a list or the DLQs."""
  if m := re.match(r"([a-z][a-z0-9-]*) = \{$", head):
    return [m.group(1)]
  if m := re.match(r'for (\w+) in \[([^\]]*)\] : "\$\{\w+\}([a-z0-9-]*)" => \{$', head):
    return [f"{x}{m.group(3)}" for x in re.findall(r'"([^"]+)"', m.group(2))]
  if m := re.match(r'for \w+, \w+ in aws_sqs_queue\.dlq : "([a-z-]*)\$\{\w+\}" => \{$', head):
    return [f"{m.group(1)}{k}" for k in queue_keys()]
  raise AssertionError(f"an alarm entry this parse doesn't know: {head!r}")


def alarm_entries():
  """{name: {"section", "body"}} for every entry of every `*_alarms` local in alarms.tf."""
  lines = _read(STACK / "alarms.tf").splitlines()
  out, section, i = {}, None, 0
  while i < len(lines):
    line = lines[i]
    if m := re.match(r"^  ([a-z_]+) = ", line):
      section = m.group(1)
    head = line.strip()
    indent = len(line) - len(line.lstrip())
    is_entry = (
      indent >= 4
      and head.endswith("{")
      and (re.match(r"[a-z][a-z0-9-]* = \{$", head) or head.startswith("for "))
    )
    if section and section.endswith("_alarms") and is_entry:
      end = i + 1
      while not (lines[end].strip().startswith("}") and len(lines[end]) - len(lines[end].lstrip()) <= indent):
        end += 1
      body = "\n".join(lines[i + 1 : end])
      for name in _names(head):
        assert name not in out, f"{name} twice"
        out[name] = {"section": section, "body": body}
      i = end
    i += 1
  assert {"dlq-chart", "uptime-silent", "chart-failures"} <= set(out)  # the parse found them
  return out


def tier_alarms(tier):
  entries = alarm_entries()
  if tier == "none":
    return {}
  return {k: v for k, v in entries.items() if tier == "full" or v["section"] in BASIC_SECTIONS}


def attr(body, name):
  m = re.search(rf"^\s*{name}\s*=\s*\"([^\"]*)\"", body, re.M)
  return m.group(1) if m else None


def env_tiers():
  default = re.search(
    r'variable "alarms" \{.*?default\s*=\s*"(\w+)"', _read(STACK / "variables.tf"), re.S
  ).group(1)
  out = {}
  for env in ("prod", "staging", "sandbox"):
    m = re.search(r'^\s*alarms\s*=\s*"(\w+)"', _read(ENVS / env / "main.tf"), re.M)
    out[env] = m.group(1) if m else default
  return out


# ---- tests -----------------------------------------------------------------------------------


def test_prod_has_the_f1_ten_plus_dlq_sync_history_and_staging_and_sandbox_none():
  tiers = env_tiers()
  assert len(F1) == 10
  assert PROD - F1 == {"dlq-sync-history"}  # the only alarm past F1's ten
  assert {env: set(tier_alarms(t)) for env, t in tiers.items()} == {
    "prod": PROD,
    "staging": set(),
    "sandbox": set(),
  }


def test_the_basic_tier_is_the_dlqs_and_the_uptime_check():
  # No env uses it since AOTY-171; it stays a valid value (variables.tf), so it stays small.
  dlqs = {f"dlq-{k}" for k in queue_keys()} | {"dlq-chart"}
  assert set(tier_alarms("basic")) == dlqs | {"uptime-failing", "uptime-silent"}


def test_no_metric_math_alarm_is_left():
  # Each inner metric bills as an alarm unit (api-errors, mb-slow and mb-throttled were 3 alarms, 7 units).
  text = _read(STACK / "alarms.tf")
  assert 'resource "aws_cloudwatch_metric_alarm" "math"' not in text
  assert "metric_query" not in text


def test_functions_get_the_metric_tier_from_the_alarm_tier():
  # The same Terraform value (D): an env that alarms on nothing writes no metric.
  assert re.search(r"^\s*AOTY_METRICS\s*=\s*var\.alarms\b", _read(STACK / "functions.tf"), re.M)

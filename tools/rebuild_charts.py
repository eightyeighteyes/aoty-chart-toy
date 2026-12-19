"""Rebuild every chart in an env (AOTY-82): users with a chart, then every group.

  .venv/bin/python tools/rebuild_charts.py --env staging --dry-run   # counts only
  .venv/bin/python tools/rebuild_charts.py --env prod

For a change to the ranking rules: charts only rebuild after a sync (cooldown-gated) or a pending
poke, so users who don't visit would keep the old chart. A user event without requested_at
forces a build. A forced member build doesn't rebuild that member's groups (a group build after
their last sync already read them, AOTY-55), so each group gets its own event.

Requests go through the chart queue (AOTY-144), as every other chart request does: a direct invoke
would race the queue's serial builds. They're paced: a request is sent only while the queue holds at
most --max-queued, so live users' requests interleave rather than waiting behind the whole rebuild.
The builds' outcomes aren't returned to the tool: the chart Lambda's EMF line counts them
(ChartsBuilt / ChartFailures; the dashboard's chart widgets, or Logs Insights on
/aws/lambda/kamp-aoty-<env>-chart). Output names users by a hash only. Admin credentials (aws CLI).
"""

import argparse
import hashlib
import json
import subprocess
import sys
import time
import uuid

REGION = "us-east-1"
GROUP = "charts"  # common/chartq.GROUP: one message group, builds stay serial
PACE_WAIT_S = 10


def aws(args):
  out = subprocess.run(
    ["aws", *args, "--region", REGION, "--output", "json"], check=True, capture_output=True, text=True
  ).stdout
  return json.loads(out) if out.strip() else None


def _tag(name):
  return hashlib.sha256(name.encode()).hexdigest()[:10]  # as the Lambdas' logs


def users_with_charts(env):
  out = aws(["dynamodb", "scan", "--table-name", f"kamp-aoty-{env}-users",
             "--filter-expression", "attribute_exists(chart_built_at)",
             "--projection-expression", "username"])  # fmt: skip
  return sorted(it["username"]["S"] for it in out["Items"])


def groups(env):
  out = aws(["dynamodb", "scan", "--table-name", f"kamp-aoty-{env}-groups",
             "--filter-expression", "sk = :m AND begins_with(pk, :g)",
             "--expression-attribute-values", json.dumps({":m": {"S": "meta"}, ":g": {"S": "group#"}}),
             "--projection-expression", "pk"])  # fmt: skip
  return sorted(it["pk"]["S"].removeprefix("group#") for it in out["Items"])


def queue_url(env):
  return aws(["sqs", "get-queue-url", "--queue-name", f"kamp-aoty-{env}-chart.fifo"])["QueueUrl"]


def queued(url):
  attrs = aws(["sqs", "get-queue-attributes", "--queue-url", url, "--attribute-names",
               "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]  # fmt: skip
  return int(attrs["ApproximateNumberOfMessages"]) + int(attrs["ApproximateNumberOfMessagesNotVisible"])


def send(url, payload):
  """One chart request on the queue, with its own deduplication id (as common/chartq.send_chart)."""
  aws(["sqs", "send-message", "--queue-url", url, "--message-body", json.dumps(payload),
       "--message-group-id", GROUP, "--message-deduplication-id", uuid.uuid4().hex])  # fmt: skip


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--env", required=True, choices=["sandbox", "staging", "prod"])
  ap.add_argument("--dry-run", action="store_true", help="count what would be rebuilt; invoke nothing")
  ap.add_argument("--year", type=int, help="the chart year (default: the chart Lambda's default year)")
  ap.add_argument("--max-queued", type=int, default=5,
                  help="send only while the chart queue holds at most this many requests (default 5)")  # fmt: skip
  args = ap.parse_args()

  users, slugs = users_with_charts(args.env), groups(args.env)
  print(f"{args.env}: {len(users)} users with a chart, {len(slugs)} groups")
  if args.dry_run:
    return 0

  url = queue_url(args.env)
  # A user's every indexed chart (AOTY-119: each year and window, plus the legacy path); with --year,
  # that year's listened chart only. A group's the same way (AOTY-122: the meta's chart index).
  user_event = {"year": args.year} if args.year else {"rebuild": "all"}
  group_event = {"chart": {"year": args.year}} if args.year else {"rebuild": "all"}
  targets = [("user", u, {"username": u, **user_event}) for u in users] + [
    ("group", g, {"group": g, **group_event}) for g in slugs
  ]
  for i, (kind, name, payload) in enumerate(targets, 1):
    while queued(url) > args.max_queued:  # paced: live requests interleave
      time.sleep(PACE_WAIT_S)
    send(url, payload)
    label = _tag(name) if kind == "user" else name  # group slugs are public; usernames never printed
    print(f"  {i}/{len(targets)} {kind} {label}: queued")
  print(f"done: {len(targets)} requests queued. Their outcomes are the chart Lambda's ChartsBuilt / ChartFailures.")
  return 0


if __name__ == "__main__":
  sys.exit(main())

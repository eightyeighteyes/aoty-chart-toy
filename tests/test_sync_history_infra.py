"""The history sync queue's infrastructure (AOTY-164), read from the Terraform text.

CI's terraform validate can't see these: an event source mapping's maximum_concurrency against the
function's reserved concurrency is checked by AWS only at apply time (AOTY-144's staging failure), so
the sums are pinned here and the sandbox deploy is the real check."""

import re
from pathlib import Path

STACK = Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack"


def text(name):
  return (STACK / name).read_text()


def block(src, header):
  """The text of the block that starts with header, up to its closing brace (or bracket, for a header
  ending in "[")."""
  start = src.index(header)
  opener = "[" if header.endswith("[") else "{"
  closer = {"[": "]", "{": "}"}[opener]
  depth, i = 0, src.index(opener, start)
  while True:
    depth += {opener: 1, closer: -1}.get(src[i], 0)
    if depth == 0:
      return src[start : i + 1]
    i += 1


def test_the_history_queue_is_a_fifo_queue_with_the_sync_queues_visibility():
  src = text("queues.tf")
  m = re.search(r"sync-history = \{(.*?)\}", src, re.S)
  assert m and "fifo = true" in re.sub(r"\s+", " ", m.group(1))
  assert "6 * local.functions.sync.timeout" in m.group(1)


def test_the_history_mapping_has_its_own_cap_and_ignores_enabled():
  src = block(text("functions.tf"), 'resource "aws_lambda_event_source_mapping" "sync_history"')
  assert 'aws_sqs_queue.main["sync-history"].arn' in src
  assert 'aws_lambda_function.fn["sync"].arn' in src
  assert "batch_size              = 1" in src and "ReportBatchItemFailures" in src
  assert "maximum_concurrency = var.history_concurrency" in src
  assert "ignore_changes = [enabled]" in src


def test_sync_reserves_one_more_than_both_mappings_together():
  """Equal values let a stray direct invoke throttle a mapping into the DLQ (AOTY-26)."""
  assert "reserved = var.sync_concurrency + var.history_concurrency + 1" in text("functions.tf")
  var = block(text("variables.tf"), 'variable "history_concurrency"')
  assert "default     = 2" in var and "var.history_concurrency >= 2" in var


def test_the_roles_and_env_cover_both_queues():
  src = text("functions.tf")
  assert 'SYNC_HISTORY_QUEUE_URL = aws_sqs_queue.main["sync-history"].url' in src
  api = block(src, "api = [")
  assert 'aws_sqs_queue.main["sync"].arn, aws_sqs_queue.main["sync-history"].arn' in api
  sync = block(src, "sync = [")
  assert sync.count('aws_sqs_queue.main["sync-history"].arn') == 2  # consumed, and continued into


def test_the_dashboard_stays_within_fifty_metrics():
  src = text("dashboard.tf")
  queues = len(re.findall(r"^\s{4}[\w-]+ = \{\s*$", block(text("queues.tf"), "queues = {"), re.M))
  plain = len(re.findall(r'^\s*\["(?:AWS|kamp-aoty)', src, re.M))
  wrapped = len(re.findall(r'\[\["', src))
  total = plain + wrapped + queues  # the DLQ widget draws one metric per queue
  assert queues == 4 and total <= 50, total
  assert 'aws_sqs_queue.main["sync-history"].name' in src
  assert "Syncs by queue" in src

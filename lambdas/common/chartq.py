"""Chart requests go through one FIFO queue (AOTY-144), not async invokes of the chart Lambda.

The chart builder runs one build at a time. With async invokes, every request that arrived during a
run was throttled and retried with growing back-off: on staging (2026-12-19) requests waited up to
~22 minutes while the builder was busy a third of the time. The queue keeps the builds serial (every
request is in one message group, and FIFO delivers a group one message at a time) with nothing ever
throttled.

Every send carries its own deduplication id: identical bodies are real requests (two restyles in a
row, a pending poke after a processed one, a delete after a recreate), never duplicates to drop. The
builder's requested_at / read_at checks already make a repeated request cheap.

Pure apart from the client it's handed; the senders (sync, mb, api) pass their own SQS client.
"""

import json
import logging
import uuid

log = logging.getLogger()

GROUP = "charts"  # the one message group: builds stay strictly serial


def send_chart(sqs, url, payload):
  """Queue one chart request. Best effort, as the async invoke was: True when sent; a failure (or no
  queue configured) is logged and never fails the caller, whose own work is done."""
  if sqs is None or not url:
    log.error("no chart queue configured; chart request not sent")
    return False
  try:
    sqs.send_message(
      QueueUrl=url,
      MessageBody=json.dumps(payload, separators=(",", ":")),
      MessageGroupId=GROUP,
      MessageDeduplicationId=uuid.uuid4().hex,
    )
  except Exception:
    log.exception("could not queue a chart request")
    return False
  return True

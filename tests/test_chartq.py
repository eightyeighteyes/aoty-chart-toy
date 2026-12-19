"""AOTY-144: chart requests go through one FIFO queue, never an async invoke of the chart Lambda."""

import json
import re
from pathlib import Path

from common import chartq

ROOT = Path(__file__).resolve().parent.parent


class SQS:
  def __init__(self, fail=False):
    self.sent, self.fail = [], fail

  def send_message(self, **kw):
    if self.fail:
      raise RuntimeError("SQS down")
    self.sent.append(kw)


def test_a_request_goes_to_the_one_group_with_its_own_dedup_id():
  sqs = SQS()
  assert chartq.send_chart(sqs, "q/chart.fifo", {"username": "alice", "restyle": True}) is True
  assert chartq.send_chart(sqs, "q/chart.fifo", {"username": "alice", "restyle": True}) is True
  a, b = sqs.sent
  assert a["MessageGroupId"] == b["MessageGroupId"] == "charts"
  assert json.loads(a["MessageBody"]) == {"username": "alice", "restyle": True}
  # Two identical restyles are two requests: never deduplicated by their content.
  assert a["MessageDeduplicationId"] != b["MessageDeduplicationId"]


def test_a_failed_send_or_no_queue_is_logged_never_raised():
  assert chartq.send_chart(SQS(fail=True), "q/chart.fifo", {"pending": True}) is False
  assert chartq.send_chart(SQS(), "", {"pending": True}) is False
  assert chartq.send_chart(None, "q/chart.fifo", {"pending": True}) is False


def test_nothing_invokes_the_chart_function_any_more():
  """Only the queue starts the chart builder: a direct invoke would race its serial builds. The
  builder's own card invoke (another function) is the one invoke left in lambdas/; the chart package
  never sends to its own queue (a Lambda -> SQS -> Lambda loop)."""
  offenders = []
  for f in [*ROOT.joinpath("lambdas").rglob("*.py"), *ROOT.joinpath("tools").glob("*.py")]:
    text = f.read_text()
    if re.search(r'CHART_FUNCTION|-chart"\s*[,\]]|kamp-aoty-\{env\}-chart"', text):
      offenders.append(str(f.relative_to(ROOT)))
  assert offenders == []
  chart = ROOT.joinpath("lambdas", "chart", "handler.py").read_text()
  assert "send_chart" not in chart and "CHART_QUEUE_URL" not in chart

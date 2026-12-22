"""Which sync queue a listening year goes to (lambdas/common/syncq.py, AOTY-164)."""

import calendar

from common import syncq

DEC = calendar.timegm((2026, 12, 22, 12, 0, 0))
JAN = calendar.timegm((2027, 1, 15, 12, 0, 0))  # the default year is still 2026
FEB = calendar.timegm((2027, 2, 1, 0, 0, 0))  # it turns over to 2027

MAIN = "https://sqs.us-east-1.amazonaws.com/123/kamp-aoty-sandbox-sync.fifo"
HIST = "https://sqs.us-east-1.amazonaws.com/123/kamp-aoty-sandbox-sync-history.fifo"
ENV = {"SYNC_QUEUE_URL": MAIN, "SYNC_HISTORY_QUEUE_URL": HIST}
ARN = "arn:aws:sqs:us-east-1:123:"


def test_the_default_and_current_years_are_not_history():
  assert not syncq.is_history(2026, DEC)
  assert [y for y in (2025, 2026, 2027) if syncq.is_history(y, JAN)] == [2025]  # 2026 default, 2027 current
  assert [y for y in (2025, 2026, 2027) if syncq.is_history(y, FEB)] == [2025, 2026]
  assert syncq.is_history(2004, DEC) and syncq.is_history(1994, DEC)


def test_a_year_is_sent_to_its_own_queue():
  assert syncq.url_for(ENV, 2026, DEC) == MAIN
  assert syncq.url_for(ENV, 2025, DEC) == HIST
  assert syncq.url_for(ENV, 2026, JAN) == MAIN  # January's default year is last year: never behind a history


def test_without_the_history_queue_everything_goes_to_the_main_one():
  """Code deployed before (or without) the apply that made the queue: as it was before AOTY-164."""
  assert syncq.url_for({"SYNC_QUEUE_URL": MAIN}, 2004, DEC) == MAIN
  assert syncq.url_for({"SYNC_QUEUE_URL": MAIN, "SYNC_HISTORY_QUEUE_URL": ""}, 2004, DEC) == MAIN


def test_a_record_names_its_source_queue_by_arn():
  assert syncq.url_for_arn(ENV, ARN + "kamp-aoty-sandbox-sync-history.fifo") == HIST
  assert syncq.url_for_arn(ENV, ARN + "kamp-aoty-sandbox-sync.fifo") == MAIN
  # A direct invoke has no ARN; an unknown queue is treated as the main one, as before.
  assert syncq.url_for_arn(ENV, None) == MAIN
  assert syncq.url_for_arn(ENV, ARN + "something-else.fifo") == MAIN
  assert syncq.url_for_arn({"SYNC_QUEUE_URL": MAIN}, ARN + "kamp-aoty-sandbox-sync-history.fifo") == MAIN


def test_the_queue_name_is_for_logs():
  assert syncq.name_of(ENV, HIST) == "history" and syncq.name_of(ENV, MAIN) == "sync"

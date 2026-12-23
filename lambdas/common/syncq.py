"""Which sync queue a listening year goes to (AOTY-164).

SQS FIFO has no priority, so past years have a queue of their own: `sync-history`, with its own event
source mapping and workers. A since-release visit (1,150 messages for 50 members from 2004) then never
holds up a new user's current-year sync, and disabling that mapping stops history alone.

  sync          the default year (last year until Feb 1) and the current year
  sync-history  every other year

The rule is part A's (AOTY-163, `config.history_years`) without the registration clip: a year before
the account existed settles without a Last.fm call, so either queue would do, and history keeps the
main queue's place in line exact.

Both queues are FIFO with the username as the message group, so one user can have a sync running on
each at once (sync/handler.py keeps the account's shared fields safe). With SYNC_HISTORY_QUEUE_URL unset
(code deployed before the apply that creates the queue) everything goes to the main queue, as before.
"""

from common.config import current_year, default_year


def is_history(year, now):
  return year not in (default_year(now), current_year(now))


def url_for(env, year, now):
  """The queue URL a sync of year is sent to."""
  history = env.get("SYNC_HISTORY_QUEUE_URL")
  return history if history and is_history(year, now) else env["SYNC_QUEUE_URL"]


def _name(url_or_arn, sep):
  return str(url_or_arn or "").rsplit(sep, 1)[-1]


def url_for_arn(env, arn):
  """The URL of the queue a record came from (its eventSourceARN): the history queue when the names
  match, else the main queue (a direct invoke has no ARN)."""
  history = env.get("SYNC_HISTORY_QUEUE_URL")
  if history and arn and _name(arn, ":") == _name(history, "/"):
    return history
  return env["SYNC_QUEUE_URL"]


def name_of(env, url):
  """The queue's short name for logs and the metric line: history or sync."""
  return "history" if url and url == env.get("SYNC_HISTORY_QUEUE_URL") else "sync"

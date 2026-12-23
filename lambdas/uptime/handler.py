"""Uptime Lambda (AOTY-27): hourly, from EventBridge Scheduler, checks kamp.fm<base> is up.

uptime_core has the checks. One EMF line per run (common/emf, dimension Environment), its one metric
UptimeFailures: the checks that failed (a crash counts as one), written every run, 0 when all is well,
even when the run crashes. uptime-failing alarms on its Sum; uptime-silent on its SampleCount (the runs),
so a stopped schedule or function breaches (AOTY-171: UptimeChecks, the run count, is gone). Declared
only where the env's tier alarms on it (AOTY_METRICS full or basic: prod).
The chart check's user is the SSM String <SSM_PREFIX>uptime_user, set by hand so no username is
in the repo; missing means that check is skipped. Logs never name the user.
"""

import logging
import os
import time
import urllib.error
import urllib.request

import uptime_core as core

from common import emf
from common.config import default_year

log = logging.getLogger()
log.setLevel(logging.INFO)

ORIGIN = "https://kamp.fm"
TIMEOUT_S = 15
USER_AGENT = "kamp-aoty-uptime/1 (+https://kamp.fm/toys/aoty/)"


def fetch(url, timeout=TIMEOUT_S):
  """(status, body); status None when nothing answered."""
  req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
  try:
    with urllib.request.urlopen(req, timeout=timeout) as r:
      return r.status, r.read()
  except urllib.error.HTTPError as e:
    return e.code, e.read()
  except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
    log.warning("fetch failed: %s", type(e).__name__)
    return None, b""


class Deps:
  def __init__(self, *, env, fetch, user, clock=time.time):
    self.env, self.fetch, self.user, self.clock = env, fetch, user, clock

  @classmethod
  def from_env(cls):
    import boto3  # in the Lambda runtime; not needed by tests

    env = os.environ
    return cls(env=env, fetch=fetch, user=lambda: _ssm_user(boto3.client("ssm"), env["SSM_PREFIX"]))


def _ssm_user(ssm, prefix):
  try:
    value = ssm.get_parameter(Name=f"{prefix}uptime_user")["Parameter"]["Value"]
  except ssm.exceptions.ParameterNotFound:
    return None
  return value.strip().lower() or None


def handler(event, context, deps=None):
  deps = deps or Deps.from_env()
  failures, results = 1, {}  # until the checks finish, a crash counts as a failure
  try:
    results = run(deps)
    failures = sum(1 for r in results.values() if r not in (None, "skipped"))
  except Exception:
    log.exception("uptime run crashed")
  finally:
    _emit(deps, failures)
  return {"failures": failures, "results": results}


def run(deps):
  base = deps.env.get("BASE_PATH", "/")
  origin = deps.env.get("UPTIME_ORIGIN", ORIGIN)
  user = deps.user()
  year = default_year(deps.clock())
  results = {}
  for check, url in core.urls(origin, base, user, year).items():
    status, body = deps.fetch(url)
    if check == "chart" and status in core.MISSING:
      # After Feb 1 the user's new default year has no chart until they sync it; the year
      # before is settled and always there (AOTY-126).
      status, body = deps.fetch(core.chart_url(origin, base, user, year - 1))
    results[check] = core.judge(check, base, status, body)
  if "chart" not in results:
    results["chart"] = "skipped"
    log.warning("no uptime_user parameter: chart check skipped")
  for check in core.CHECKS:
    log.info("uptime %s: %s", check, results[check] or "ok")
  return results


def _emit(deps, failures):
  emf.emit(deps.env.get("AOTY_ENV", ""), {"UptimeFailures": (failures, "Count")}, clock=deps.clock)

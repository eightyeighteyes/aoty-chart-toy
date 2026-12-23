"""API Lambda (HTTP API, payload v2): health, sync requests and status (AOTY-22).

The function sees the full public path (/toys/aoty/api/... or /toys/aoty-staging/api/...)
because kamp.fm's CloudFront forwards it unchanged; BASE_PATH comes from Terraform. Every
answer, errors included, is Cache-Control: no-store.

  GET  <base>api/health               200 {ok, source, env, sha} (CD's smoke test)
  POST <base>api/users/<name>/sync    202 {queued: true, status} | 200 {queued: false, reason, status}
                                      (reason: in_progress, cooldown or paused)
                                      400 bad name, 404 no such Last.fm user, 415 not JSON,
                                      503 Last.fm or SQS unavailable, too busy for a new user
                                      (busy), or new users paused (paused)
  GET  <base>api/users/<name>/status  200 status (api_core.status) | 404 unknown user
  GET  <base>api/auth/start, GET <base>api/auth/callback/<nonce>, GET <base>api/me,
  POST <base>api/auth/signout         sign in with Last.fm (AOTY-47; see "sign-in" below)
  <base>api/groups..., GET <base>api/me/groups
                                      owned groups (AOTY-48; see "groups" below)
  POST <base>api/users/<name>/theme   the signed-in owner's page theme (AOTY-65; see "page
                                      themes" below): 200 {theme} | 400 unknown_theme |
                                      401 | 403 not_owner | 404 no_chart | 415 | 503
  POST <base>api/users/<name>/background  the owner's page background (AOTY-96), the same way:
                                      200 {background} | 400 unknown_background | ...

POST sync, in order:
  1. A user with no row (or an expired not_found one) is new. Unless new users are paused, the
     name counts against the caller's IP (new_users_per_ip_hour distinct names, 429 over it),
     then is checked with user.getInfo (3 s, one attempt). Not found: a not_found row with a
     one-day TTL (expires_at), then 404.
  2. api_core.decide_sync: a running sync or the per-user cooldown (sync_cooldown_seconds) answers
     200 without queueing.
  3. A new user is refused (503 busy) while the sync queue is over max_queue_for_new: random
     real names cost ~50 Last.fm calls each and would starve users already here.
  4. A conditional UpdateItem marks the row queued and stamps sync_requested_at. Losing the
     condition means another request just queued it: 200 in_progress.
  5. SendMessage to the year's sync FIFO (group = username): past years go to the history queue
     (common/syncq, AOTY-164), which hands out no queue ticket and whose own depth decides a past
     year's busy check and queued stage. If it fails, step 4 is undone and the
     answer is 503, so the cooldown never starts for a sync that wasn't sent. A crash between 4
     and 5 leaves the row queued until api_core.STUCK_AFTER, then a POST queues again.
The update comes before the send because the sync worker may start before a late update would
land; its "syncing" would then fail the condition and the cooldown would never be recorded.

The execute-api URL bypasses CloudFront. kamp.fm's CloudFront adds x-kamp-origin with a secret
that kamp-site keeps in SSM (origin_secret, plus origin_secret_previous during a rotation). With
ENFORCE_ORIGIN=true (Terraform, per env), user routes without it are 403; health stays open.
Only a request with the secret has its X-Forwarded-For / CloudFront-Viewer-Address believed.

POST requires content-type application/json (415 otherwise) and no CORS headers are sent, so a
plain cross-site form can't trigger syncs. Logs name users by a hash, never by username.

The cooldown, the new-user queue limit and the other knobs are runtime settings in SSM
(common/guardrails.py, AOTY-26), so they change without a deploy. The kill switch:
  pause_new_users  a user with no finished sync gets 503 paused, before any Last.fm call
  pause_syncs      nothing is queued: existing users get 200 paused (their chart still serves),
                   new users 503 paused. Messages already queued still drain; the hard stop is
                   disabling the sync event source mapping (infra/README.md).
  pause_history    (AOTY-163) a request naming any listening year but the default and current ones
                   is refused whole: 503 history_paused (a group visit: 200 reason history_paused,
                   nothing queued, no window created). A container that never read SSM counts as
                   paused. This year's chart carries on.

History limits (AOTY-163), checked before anything is queued:
  - per IP: a new name asking for a past year counts against new_history_per_ip_hour (guard item
    iphist#<hash>#<hour>, 429 too_many_new), before the usual new_users_per_ip_hour.
  - per user: the history years a request would spend (api_core.history_cost: not settled, not
    running, not before registration) join the hour's set (guard item hist#<name tag>#<hour>, at most
    max_history_years_per_hour). Years already in the set are free. A request that doesn't fit is
    refused whole: 429 {error: history_limit, retry_after: seconds to the next hour}.
"""

import base64
import hashlib
import json
import logging
import os
import random
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import api_core as core
import groups_store

from common import backgrounds, chartq, dynamo, emf, guardrails, lastfm, session, syncq, themes
from common import groups as grp
from common import yearfields as yf
from common.config import current_year, default_year

log = logging.getLogger()
log.setLevel(logging.INFO)

ORIGIN_HEADER = "x-kamp-origin"  # added by kamp.fm's CloudFront on the api origins (kamp-site)
NOT_FOUND_TTL_S = 86400
# One attempt, inside API Gateway's 30 s. Last.fm's user.getInfo took a steady 3.1-3.4 s on
# 2026-11-25, so 3 s refused every new user (AOTY-81).
LASTFM_TIMEOUT_S = 10
# SecureStrings set by hand (infra/README.md, "Sign-in"); readable by the api alone.
AUTH_SECRETS = (*session.KEY_NAMES, "lastfm_api_secret")
AUTH_ACTIONS = frozenset({"auth_start", "auth_callback", "me", "auth_signout"})


def _build_sha(path):
  """The commit scripts/package_lambdas.py stamped into the zip's build.json (AOTY-35).

  "unknown" when there's no readable stamp: run from a checkout, or a zip built without one.
  """
  try:
    sha = json.loads(Path(path).read_text())["sha"]
  except (OSError, ValueError, KeyError, TypeError):
    return "unknown"
  return sha if isinstance(sha, str) and sha else "unknown"


BUILD_SHA = _build_sha(Path(__file__).with_name("build.json"))


class Deps:
  """What the user routes touch, so tests can pass fakes. The Last.fm client is made on first
  use (it reads the key from SSM), so health checks never wait for SSM. settings() returns the
  current guardrails.Settings (cached by guardrails.Reader in the real thing)."""

  def __init__(self, *, ddb, sqs, env, lastfm_client=None, lastfm_factory=None, clock=time.time,
               settings=None, origin_secrets=None, auth_secrets=None,
               sleep=time.sleep, rng=None):  # fmt: skip
    self.ddb, self.sqs, self.env, self.clock, self.sleep = ddb, sqs, env, clock, sleep
    self.rng = rng or random  # a new page's starting background (AOTY-96)
    self._lastfm, self._lastfm_factory = lastfm_client, lastfm_factory
    self.settings = settings or (lambda: guardrails.DEFAULTS)
    self.origin_secrets = origin_secrets or (lambda: ())
    # {name: value} of AUTH_SECRETS that exist (sign-in, AOTY-47); none means sign-in is down (503).
    self.auth_secrets = auth_secrets or (lambda: {})
    self.depth_cache = {}  # queue URL -> (expires, depth): _queue_depth
    self.counters_cache = None  # (expires, value): _queue_counters

  @property
  def lastfm(self):
    if self._lastfm is None:
      self._lastfm = self._lastfm_factory()
    return self._lastfm

  def lastfm_calls(self):
    """The client's running count of HTTP attempts, without creating it (that reads SSM)."""
    return getattr(self._lastfm, "calls", 0) if self._lastfm is not None else 0

  @classmethod
  def from_env(cls):
    import boto3  # in the Lambda runtime; not needed by tests

    env = os.environ

    def make_lastfm():
      key = lastfm.api_key_from_ssm(boto3.client("ssm"), f"{env['SSM_PREFIX']}lastfm_api_key")
      return lastfm.Client(key, max_attempts=1, timeout=LASTFM_TIMEOUT_S)

    ssm = boto3.client("ssm")
    reader = guardrails.Reader(ssm, env["SSM_PREFIX"], env_name=env.get("AOTY_ENV", ""))
    secrets = guardrails.OriginSecrets(ssm, env["SSM_PREFIX"])
    auth = guardrails.Secrets(ssm, env["SSM_PREFIX"], AUTH_SECRETS)
    return cls(ddb=boto3.client("dynamodb"), sqs=boto3.client("sqs"), env=env, lastfm_factory=make_lastfm,
               settings=reader.get, origin_secrets=secrets.get, auth_secrets=auth.get)  # fmt: skip


_deps = None


def _response(status, body, cookies=None):
  """body None: an empty body (204)."""
  out = {
    "statusCode": status,
    # no-store: no cache between here and the browser may keep an API answer, errors included.
    "headers": {"content-type": "application/json", "cache-control": "no-store"},
    "body": "" if body is None else json.dumps(body),
  }
  if cookies:
    out["cookies"] = list(cookies)  # payload v2: Set-Cookie goes here, not in headers
  return out


def _redirect(location, cookies=()):
  """A 302 to Last.fm's auth page or to a path on this site (relative, from core.safe_next), with
  no Referer to carry the callback's token onward."""
  out = {
    "statusCode": 302,
    "headers": {"location": location, "cache-control": "no-store", "referrer-policy": "no-referrer"},
    "body": "",
  }
  if cookies:
    out["cookies"] = list(cookies)
  return out


def handler(event, context, deps=None):
  """Dispatch; a POST sync's outcome is counted once here, whichever return it took (AOTY-41).
  Sign-in requests get one line too, with the outcome as a plain field (no new metric names)."""
  info = {}
  started, cpu_started = time.time(), time.process_time()
  out = _dispatch(event or {}, context, deps, info)
  if info.get("action") == "sync":
    _emit(info, out, time.time() - started)
  elif info.get("action") in core.GROUP_WRITES or info.get("action") == "group_sync":
    # One line per group write (AOTY-48) or visit sync (AOTY-55): outcome as a plain field, no new
    # metric names (AOTY-53). A visit sync's member count queued is a plain field too. AOTY-174: so are
    # the members deferred, the CPU seconds the request used (every thread) and the memory it had: with
    # Lambda's CPU in proportion to memory (1769 MB = 1 vCPU), cpu_s / seconds >= 0.8 x memory_mb / 1769
    # means the visit was short of CPU, not waiting on DynamoDB and SQS.
    extra = {}
    if info["action"] == "group_sync":
      extra = {"queued": info.get("queued", 0), "deferred": info.get("deferred", 0),
               "cpu_s": round(time.process_time() - cpu_started, 3), "memory_mb": _memory_mb(context)}  # fmt: skip
    emf.emit(
      os.environ.get("AOTY_ENV", ""),
      {},  # no alarm reads these lines: plain fields only (AOTY-170)
      LastfmCalls=info.get("lastfm_calls", 0),
      source="api",
      outcome=info.get("group") or str(out.get("statusCode")),
      action=info["action"],
      status=out.get("statusCode"),
      seconds=round(time.time() - started, 3),
      **extra,
    )
  elif info.get("action") in AUTH_ACTIONS:
    # AuthFailures (AOTY-53) counts only failures of ours (core.auth_failure); sign-ins and the
    # visitor-made failures stay in the auth field. A plain field since AOTY-171 (auth-failures went).
    failed = core.auth_failure(info.get("auth"), info.get("auth_code"))
    emf.emit(
      os.environ.get("AOTY_ENV", ""),
      {},
      AuthFailures=int(failed),
      LastfmCalls=info.get("lastfm_calls", 0),
      source="api",
      auth=info.get("auth") or str(out.get("statusCode")),
      action=info["action"],
      status=out.get("statusCode"),
      seconds=round(time.time() - started, 3),
    )
  return out


def _memory_mb(context):
  """The function's memory in MB (AOTY-174): the context's (a string in the Python runtime), else the
  runtime's environment variable; None outside Lambda."""
  for value in (
    getattr(context, "memory_limit_in_mb", None),
    os.environ.get("AWS_LAMBDA_FUNCTION_MEMORY_SIZE"),
  ):
    try:
      return int(value)
    except (TypeError, ValueError):
      continue
  return None


def _emit(info, out, seconds):
  """One EMF line per POST sync: SyncRequests and LastfmCalls (this request's user.getInfo, if
  any) and the outcome, all plain fields for the dashboard's Logs Insights widgets (no alarm reads
  them, so no metric: AOTY-170). Status polls aren't counted: a queued crowd's polling would drown
  everything else. No username."""
  try:
    body = json.loads(out.get("body") or "{}")
  except ValueError:
    body = {}
  emf.emit(
    os.environ.get("AOTY_ENV", ""),
    {},
    SyncRequests=1,
    LastfmCalls=info.get("lastfm_calls", 0),
    source="api",
    outcome=core.sync_outcome(out.get("statusCode"), body, info.get("new", False)),
    status=out.get("statusCode"),
    seconds=round(seconds, 3),
    history=info.get("history", 0),  # AOTY-163: the request named a history year
    **({"wait_s": info["wait_s"]} if "wait_s" in info else {}),  # a history_limit's retry_after
  )


def _dispatch(event, context, deps, info):
  global _deps
  base = os.environ.get("BASE_PATH", "/")
  method = ((event.get("requestContext") or {}).get("http") or {}).get("method", "GET").upper()
  action, arg = core.route(method, event.get("rawPath", ""), base)
  info["action"] = action
  if action == "health":
    # "source" tells CD's smoke test this is deployed code, not Terraform's placeholder, and
    # "sha" which commit: the smoke test fails unless it's the one just deployed.
    env = os.environ.get("AOTY_ENV", "")
    return _response(200, {"ok": True, "source": "lambdas/api", "env": env, "sha": BUILD_SHA})
  if action == "method":
    return _response(405, {"error": "method not allowed"})
  if action == "not_found":
    return _response(404, {"error": "not found"})
  user_route = action in core.USER_ACTIONS
  if user_route and not core.USERNAME_RE.match(arg):
    return _response(400, {"error": "invalid username"})
  if deps is None:
    _deps = _deps or Deps.from_env()
    deps = _deps
  headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
  calls_before = deps.lastfm_calls()  # the client outlives the request: count the difference
  try:
    # Through kamp.fm's CloudFront, the request carries the origin secret. Health above is exempt,
    # so a mis-set secret can't fail CD's smoke test. Sign-in routes are behind it like the rest.
    trusted = guardrails.origin_ok(headers.get(ORIGIN_HEADER), deps.origin_secrets())
    if not trusted and deps.env.get("ENFORCE_ORIGIN") == "true":
      info["auth"] = "origin_refused"
      return _response(403, {"error": "forbidden"})
    if action == "status":
      return get_status(deps, arg, event)
    if action in AUTH_ACTIONS:
      return _AUTH_HANDLERS[action](deps, event, headers, arg, base, info)
    source_ip = ((event.get("requestContext") or {}).get("http") or {}).get("sourceIp", "")
    ip = core.client_ip(headers, source_ip, trusted)
    if action in core.GROUP_ACTIONS:
      return _group_dispatch(deps, event, headers, action, arg, ip, trusted, info)
    if action == "theme":
      return post_theme(deps, event, headers, arg, info)
    if action == "background":
      return post_background(deps, event, headers, arg, info)
    return post_sync(deps, arg, headers, ip, trusted, info, event)
  except groups_store.Changed:
    info["group"] = "changed"
    return _response(409, {"error": "changed"})
  except Exception:
    # Never log a sign-in route's arg: it's the state nonce.
    log.exception("%s failed for %s", action, _tag(arg) if user_route else "-")
    info["auth"] = "error"
    return _response(503, {"error": "unavailable"})
  finally:
    info["lastfm_calls"] = deps.lastfm_calls() - calls_before


def _cooldown(deps):
  return deps.settings().sync_cooldown_seconds


def _status(deps, row, now, cooldown, year, charted=True):
  """core.status, with the year's queue's depth and counters read only for a queued row. row: one
  year's view (common/yearfields.view). A past year waits in the history queue (AOTY-164), which hands
  out no tickets: its row's queue_ticket is the main queue's, so it shows no place in line."""
  if row.get("state") != "queued":
    return core.status(row, now, cooldown, charted=charted)
  url = syncq.url_for(deps.env, year, now)
  ticketed = url == deps.env["SYNC_QUEUE_URL"] and row.get("queue_ticket") is not None
  counters = _queue_counters(deps) if ticketed else None
  concurrency = int(deps.env.get("SYNC_CONCURRENCY") or 2)
  return core.status(row, now, cooldown, _queue_depth(deps, url), counters, concurrency, charted=charted)


def get_status(deps, name, event=None):
  """GET status[?year=Y[&all=1]] (AOTY-117): that year's sync, or with all the slowest year of its
  since-release window plus years {done, total}. No year means the default year."""
  row = _get_user(deps, name)
  if not row or row.get("state") == "not_found":
    return _response(404, {"error": "unknown user"})
  now, cooldown = int(deps.clock()), _cooldown(deps)
  query = (event or {}).get("queryStringParameters") or {}
  try:
    year, all_ = core.parse_window(query.get("year"), query.get("all"), now)
  except core.BadYear:
    return _response(400, {"error": "bad year"})
  years = core.listening_years(year, all_, now, row.get("registered_year"))
  # The user's finished charts (AOTY-142), from the full row: a still-checking page offers one.
  complete = core.complete_windows(row)
  if len(years) == 1:
    return _response(200, {**_year_status(deps, row, years[0], now, cooldown), "complete": complete})
  return _response(200, {**_window_status(deps, row, years, year, now, cooldown), "complete": complete})


def _window_status(deps, row, years, year, now, cooldown):
  """A several-year window's status (AOTY-147), shared by GET status and POST sync so the two can't
  disagree on one row. year: the window's X (its chart's `all_built_at_<X>`), not clipped to
  registered_year as `years` is."""
  statuses = {y: _year_status(deps, row, y, now, cooldown, charted=False) for y in years}
  # The window chart's own album totals (AOTY-146), absent on rows built before it (null until rebuilt).
  totals = None
  if row.get(f"all_albums_{year}") is not None:
    totals = {k: row.get(f"all_{k}_{year}") for k in ("albums", "pending", "hits")}
  return core.window_status(statuses, row.get(f"all_built_at_{year}"), now, totals)


def _year_status(deps, row, year, now, cooldown, charted=True):
  """One year's status, from its own fields (common/yearfields). Its listened chart is built after
  its sync (AOTY-119); within a since-release window the chart is the window's, so charted=False
  and window_status decides "building"."""
  return _status(deps, yf.view(row, year), now, cooldown, year, charted=charted)


def post_sync(deps, name, headers, ip, trusted=False, info=None, event=None):
  """headers: lowercase names. ip: the viewer, for the per-IP limit on new names. trusted: the
  origin secret matched (logged with the header shape). info, if given, gets "new" (a user's
  first sync) for the metric line. The body may name {"year", "all"} (AOTY-117); none is the
  default year."""
  ctype = headers.get("content-type", "")
  if not ctype.lower().startswith("application/json"):
    return _response(415, {"error": "send content-type: application/json"})
  now, settings = int(deps.clock()), deps.settings()
  body = _json_body(event or {})
  if body is None:
    return _response(400, {"error": "bad body"})
  try:
    year, all_ = core.parse_window(body.get("year"), body.get("all"), now)
  except core.BadYear:
    return _response(400, {"error": "bad year"})
  row = _get_user(deps, name)
  registered = row.get("registered_year")
  history = bool(core.history_years(core.listening_years(year, all_, now, registered), now, registered))
  if info is not None:
    info["history"] = int(history)
  if history and settings.history_paused:  # AOTY-163: the whole request, before any Last.fm call
    return _response(503, {"error": "history_paused"})
  row, display, refused = check_new_user(deps, name, row, headers, ip, trusted, now, settings, history)
  if refused:
    return _response(*refused)
  years = core.listening_years(year, all_, now, row.get("registered_year"))
  chart = {"year": year, "all": all_}
  code, out = request_sync(deps, name, row, display, now, info, years=years, chart=chart)
  if code < 400 and not out.get("queued") and not yf.is_new(row):
    # Nothing queued (every year in cooldown or already syncing), so no sync will poke the chart
    # builder: ask it directly, and it makes the chart only if it doesn't exist yet (AOTY-119).
    _request_user_chart(deps, name, chart)
  return _response(code, out)


def _is_new_name(row, now):
  """No row, or an expired not_found one: the name hasn't been checked with Last.fm lately."""
  return not row or (row.get("state") == "not_found" and (row.get("expires_at") or 0) <= now)


def check_new_user(deps, name, row, headers, ip, trusted, now, settings, history=False):
  """Step 1 of POST sync, shared with a group's member add (AOTY-48): (row, display, None) for a
  name that may be synced, or (None, None, (status, body)) refusing it.

  row: the users row as read (maybe {}). A name new to the app is checked with user.getInfo,
  after the new-user pause and the per-IP limit; one Last.fm doesn't know gets a not_found row.
  display is Last.fm's casing for a new name, else None. history (AOTY-163): the request names a
  past year, so a new name also counts against the IP's new_history_per_ip_hour, first.
  """
  if not _is_new_name(row, now):
    if row.get("state") == "not_found":
      return None, None, (404, {"error": "unknown user"})
    return row, None, None
  if settings.new_users_paused:  # before user.getInfo: a pause spends nothing on Last.fm
    return None, None, (503, {"error": "paused"})
  _log_header_shape(headers, trusted)
  hour = now // IP_WINDOW_S
  if history and not _allow_in_window(
    deps, core.ip_history_key(ip, hour), name, hour, settings.new_history_per_ip_hour
  ):
    log.info("new-name history limit reached for %s", _tag(name))
    return None, None, (429, {"error": "too_many_new"})
  if not _allow_new_name(deps, name, ip, now, settings.new_users_per_ip_hour):
    log.info("new-name limit reached for %s", _tag(name))
    return None, None, (429, {"error": "too_many_new"})
  try:
    profile = deps.lastfm.user_profile(name)
  except Exception as e:  # LastfmError, a timeout, SSM: say "try later", never "no such user"
    log.warning("user.getInfo failed for %s: %s", _tag(name), getattr(e, "code", type(e).__name__))
    return None, None, (503, {"error": "lastfm_unavailable"})
  if profile is None:
    _update(deps, name, {"state": "not_found", "expires_at": now + NOT_FOUND_TTL_S, "not_found_at": now})
    return None, None, (404, {"error": "unknown user"})
  canonical = profile.get("name") or name
  display = canonical if canonical.lower() == name else None
  row = {"username": name}  # a new user (or one Last.fm knows again)
  if profile.get("registered"):
    # The first year sync may fetch (AOTY-117), from the same call; _mark_queued stores it.
    row["registered_year"] = time.gmtime(profile["registered"]).tm_year
  return row, display, None


def request_sync(deps, name, row, display, now, info=None, lean=False, years=None, chart=None):
  """Steps 2-5 of POST sync (the module docstring), for a name check_new_user accepted, shared
  with a group's member add (AOTY-48) and a group visit (AOTY-55). (status, body). info gets
  "new" (a first sync). lean: no "status" in the body (it costs a re-read and the queue's
  counters), for a group visit that asks for up to MAX_MEMBERS (50) in one request.

  years (AOTY-117): the listening years to sync, in queue order (api_core.listening_years); the
  default year when None. One year answers as it always has. Several queue one message each, in
  the user's FIFO group, each with its own cooldown, and answer {"queued": any, "years": {year:
  "queued" | the reason it wasn't}, "status": the window's (`_window_status`, as GET status's)}. A
  request has one queue ticket, taken by its first year that queues. Several years need chart: its
  "year" is the window's X.

  A group visit calls it from GROUP_VISIT_WORKERS threads at once (AOTY-174), one member each, so it
  touches no shared mutable state except the deps caches and the guard table's atomic counters.
  """
  info = {} if info is None else info
  years = years or [default_year(now)]
  refused = _spend_history(deps, name, row, years, now)
  if refused:
    info["wait_s"] = refused[1]["retry_after"]
    return refused
  if len(years) == 1:
    return _request_year(deps, name, row, display, now, info, lean, years[0], ticketed=True, chart=chart)
  words, ticketed = {}, True
  for year in years:
    code, body = _request_year(deps, name, row, display, now, info, True, year, ticketed, chart)
    if code >= 400:
      if not any(w == "queued" for w in words.values()):
        return code, body  # nothing queued yet: answer as a single year would
      words[year] = body.get("error", "error")
      break  # the queue or a guard said no: the rest wouldn't fare better
    queued = bool(body.get("queued"))
    words[year] = "queued" if queued else body.get("reason", "in_progress")
    # The ticket is the main queue's: a past year queued on the history queue doesn't use it (AOTY-164).
    ticketed = ticketed and not (queued and not syncq.is_history(year, now))
    display = None  # stored with the first mark
  out = {"queued": any(w == "queued" for w in words.values()), "years": words}
  if lean:
    return (202 if out["queued"] else 200), {**out, "status": None}
  fresh, cooldown = _get_user(deps, name), _cooldown(deps)
  out["status"] = _window_status(deps, fresh, years, chart["year"], now, cooldown)
  return (202 if out["queued"] else 200), out


HISTORY_WRITE_TRIES = 3  # a racing request for the same user changed the set: read it again


def _spend_history(deps, name, row, years, now):
  """The per-user history limit (AOTY-163): None when the request may go ahead, else (429, body).

  The years it would spend (core.history_cost) join this hour's set in the guard table (hist#<name
  tag>#<hour>). Nothing new is free: a retry of the same years, or a window whose history is settled.
  A request whose new years don't all fit is refused whole, so a since-release window is never half
  queued. The set only grows by a write conditioned on the size just read, retried on a race."""
  wanted = core.history_cost(row, years, now)
  if not wanted:
    return None
  hour = now // IP_WINDOW_S
  limit = deps.settings().max_history_years_per_hour
  key, table = core.history_key(name, hour), deps.env["GUARD_TABLE"]
  refusal = (429, {"error": "history_limit", "retry_after": (hour + 1) * IP_WINDOW_S - now})
  for _ in range(HISTORY_WRITE_TRIES):
    out = deps.ddb.get_item(TableName=table, Key={"id": {"S": key}}, ConsistentRead=True)
    seen = set((out.get("Item") or {}).get("years", {}).get("SS", []))
    new = sorted({str(y) for y in wanted} - seen)
    if not new:
      return None
    if len(seen) + len(new) > limit:
      log.info("history limit reached for %s", _tag(name))
      return refusal
    try:
      deps.ddb.update_item(
        TableName=table,
        Key={"id": {"S": key}},
        UpdateExpression="ADD #n :y SET #e = if_not_exists(#e, :exp)",
        ConditionExpression="size(#n) = :seen" if seen else "attribute_not_exists(#n)",
        ExpressionAttributeNames={"#n": "years", "#e": "expires_at"},
        ExpressionAttributeValues={
          ":y": {"SS": new}, ":exp": {"N": str((hour + 2) * IP_WINDOW_S)},
          **({":seen": {"N": str(len(seen))}} if seen else {}),
        },
      )  # fmt: skip
      return None
    except Exception as e:
      if _error_code(e) != "ConditionalCheckFailedException":
        raise
  log.info("history set for %s kept changing; refused", _tag(name))
  return refusal


def _request_year(deps, name, row, display, now, info, lean, year, ticketed, chart=None):
  """One listening year's sync request: (status, body), as request_sync always answered. chart: the
  chart the request is for ({"year", "all"}), carried to sync and on to the chart builder (AOTY-119)."""
  cooldown, settings = _cooldown(deps), deps.settings()
  mine = yf.view(row, year)  # this year's fields (common/yearfields)
  # The year's own queue (AOTY-164): past years wait in the history queue, which hands out no tickets.
  url = syncq.url_for(deps.env, year, now)
  ticketed = ticketed and url == deps.env["SYNC_QUEUE_URL"]

  def status_of(r):
    return None if lean else _year_status(deps, r, year, now, cooldown)

  # A queued row needs its queue's depth to tell a long wait from a dead mark (api_core._running).
  depth = _queue_depth(deps, url) if mine.get("state") == "queued" else None
  decision = core.decide_sync(mine, now, cooldown, depth)
  if decision != "queue":
    return 200, {"queued": False, "reason": decision, "status": status_of(row)}
  # A first sync of any year by a user who has never synced at all gets the new-user guards, a
  # ticket and a random background, whatever year it asks for (AOTY-117).
  new = yf.is_new(row)
  info["new"] = info.get("new") or new
  if new and settings.new_users_paused:
    return 503, {"error": "paused"}
  if settings.pause_syncs:  # an existing user: their chart still serves; the banner stays quiet
    return 200, {"queued": False, "reason": "paused", "status": status_of(row)}
  if new and _queue_depth(deps, url) > settings.max_queue_for_new:
    return 503, {"error": "busy"}

  previous = {"state": mine.get("state"), "sync_requested_at": mine.get("sync_requested_at"),
              "queue_ticket": row.get("queue_ticket") if ticketed else None}  # fmt: skip
  ticket = _take_ticket(deps) if ticketed else None
  # A new page starts with a random background (AOTY-96), stored once so every visitor sees the
  # same; one with any already (an owner's pick, an earlier try) keeps it.
  background = backgrounds.random_engine(deps.rng) if new else None
  extra = {"registered_year": row["registered_year"]} if new and row.get("registered_year") else {}
  if not _mark_queued(deps, name, now, cooldown, display, ticket, background, year, extra):
    _burn_tickets(deps, ticket)
    if lean:
      return 200, {"queued": False, "reason": "in_progress", "status": None}
    return 200, {"queued": False, "reason": "in_progress", "status": status_of(_get_user(deps, name))}
  try:
    deps.sqs.send_message(
      QueueUrl=url,
      # The year always rides along: a message queued on Jan 31 and run on Feb 1 still syncs the
      # year it was asked for (AOTY-116's turnover).
      MessageBody=json.dumps({"username": name, "year": year, **({"chart": chart} if chart else {})}),
      MessageGroupId=name,
      # The chart too: a second window's request in the same second mustn't be dropped as a duplicate.
      MessageDeduplicationId=f"{name}-{year}-{_chart_tag(chart)}-{now}",
    )
  except Exception:
    log.exception("could not queue a sync for %s", _tag(name))
    _restore(deps, name, yf.fields({k: v for k, v in previous.items() if k != "queue_ticket"}, year)
             | ({"queue_ticket": previous["queue_ticket"]} if ticketed else {}))  # fmt: skip
    _burn_tickets(deps, ticket)
    return 503, {"error": "queue_unavailable"}
  log.info("sync queued for %s, year %s (%s)", _tag(name), year, syncq.name_of(deps.env, url))
  # A stale mark being replaced held a ticket no sync will use up: burn it, or everyone behind
  # it would read one place further back for good.
  if ticketed:
    _burn_tickets(deps, previous["queue_ticket"])
  if lean:
    return 202, {"queued": True, "status": None}
  return 202, {"queued": True, "status": status_of(_get_user(deps, name))}


# ---- sign-in (AOTY-47) --------------------------------------------------------------------
#
# GET  auth/start?next=<path>   302 to Last.fm, with a signed state cookie (10 min) holding a nonce
#                               and the landing path; 503 when the keys or secret can't be read
# GET  auth/callback/<nonce>    Last.fm sends the visitor back here with ?token=. The nonce must
#                               match the state cookie's (else no Last.fm call at all), then
#                               auth.getSession names the user: session cookie set, 302 to next.
#                               Every failure is a 302 to the landing path with ?signin=failed.
# GET  me                       200 {username} | 401 signed out or revoked | 503 keys or the
#                               revocation cutoff unreadable
# POST auth/signout             JSON only (415 otherwise): clears the session cookie
# POST auth/signout?everywhere=1  also revokes every session of the signed-in user (AOTY-57):
#                               401 without a valid, unrevoked session (so a revoked copy can't keep
#                               pushing the cutoff), 503 keeping the cookie when it can't be stored
#
# The session cookie is scoped to <base> and is sent with every request to it, from any kamp.fm
# page: the whole kamp.fm origin is the trust boundary. A plain sign-out clears this browser's
# cookie only; "everywhere" stores a cutoff (groups table, session#<name>) that session_user checks
# on every use, so copied cookies stop working too.


def _state_path(base):
  return f"{base}api/auth/"


def _auth_keys(deps):
  return session.usable_keys(deps.auth_secrets())


class SessionUnavailable(Exception):
  """The revocation cutoff couldn't be read: answer 503, never 401 (a DynamoDB blip mustn't sign
  anyone out)."""


def session_user(deps, event, keys, consistent=True):
  """(username, "ok"), or (None, "signed_out" | "revoked"). keys: _auth_keys(deps), non-empty (the
  caller has already answered 503 when it's empty).

  Every caller gets the revocation check (AOTY-57), so a new route can't forget it. consistent=False
  is for api/me alone, which only decides what the page offers; writes read the cutoff strongly.
  Raises SessionUnavailable when the cutoff can't be read.
  """
  token = session.parse_cookies(event.get("cookies")).get(session.SESSION_COOKIE)
  claims = session.verify(session.SESSION, token, keys, int(deps.clock()))
  user = core.session_username(claims)
  if not user:
    return None, "signed_out"
  try:
    cutoff = groups_store.revoked_at(deps, user, consistent)
  except Exception as e:
    log.warning("revocation cutoff unreadable: %s", _error_code(e) or type(e).__name__)
    raise SessionUnavailable() from e
  if session.is_revoked(claims, cutoff):
    log.info("revoked session for %s", _tag(user))
    return None, "revoked"
  return user, "ok"


def auth_start(deps, event, headers, _arg, base, info):
  keys, secrets = _auth_keys(deps), deps.auth_secrets()
  origin = deps.env.get("PUBLIC_ORIGIN")
  if not keys or not secrets.get("lastfm_api_secret") or not origin:
    info["auth"] = "unavailable"
    return _response(503, {"error": "signin_unavailable"})
  landing = core.safe_next((event.get("queryStringParameters") or {}).get("next"), base)
  nonce = session.new_nonce()
  state = session.new_state(nonce, landing, keys[0], int(deps.clock()))
  info["auth"] = "started"
  return _redirect(
    core.lastfm_auth_url(deps.lastfm.api_key, origin, base, nonce),
    [session.set_cookie(session.STATE_COOKIE, state, _state_path(base), session.STATE_TTL_S)],
  )


def auth_callback(deps, event, headers, nonce, base, info):
  clear_state = session.clear_cookie(session.STATE_COOKIE, _state_path(base))
  keys, secret = _auth_keys(deps), deps.auth_secrets().get("lastfm_api_secret")
  if not keys or not secret:
    info["auth"] = "unavailable"
    return _redirect(core.with_query(base, signin="failed"), [clear_state])
  cookie = session.parse_cookies(event.get("cookies")).get(session.STATE_COOKIE)
  claims = session.verify(session.STATE, cookie, keys, int(deps.clock()))
  if not session.nonce_matches(claims, nonce):
    # A forged or replayed callback, an expired sign-in, or a second tab's newer state cookie.
    info["auth"] = "bad_state" if cookie else "no_state"
    return _redirect(core.with_query(base, signin="failed"), [clear_state])
  landing = core.safe_next(claims.get("next"), base)  # checked at start too; signed, but cheap
  failed = core.with_query(landing, signin="failed")
  token = (event.get("queryStringParameters") or {}).get("token") or ""
  if not token or len(token) > 128:
    info["auth"] = "no_token"
    return _redirect(failed, [clear_state])
  try:
    name = deps.lastfm.auth_get_session(token, secret)
  except Exception as e:  # LastfmError (a used or expired token), a timeout, SSM for the API key
    log.warning("auth.getSession failed: %s", getattr(e, "code", type(e).__name__))
    info["auth"] = "lastfm_failed"
    info["auth_code"] = getattr(e, "code", None)  # a token code is the visitor's, not ours (AOTY-53)
    return _redirect(failed, [clear_state])
  if not name or not core.USERNAME_RE.match(name):
    info["auth"] = "bad_name"
    return _redirect(failed, [clear_state])
  log.info("signed in %s", _tag(name))
  info["auth"] = "signed_in"
  signed = session.new_session(name, keys[0], int(deps.clock()))
  return _redirect(landing, [clear_state, session.set_cookie(session.SESSION_COOKIE, signed, base,
                                                             session.SESSION_TTL_S)])  # fmt: skip


def get_me(deps, event, headers, _arg, base, info):
  keys = _auth_keys(deps)
  if not keys:  # not 401: an SSM outage mustn't tell the page the visitor signed out
    info["auth"] = "unavailable"
    return _response(503, {"error": "signin_unavailable"})
  # group_writes tells the page whether to offer sign-in, create and edit at all, so where it's off
  # the page hides them rather than showing controls that answer 503.
  writes = deps.env.get("GROUP_WRITES") == "true"
  try:
    user, word = session_user(deps, event, keys, consistent=False)
  except SessionUnavailable:
    info["auth"] = "unavailable"
    return _response(503, {"error": "signin_unavailable"})
  if not user:
    had_cookie = session.SESSION_COOKIE in session.parse_cookies(event.get("cookies"))
    info["auth"] = "revoked" if word == "revoked" else "bad_session" if had_cookie else "anonymous"
    clear = [session.clear_cookie(session.SESSION_COOKIE, base)] if had_cookie else None
    return _response(401, {"error": "signed_out", "group_writes": writes}, clear)
  info["auth"] = "me"
  return _response(200, {"username": user, "group_writes": writes})


def post_signout(deps, event, headers, _arg, base, info):
  if not headers.get("content-type", "").lower().startswith("application/json"):
    info["auth"] = "not_json"
    return _response(415, {"error": "send content-type: application/json"})
  clear = [session.clear_cookie(session.SESSION_COOKIE, base)]
  if (event.get("queryStringParameters") or {}).get("everywhere") != "1":
    info["auth"] = "signed_out"
    return _response(200, {"signed_out": True}, clear)
  # Everywhere: the cookie stays when this fails, so the visitor can try again.
  keys = _auth_keys(deps)
  if not keys:
    info["auth"] = "unavailable"
    return _response(503, {"error": "signin_unavailable"})
  try:
    user, word = session_user(deps, event, keys)
  except SessionUnavailable:
    info["auth"] = "unavailable"
    return _response(503, {"error": "signin_unavailable"})
  if not user:
    info["auth"] = word
    return _response(401, {"error": "signed_out"}, clear)
  try:
    groups_store.revoke(deps, user, int(deps.clock()))
  except Exception as e:
    log.warning("could not revoke sessions: %s", _error_code(e) or type(e).__name__)
    info["auth"] = "unavailable"
    return _response(503, {"error": "signin_unavailable"})
  log.info("revoked every session of %s", _tag(user))
  info["auth"] = "signed_out_everywhere"
  return _response(200, {"signed_out": True, "everywhere": True}, clear)


_AUTH_HANDLERS = {"auth_start": auth_start, "auth_callback": auth_callback, "me": get_me,
                  "auth_signout": post_signout}  # fmt: skip


# ---- groups (AOTY-48) -----------------------------------------------------------------------
#
# GET    groups/<id>                    public {id, name, owner, members, ready, total} | 404
# GET    me/groups                      the caller's own groups {groups: [{id, name, member_count,
#                                       updated_at}]} | 401
# POST   groups {name, slug?}           201 {id, sync} | 400 bad_name, needs_slug | 409 taken
# PATCH  groups/<id> {name, slug?}      200 {id}: the slug follows the name (the group moves) | 409 taken
# DELETE groups/<id>                    204
# POST   groups/<id>/members {username} 201 {member, added: true, sync, status} | 200 {added: false}
#                                       | 404 unknown user | 409 full, cannot_add | 429 | 503
# DELETE groups/<id>/members/<name>     204, also when they weren't a member. The owner removes anyone;
#                                       anyone may remove themselves (leaving, AOTY-49). Not members/me:
#                                       "me" is a real Last.fm name
# POST   groups/<id>/sync               200 {queued: n, members: {word: count}} | 200 {queued: 0,
#                                       reason: cooldown | paused} | 404 | 415. Public, on even where
#                                       writes are off: a visit to the group page (AOTY-55, group_sync)
#
# GET groups/<id> also counts members syncing now (queued or running, not stuck), for the page.
#
# Writes: 503 groups_unavailable unless GROUP_WRITES=true (Terraform, the kill switch),
# 415 unless JSON, 503 signin_unavailable when the session keys can't be read, 401 without a
# session, 404 for no such group, 403 for someone else's. A changed membership stamps the meta's
# chart_requested_at and pokes the chart builder; a delete or a move asks it to delete the old
# chart, so its single concurrency orders that after any build in flight.
#
# Adding a member new to the app goes through POST sync's checks (check_new_user: the new-user
# pause, the per-IP limit, user.getInfo), and is refused while the queue is too busy for new
# users, before anything is written. Then their sync is requested as POST sync does; its outcome
# (queued, cooldown, in_progress, paused, not_queued) is in the answer, and the member stays
# either way: their next visit or sync picks it up. An IP slot spent on an add that then loses a
# race (full, or a duplicate) isn't given back.
#
# Group guardrails (AOTY-53, SSM): pause_groups answers creates and adds 503 groups_paused (renames,
# deletes, removals, themes and visit syncs carry on); a create is 409 too_many_groups {max} once the
# owner has max_groups_per_owner; an add is 429 too_many_adds {max} past
# max_group_member_adds_per_hour distinct names per owner, counted before any Last.fm call.


def _json_body(event):
  """The request's JSON object, {} for none, or None if it isn't a JSON object."""
  raw = event.get("body") or ""
  if event.get("isBase64Encoded"):
    try:
      raw = base64.b64decode(raw).decode()
    except ValueError:
      return None
  if not raw.strip():
    return {}
  try:
    body = json.loads(raw)
  except ValueError:
    return None
  return body if isinstance(body, dict) else None


def _group_dispatch(deps, event, headers, action, arg, ip, trusted, info):
  if action == "group_get":
    if not grp.SLUG_RE.match(arg):
      return _response(404, {"error": "no such group"})
    query = event.get("queryStringParameters") or {}
    try:  # ?year=&all= (AOTY-122): the members' states for that window
      window = core.parse_window(query.get("year"), query.get("all"), int(deps.clock()))
    except core.BadYear:
      return _response(400, {"error": "bad year"})
    return group_get(deps, arg, *window)
  if action == "group_sync":  # public, and on where group writes are off: it's syncs, not edits
    if not headers.get("content-type", "").lower().startswith("application/json"):
      info["group"] = "not_json"
      return _response(415, {"error": "send content-type: application/json"})
    if not grp.SLUG_RE.match(arg):
      info["group"] = "missing"
      return _response(404, {"error": "no such group"})
    body = _json_body(event)
    if body is None:
      info["group"] = "bad_json"
      return _response(400, {"error": "bad body"})
    try:  # {"year", "all"} (AOTY-122); none is the default year
      window = core.parse_window(body.get("year"), body.get("all"), int(deps.clock()))
    except core.BadYear:
      info["group"] = "bad_year"
      return _response(400, {"error": "bad year"})
    return group_sync(deps, arg, info, *window)
  if action in core.GROUP_WRITES:
    if deps.env.get("GROUP_WRITES") != "true":
      info["group"] = "disabled"
      return _response(503, {"error": "groups_unavailable"})
    if not headers.get("content-type", "").lower().startswith("application/json"):
      info["group"] = "not_json"
      return _response(415, {"error": "send content-type: application/json"})
  keys = _auth_keys(deps)
  if not keys:  # not 401: an SSM outage mustn't read as signed out
    info["group"] = "signin_unavailable"
    return _response(503, {"error": "signin_unavailable"})
  try:
    user, word = session_user(deps, event, keys)
  except SessionUnavailable:
    info["group"] = "signin_unavailable"
    return _response(503, {"error": "signin_unavailable"})
  if not user:
    info["group"] = word
    return _response(401, {"error": "signed_out"})
  if action == "my_groups":
    return _response(200, {"groups": groups_store.owned_by(deps, user)})
  if action == "my_memberships":
    return my_memberships(deps, user, info)
  if action == "my_settings":
    body = _json_body(event)
    if body is None:
      info["group"] = "bad_json"
      return _response(400, {"error": "send a JSON object"})
    return put_settings(deps, user, body, info)
  slug = arg[0] if action == "member_remove" else arg
  if action != "group_create" and not grp.SLUG_RE.match(slug or ""):
    info["group"] = "missing"
    return _response(404, {"error": "no such group"})
  with_body = ("group_create", "group_rename", "member_add", "group_theme", "group_background")
  body = _json_body(event) if action in with_body else {}
  if body is None:
    info["group"] = "bad_json"
    return _response(400, {"error": "send a JSON object"})
  if action == "group_create":
    return group_create(deps, user, body, info)
  if action == "group_rename":
    return group_rename(deps, user, slug, body, info)
  if action == "group_delete":
    return group_delete(deps, user, slug, info)
  if action == "member_add":
    return member_add(deps, user, slug, body, headers, ip, trusted, info)
  if action == "group_theme":
    return group_style(deps, user, slug, body, info, "theme", themes.valid, themes.IDS)
  if action == "group_background":
    return group_style(deps, user, slug, body, info, "background", backgrounds.valid, backgrounds.IDS)
  return member_remove(deps, user, slug, arg[1], info)


def group_style(deps, user, slug, body, info, field, valid, ids):
  """POST groups/<id>/theme {theme} (AOTY-76) or groups/<id>/background {background} (AOTY-96): the
  group owner's page style, then a restyle of the published chart. Owner means group.owner, not
  membership (AOTY-52)."""
  value = body.get(field)
  if not valid(value):
    info["group"] = f"unknown_{field}"
    return _response(400, {"error": f"unknown_{field}", f"{field}s": sorted(ids)})
  word = groups_store.set_style(deps, slug, user, field, value, int(deps.clock()))
  if word != "set":
    return _refused(word, info)
  info["group"] = field
  _request_group_restyle(deps, slug)
  return _response(200, {field: value})


def _request_group_restyle(deps, slug):
  """Ask the chart builder to copy the meta's theme into the group's published chart. Async; a
  failure is logged and the next build carries the theme."""
  chartq.send_chart(deps.sqs, deps.env.get("CHART_QUEUE_URL"), {"group": slug, "restyle": True})


# Store words -> answers, for the ones every write shares.
_REFUSALS = {
  "missing": (404, {"error": "no such group"}),
  "forbidden": (403, {"error": "not your group"}),
  "taken": (409, {"error": "taken"}),
  "full": (409, {"error": "full", "max": grp.MAX_MEMBERS}),
  "groups_paused": (503, {"error": "groups_paused"}),  # pause_groups (AOTY-53)
}


def _refused(word, info):
  info["group"] = word
  return _response(*_REFUSALS[word])


def _window_views(row, year, all_, now):
  """One member's per-year views for a (year, all_) window: the years it reads, from their registration."""
  return [yf.view(row, y) for y in core.listening_years(year, all_, now, row.get("registered_year"))]


def _skip_word(row, year, all_, now):
  """Why a group visit for (year, all_) leaves this member alone (AOTY-60), or None. Last.fm doesn't know
  them or their listening is hidden, judged as groups.window_state does (AOTY-166): by the window's own
  listening years, not_found/private (groups.UNAVAILABLE), so the visit skips exactly who the page counts
  unavailable. Or they opted out of group adds (AOTY-49). Their own page visit still syncs them."""
  terminal = {v.get("state") for v in _window_views(row, year, all_, now)}
  skip = next((s for s in ("not_found", "private") if s in terminal), None)
  return skip or ("blocked" if row.get("block_group_adds") else None)


def _needs_sync(rows, members, year, all_, now):
  """True when a visit to this window would have someone to sync (AOTY-158): a member the visit doesn't
  skip who has a listening year of the window that hasn't synced yet. The same rule `group_get` counts and
  the chart builder ranks by (groups.window_state, AOTY-160), so the page's "N of M still loading" and this
  agree."""
  for m in members:
    row = rows.get(m) or {"username": m}
    if _skip_word(row, year, all_, now):
      continue
    if grp.window_state(row, year, all_, now) == "waiting":
      return True
  return False


def group_get(deps, slug, year=None, all_=False):
  meta, members = groups_store.load(deps, slug)
  if meta is None:
    return _response(404, {"error": "no such group"})
  now = int(deps.clock())
  year = year or default_year(now)
  # Every year the window can read, before each member's registration floor (AOTY-137): their own
  # years are a subset, worked out per row below.
  rows = _get_users(deps, members, years=core.listening_years(year, all_, now, None))
  # Each member's state for the window is the chart builder's own rule (groups.window_state, AOTY-160):
  # ready, waiting or unavailable, so the page's "N of M still loading" (waiting of ready + waiting) is the
  # chart's. syncing: any of their window's years queued or running (AOTY-55), so the page looks again.
  counts = {"ready": 0, "waiting": 0, "unavailable": 0}
  syncing = 0
  for m in members:
    row = rows.get(m, {})
    counts[grp.window_state(row, year, all_, now)] += 1
    syncing += any(core.decide_sync(v, now, 0) == "in_progress" for v in _window_views(row, year, all_, now))
  out = {"id": slug, "name": meta.get("name", ""), "owner": meta.get("owner"), "members": members,
         **counts, "total": len(members), "syncing": syncing}  # fmt: skip
  # The group's finished charts (AOTY-142): a still-checking page offers one. Its index entries' ready,
  # set at build time; never a stale one.
  out["complete"] = sorted(
    (
      {"year": y, "all": a}
      for (y, a), e in grp.chart_windows(meta).items()
      if e.get("ready") is True and not e.get("stale")
    ),
    key=lambda w: (w["year"], w["all"]),
  )
  # The owner's page theme (AOTY-76): fresher than a chart.json the restyle hasn't reached.
  theme = meta.get("theme")
  if themes.valid(theme) and theme != themes.DEFAULT:
    out["theme"] = theme
  background = backgrounds.engine(meta.get("background"))  # AOTY-96, the same way
  if background:
    out["background"] = background
  return _response(200, out)


# Of the api's 30 s: members left over wait for the next claim (AOTY-122). It's checked before each member
# starts, so the worst case is 20 s plus the members in flight (at most GROUP_VISIT_WORKERS, 23 sends each
# since release from 2004, ~1-3 s). One at a time, a 50-member visit to 2004/all (1,150 messages, ~0.8 s a
# member in sandbox) deferred 25 (AOTY-161); four at a time it's about 10 s (AOTY-174).
GROUP_VISIT_BUDGET_S = 20
# Members synced at once by a visit (AOTY-174). Each member's years still go in order on one thread, so
# its FIFO group's order holds. 4 because a FIFO queue without high throughput takes 300 SendMessage calls
# a second (queues.tf sets no fifo_throughput_limit) and one worker sends ~30 a second: 4 stay near 120.
# botocore's connection pool (10) is larger. Raising it needs the SQS rate rechecked first.
GROUP_VISIT_WORKERS = 4


def group_sync(deps, slug, info, year=None, all_=False):
  """POST groups/<id>/sync (AOTY-55): a visit to the group's page queues its members' syncs.

  At most once per group_sync_cooldown_seconds (the meta's sync_requested_at, claimed atomically),
  and through request_sync for each member, so their own cooldown, pause_syncs, the new-user pause
  and the queue limit all hold. This is also how members who never visit stay fresh (AOTY-60).
  Members who are not_found, private or blocking group adds are skipped. Nothing is written while
  pause_syncs is on. If nobody was queued because every send failed, the claim is given back.
  Anyone may call it: the per-user cooldown is what bounds the Last.fm calls it can cause.

  AOTY-122: the visit is for one (year, all) window, and syncs each member's listening years for it.
  A group claims at most WINDOWS_PER_HOUR windows an hour, CLAIM_SPACING_S apart, each window with
  its own cooldown (common/groups.claim_refusal; groups_store.claim_sync). The members' messages
  carry the group's window with origin "group", so sync's track check covers a since-release year
  and the chart builder rebuilds only the member's existing charts, never making one they didn't ask
  for. A visit that runs past GROUP_VISIT_BUDGET_S leaves the remaining members ("deferred").

  AOTY-174: members run GROUP_VISIT_WORKERS at a time (_visit_members), each member's years in order on
  its own thread, so each FIFO group keeps its order. Skipped members are decided first and take no slot.
  """
  started = time.monotonic()
  now, settings = int(deps.clock()), deps.settings()
  year = year or default_year(now)
  # The current year has one window: its since-release chart is the listened one (the chart builder's
  # _chart_of), so it never takes a claim or a create of its own (AOTY-136).
  all_ = bool(all_) and year < current_year(now)
  if settings.pause_syncs:
    info["group"] = "paused"
    return _response(200, {"queued": 0, "reason": "paused"})
  if settings.history_paused and core.history_years(core.listening_years(year, all_, now), now):
    # AOTY-163: a past window is refused whole (no claim, no members, no window created); the
    # default year's window carries on.
    info["group"] = "history_paused"
    return _response(200, {"queued": 0, "reason": "history_paused"})
  meta, members = groups_store.load(deps, slug)
  if meta is None:
    return _refused("missing", info)
  # A window the group has no chart for yet is created whatever the claim says (AOTY-136): its members'
  # syncs only rebuild windows already indexed, and the claim's spacing would refuse the second window a
  # visitor picks. The page keeps looking while `creating`.
  creating = _create_window(deps, slug, meta, year, all_, now)
  cooldown, field = settings.group_sync_cooldown_seconds, grp.claim_field(year, all_)
  rows, waive = None, False
  if grp.claim_refusal(meta, field, now, cooldown) == "spacing":
    # AOTY-158: another window claimed within CLAIM_SPACING_S. A window whose members haven't synced would
    # sit "still loading" with nothing queued, and nothing brings the page back, so it goes ahead; the
    # hourly cap and this window's own cooldown still bound the group.
    rows = _get_users(deps, members, full=True)
    waive = _needs_sync(rows, members, year, all_, now)
  claimed, previous = groups_store.claim_sync(
    deps, slug, meta, now, cooldown, year, all_, waive_spacing=waive
  )
  if not claimed:
    if previous == "missing":  # deleted since the read
      return _refused("missing", info)
    info["group"] = "cooldown"
    return _response(
      200,
      {
        "queued": 0,
        "reason": "cooldown",
        "creating": creating,
        **_refusal(meta, field, now, cooldown, waive),
      },
    )
  rows = rows if rows is not None else _get_users(deps, members, full=True)
  words, todo = [], []
  for name in members:
    row = rows.get(name) or {"username": name}
    skip = _skip_word(row, year, all_, now)
    if skip:
      words.append(skip)
    else:
      todo.append((name, row))
  words += _visit_members(deps, slug, todo, year, all_, now, started)
  counts = core.tally(words)
  queued = counts.get("queued", 0)
  if not queued and counts.get("not_queued"):
    groups_store.release_sync(deps, slug, now, previous)
  info["group"] = "synced"
  info["queued"] = queued
  info["deferred"] = counts.get("deferred", 0)
  log.info("group %s visit: %s", slug, counts)
  return _response(200, {"queued": queued, "members": counts, "creating": creating})


def _visit_members(deps, slug, todo, year, all_, now, started):
  """Each (name, row) of todo through _visit_member, GROUP_VISIT_WORKERS at a time (AOTY-174): submitted
  lazily in member order, as the chart builder's cover lookups (AOTY-153), with the budget checked before
  each submit. Members in flight finish; the rest are "deferred". Leaving the pool joins every thread, so
  nothing runs after the response (when Lambda freezes). Words come back in finishing order (tally sorts)."""
  words, pending, inflight = [], iter(todo), set()
  with ThreadPoolExecutor(max_workers=GROUP_VISIT_WORKERS) as pool:
    while True:
      while len(inflight) < GROUP_VISIT_WORKERS:
        nxt = next(pending, None)
        if nxt is None:
          break
        if time.monotonic() - started > GROUP_VISIT_BUDGET_S:
          words.append("deferred")
          continue
        inflight.add(pool.submit(_visit_member, deps, slug, *nxt, year, all_, now))
      if not inflight:
        break
      done, inflight = wait(inflight, return_when=FIRST_COMPLETED)
      words += [f.result() for f in done]
  return words


def _visit_member(deps, slug, name, row, year, all_, now):
  """One member's lean sync for a group visit's window: its word. On a worker thread (AOTY-174)."""
  years = core.listening_years(year, all_, now, row.get("registered_year"))
  chart = {"year": year, "all": all_, "origin": "group"}
  try:
    return core.sync_word(*request_sync(deps, name, row, None, now, lean=True, years=years, chart=chart))
  except Exception:  # one member's failure mustn't keep the rest from syncing
    log.exception("group %s visit: sync request failed for %s", slug, _tag(name))
    return "unavailable"


# A claim lost to a racing visit, or whose rule has just passed: try again shortly.
REFUSAL_RETRY_S = 60


def _refusal(meta, field, now, cooldown, waive_spacing=False):
  """A refused visit's {"why", "retry_after"} (AOTY-158): the rule that refused it (cooldown: this window's
  own; spacing; hourly) and the seconds until it will have passed, so the page can say so and come back."""
  waited = grp.claim_wait(meta, field, now, cooldown, waive_spacing)
  why, seconds = waited if waited else ("cooldown", REFUSAL_RETRY_S)
  return {"why": why, "retry_after": seconds}


def _create_window(deps, slug, meta, year, all_, now):
  """Ask the chart builder to create the group's (year, all) chart when it has none (AOTY-136): not the
  default listened window (every member's sync builds that one), not a window already indexed, and at
  most once a minute per group (groups_store.claim_create). True when the ask was sent."""
  if (year, all_) == (default_year(now), False) or (year, all_) in grp.chart_windows(meta):
    return False
  if not groups_store.claim_create(deps, slug, now):
    return False
  payload = {"group": slug, "chart": {"year": year, "all": all_}, "create": True}
  if not chartq.send_chart(deps.sqs, deps.env.get("CHART_QUEUE_URL"), payload):
    return False
  return True


def _name_and_slug(body, info):
  """(name, slug) from a create or rename body, or (None, an answer)."""
  name = grp.clean_name(body.get("name"))
  if name is None:
    info["group"] = "bad_name"
    return None, _response(400, {"error": "bad_name", "max": grp.NAME_MAX})
  slug = grp.slug_for(name, body.get("slug"))
  if slug is None:
    info["group"] = "needs_slug"  # a name with no usable letters, or a bad slug asked for
    return None, _response(400, {"error": "needs_slug"})
  return (name, slug), None


def group_create(deps, user, body, info):
  parsed, answer = _name_and_slug(body, info)
  if answer:
    return answer
  name, slug = parsed
  now, settings = int(deps.clock()), deps.settings()
  if settings.groups_paused:  # AOTY-53: before anything is read or written
    return _refused("groups_paused", info)
  # Soft cap (user decision 2026-11-27): by_owner is read first, so two creates racing can make one more.
  if len(groups_store.owned_by(deps, user)) >= settings.max_groups_per_owner:
    info["group"] = "too_many_groups"
    return _response(409, {"error": "too_many_groups", "max": settings.max_groups_per_owner})
  # A new group starts with a random background (AOTY-96), the same for every visitor.
  if groups_store.create(deps, slug, name, user, now, backgrounds.random_engine(deps.rng)) == "taken":
    return _refused("taken", info)
  log.info("group %s created by %s", slug, _tag(user))
  info["group"] = "created"
  _request_chart(deps, slug, now)
  # The owner is the first member: a signed-in name is a real Last.fm user, so no user.getInfo.
  status, sync_body = request_sync(deps, user, _get_user(deps, user) or {"username": user}, None, now)
  return _response(201, {"id": slug, "sync": core.sync_word(status, sync_body)})


def group_rename(deps, user, slug, body, info):
  parsed, answer = _name_and_slug(body, info)
  if answer:
    return answer
  name, new_slug = parsed
  now = int(deps.clock())
  before, _ = groups_store.load(deps, slug) if new_slug != slug else (None, [])
  word, slug_after = groups_store.rename(deps, slug, new_slug, name, user, now)
  if word != "renamed":
    return _refused(word, info)
  info["group"] = "renamed" if slug_after == slug else "moved"
  if slug_after != slug:
    log.info("group %s moved to %s", slug, slug_after)
    _request_chart(deps, slug, deleted=True, charts=_chart_list(before))
  _request_chart(deps, slug_after, now)
  return _response(200, {"id": slug_after})


def group_delete(deps, user, slug, info):
  before, _ = groups_store.load(deps, slug)  # its chart list, so every year's files go (AOTY-122)
  word = groups_store.delete(deps, slug, user)
  if word != "deleted":
    return _refused(word, info)
  log.info("group %s deleted", slug)
  info["group"] = "deleted"
  _request_chart(deps, slug, deleted=True, charts=_chart_list(before))
  return _response(204, None)


def member_add(deps, user, slug, body, headers, ip, trusted, info):
  name = str(body.get("username") or "").strip().lower()
  if not core.USERNAME_RE.match(name):
    info["group"] = "bad_name"
    return _response(400, {"error": "invalid username"})
  # Cheap refusals first, so a full group or a stranger's spends no Last.fm call or IP slot.
  meta, members = groups_store.load(deps, slug)
  if meta is None:
    return _refused("missing", info)
  if meta.get("owner") != user:
    return _refused("forbidden", info)
  if name in members:
    info["group"] = "member"
    return _response(200, {"member": name, "added": False})
  if len(members) >= grp.MAX_MEMBERS:
    return _refused("full", info)
  now, settings = int(deps.clock()), deps.settings()
  # AOTY-53: paused, then the owner's hourly allowance, both before any Last.fm call or IP slot.
  if settings.groups_paused:
    return _refused("groups_paused", info)
  if not _allow_member_add(deps, user, name, now, settings.max_group_member_adds_per_hour):
    log.info("member-add limit reached for %s", _tag(user))
    info["group"] = "too_many_adds"
    return _response(429, {"error": "too_many_adds", "max": settings.max_group_member_adds_per_hour})
  row = _get_user(deps, name)
  # Opted out of being added (AOTY-49 sets it). Neutral: an owner never learns why.
  if name != user and row.get("block_group_adds"):
    info["group"] = "cannot_add"
    return _response(409, {"error": "cannot_add"})
  row, display, refused = check_new_user(deps, name, row, headers, ip, trusted, now, settings)
  if refused:
    info["group"] = core.sync_outcome(*refused)
    return _response(*refused)
  if not row.get("last_synced_at"):  # a member who'd never sync would wait on the page for good
    if settings.new_users_paused:
      info["group"] = "paused"
      return _response(503, {"error": "paused"})
    if _queue_depth(deps) > settings.max_queue_for_new:
      info["group"] = "busy"
      return _response(503, {"error": "busy"})
  word = groups_store.add_member(deps, slug, user, name, now)
  if word == "member":
    info["group"] = "member"
    return _response(200, {"member": name, "added": False})
  if word != "added":
    return _refused(word, info)
  log.info("group %s: added %s", slug, _tag(name))
  _request_chart(deps, slug, now)
  status, sync_body = request_sync(deps, name, row, display, now)
  info["group"] = "added"
  return _response(201, {"member": name, "added": True, "sync": core.sync_word(status, sync_body),
                         "status": sync_body.get("status")})  # fmt: skip


def member_remove(deps, user, slug, name, info):
  """The owner removes anyone; anyone else only themselves (leaving, AOTY-49)."""
  if not core.USERNAME_RE.match(name or ""):
    info["group"] = "bad_name"
    return _response(400, {"error": "invalid username"})
  word = groups_store.remove_member(deps, slug, user, name, int(deps.clock()))
  if word in _REFUSALS:
    return _refused(word, info)
  # removed or absent: either way they aren't a member now. A member's own removal is "left".
  info["group"] = "left" if word == "removed" and name == user else word
  if word == "removed":
    log.info("group %s: removed %s", slug, _tag(name))
    _request_chart(deps, slug, int(deps.clock()))
  return _response(204, None)


# ---- opting out (AOTY-49) -------------------------------------------------------------------
#
# GET me/memberships  {groups: [{id, name, owner}], block_group_adds}: the groups the caller is in
#                     that someone else owns (their own are in me/groups), and their setting
# PUT me/settings     {block_group_adds: bool} -> 200 the same | 400 bad_settings. While it's on,
#                     another owner's add is refused with member_add's neutral 409 cannot_add; adds
#                     to the caller's own groups aren't affected. Existing memberships stay: leaving
#                     is DELETE groups/<id>/members/<own name>, one group at a time.


def my_memberships(deps, user, info):
  groups = groups_store.member_of(deps, user)
  blocked = bool(_get_user(deps, user).get("block_group_adds"))
  info["group"] = "memberships"
  return _response(200, {"groups": groups, "block_group_adds": blocked})


def put_settings(deps, user, body, info):
  block = body.get("block_group_adds")
  if set(body) != {"block_group_adds"} or not isinstance(block, bool):
    info["group"] = "bad_settings"
    return _response(400, {"error": "bad_settings"})
  # The row may not exist yet (signed in, never synced). Making it is safe: a signed-in name is a
  # real Last.fm user, and with no last_synced_at their first sync still counts as new.
  if block:
    deps.ddb.update_item(TableName=deps.env["USERS_TABLE"], Key={"username": {"S": user}},
                         UpdateExpression="SET block_group_adds = :t",
                         ExpressionAttributeValues={":t": {"BOOL": True}})  # fmt: skip
  else:
    try:  # only an existing row: an UpdateItem that removes would otherwise make a bare one
      deps.ddb.update_item(TableName=deps.env["USERS_TABLE"], Key={"username": {"S": user}},
                           UpdateExpression="REMOVE block_group_adds",
                           ConditionExpression="attribute_exists(username)")  # fmt: skip
    except Exception as e:
      if _error_code(e) != "ConditionalCheckFailedException":
        raise
  log.info("%s %s group adds", _tag(user), "blocked" if block else "allowed")
  info["group"] = "blocked" if block else "unblocked"
  return _response(200, {"block_group_adds": block})


# ---- page themes (AOTY-65) ----------------------------------------------------------------
#
# POST <base>api/users/<name>/theme {"theme": <common.themes id>}: the signed-in owner of <name>
# sets their chart page's theme. group_writes is the kill switch for this write too (it gates
# every signed-in write). The row's theme is the truth; the chart builder's restyle event copies
# it into the published chart.json within seconds, and every full build carries it after that.


def post_theme(deps, event, headers, name, info):
  return _post_style(deps, event, headers, name, info, "theme", themes.valid, themes.IDS)


# POST <base>api/users/<name>/background {"background": <common.backgrounds id>} (AOTY-96): the
# same write for the page's background, "none" included. Its restyle is the theme's: the chart
# builder copies both from the row.
def post_background(deps, event, headers, name, info):
  return _post_style(deps, event, headers, name, info, "background", backgrounds.valid, backgrounds.IDS)


def _post_style(deps, event, headers, name, info, field, valid, ids):
  """The owner's write of one of their page's style fields (field, field_set_at on the row)."""
  if deps.env.get("GROUP_WRITES") != "true":
    info[field] = "disabled"
    return _response(503, {"error": "writes_off"})
  if not headers.get("content-type", "").lower().startswith("application/json"):
    info[field] = "not_json"
    return _response(415, {"error": "send content-type: application/json"})
  keys = _auth_keys(deps)
  if not keys:  # not 401: an SSM outage mustn't read as signed out
    info[field] = "signin_unavailable"
    return _response(503, {"error": "signin_unavailable"})
  try:
    user, word = session_user(deps, event, keys)
  except SessionUnavailable:
    info[field] = "signin_unavailable"
    return _response(503, {"error": "signin_unavailable"})
  if not user:
    info[field] = word
    return _response(401, {"error": "signed_out"})
  if user != name:
    info[field] = "not_owner"
    return _response(403, {"error": "not_owner"})
  body = _json_body(event)
  if body is None or not valid(body.get(field)):
    info[field] = f"unknown_{field}"
    return _response(400, {"error": f"unknown_{field}", f"{field}s": sorted(ids)})
  value, now = body[field], int(deps.clock())
  try:
    # Only an existing row: a style alone mustn't make a users row (it would read as a known user).
    deps.ddb.update_item(TableName=deps.env["USERS_TABLE"], Key={"username": {"S": name}},
                         UpdateExpression="SET #f = :v, #at = :n",
                         ConditionExpression="attribute_exists(username)",
                         ExpressionAttributeNames={"#f": field, "#at": f"{field}_set_at"},
                         ExpressionAttributeValues={":v": {"S": value}, ":n": {"N": str(now)}})  # fmt: skip
  except Exception as e:
    if _error_code(e) != "ConditionalCheckFailedException":
      raise
    info[field] = "no_chart"
    return _response(404, {"error": "no_chart"})
  _request_restyle(deps, name)
  info[field] = "set"
  return _response(200, {field: value})


def _chart_tag(chart):
  if not chart:
    return "d"
  return f"{'g' if chart.get('origin') == 'group' else ''}{chart['year']}{'a' if chart.get('all') else ''}"


def _request_user_chart(deps, name, chart):
  """Ask the chart builder to make this chart if it doesn't exist yet (AOTY-119). Async, best effort."""
  chartq.send_chart(
    deps.sqs, deps.env.get("CHART_QUEUE_URL"), {"username": name, "chart": chart, "create": True}
  )


def _request_restyle(deps, name):
  """Ask the chart builder to copy the row's theme into the published chart. Async; a failure is
  logged and the next build carries the theme, so the write still succeeds."""
  chartq.send_chart(deps.sqs, deps.env.get("CHART_QUEUE_URL"), {"username": name, "restyle": True})


def _chart_list(meta):
  """The (year, all) pairs of a group's charts, from the meta's index (the chart builder's)."""
  try:
    charts = json.loads((meta or {}).get("charts") or "[]")
  except ValueError:
    return []
  return [
    {"year": c["year"], "all": bool(c.get("all"))} for c in charts if isinstance(c, dict) and "year" in c
  ]


def _request_chart(deps, slug, requested_at=None, deleted=False, charts=None):
  """Ask the chart builder to rebuild a group's charts, every year's (AOTY-122), or delete them
  (charts: the list the meta had, so older years' files go too). Async; a failure is logged and
  leaves the charts stale until the next change, never failing the write."""
  if deleted:
    payload = {"group": slug, "deleted": True, **({"charts": charts} if charts else {})}
  else:
    payload = {"group": slug, "requested_at": requested_at, "rebuild": "all"}
  chartq.send_chart(deps.sqs, deps.env.get("CHART_QUEUE_URL"), payload)


# ---- users table --------------------------------------------------------------------------


def _get_user(deps, name):
  out = deps.ddb.get_item(
    TableName=deps.env["USERS_TABLE"], Key={"username": {"S": name}}, ConsistentRead=True
  )
  return _from_item(out.get("Item") or {})


# What groups.window_state and decide_sync read, as the default year's attributes (AOTY-117).
_BATCH_YEAR_FIELDS = ("state", "sync_finished_at", "chart_built_at", "sync_requested_at", "sync_started_at")
RETRIES = 4


# Past this many years a status read takes whole rows (AOTY-137). The real ceiling is the 4 KB
# projection expression, about 130 years of placeholders; 50 whole rows stay far under BatchGetItem's
# 16 MB, and unprocessed keys are retried below.
PROJECT_MAX_YEARS = 8


def _get_users(deps, names, full=False, years=None):
  """{name: row} for the users rows that exist, with the fields groups.window_state and decide_sync
  read for each of `years` (default: the default year), plus registered_year (whole rows when full,
  for request_sync, or past PROJECT_MAX_YEARS years). BatchGetItem (at most MAX_MEMBERS, 50 names, under
  its 100), retrying unprocessed keys. Eventually consistent: a group visit's rows may be a moment old, and
  _mark_queued's condition is what stops a double queue."""
  table, found = deps.env["USERS_TABLE"], {}
  if not names:
    return found
  request = {"Keys": [{"username": {"S": n}} for n in names]}
  years = [default_year(int(deps.clock()))] if years is None else list(dict.fromkeys(years))
  if not full and len(years) <= PROJECT_MAX_YEARS:
    # Each year's fields under that year's names (AOTY-117; 2026's are the unsuffixed ones), each named
    # once: a path projected twice is a ValidationException.
    fields = list(
      dict.fromkeys(["registered_year", *(yf.field(f, y) for y in years for f in _BATCH_YEAR_FIELDS)])
    )
    attrs = {f"#y{i}": f for i, f in enumerate(fields)}
    request |= {"ProjectionExpression": "username, " + ", ".join(attrs), "ExpressionAttributeNames": attrs}
  pending = {table: request}
  for attempt in range(RETRIES + 1):
    out = deps.ddb.batch_get_item(RequestItems=pending)
    for raw in out.get("Responses", {}).get(table, []):
      row = _from_item(raw)
      found[row["username"]] = row
    pending = out.get("UnprocessedKeys") or {}
    if not pending:
      return found
    if attempt == RETRIES:
      raise RuntimeError("BatchGetItem left unprocessed keys after retries")
    deps.sleep(0.2 * 2**attempt)
  return found


def _from_item(item):
  """dynamo.from_item, plus the progress maps the sync worker writes (one a year, AOTY-117)."""
  row = dynamo.from_item(item)
  for k, v in item.items():
    if (k == "progress" or k.startswith("progress_")) and "M" in v:
      row[k] = dynamo.from_item(v["M"])
  return row


def _update(deps, name, fields, remove=()):
  names = {f"#f{i}": k for i, k in enumerate(fields)}
  values = dynamo.to_item({f":f{i}": v for i, v in enumerate(fields.values())})
  expr = "SET " + ", ".join(f"#f{i} = :f{i}" for i in range(len(fields)))
  if remove:
    names.update({f"#r{i}": k for i, k in enumerate(remove)})
    expr += " REMOVE " + ", ".join(f"#r{i}" for i in range(len(remove)))
  deps.ddb.update_item(TableName=deps.env["USERS_TABLE"], Key={"username": {"S": name}},
                       UpdateExpression=expr, ExpressionAttributeNames=names,
                       ExpressionAttributeValues=values)  # fmt: skip


def _mark_queued(deps, name, now, cooldown, display, ticket=None, background=None, year=None, extra=None):
  """Set state=queued and sync_requested_at (and queue_ticket), unless another request beat us
  to it. True if set. year: whose fields (common/yearfields, AOTY-117), the default year when None.
  extra: account fields to set with it (a new user's registered_year).

  The condition repeats decide_sync atomically: no recent request, and no live sync (one idle
  past STUCK_AFTER counts as dead; decide_sync has already kept a queued row in a long queue).
  background (a new user's, AOTY-96) is set only where the row has none: if_not_exists, so a
  retried first sync never re-rolls it and an owner's pick is never overwritten.
  """
  year = default_year(now) if year is None else year
  fields = yf.fields({"state": "queued", "sync_requested_at": now}, year) | (extra or {})
  if display:
    fields["display_name"] = display
  if ticket is not None:
    fields["queue_ticket"] = ticket
  names = {"#s": yf.field("state", year), "#rq": yf.field("sync_requested_at", year),
           "#st": yf.field("sync_started_at", year), **{f"#f{i}": k for i, k in enumerate(fields)}}  # fmt: skip
  values = dynamo.to_item({
    ":cool": now - cooldown, ":stuck": now - core.STUCK_AFTER,
    ":q": "queued", ":sy": "syncing", ":rt": "retrying",
    **{f":f{i}": v for i, v in enumerate(fields.values())},
  })  # fmt: skip
  sets = [f"#f{i} = :f{i}" for i in range(len(fields))]
  if background:
    names["#bg"] = "background"
    values[":bg"] = {"S": background}
    sets.append("#bg = if_not_exists(#bg, :bg)")
  condition = (
    "(attribute_not_exists(#rq) OR #rq < :cool)"
    " AND (attribute_not_exists(#s) OR NOT (#s IN (:q, :sy, :rt))"
    " OR (#rq < :stuck AND (attribute_not_exists(#st) OR #st < :stuck)))"
  )
  try:
    deps.ddb.update_item(
      TableName=deps.env["USERS_TABLE"],
      Key={"username": {"S": name}},
      UpdateExpression="SET " + ", ".join(sets) + " REMOVE expires_at",
      ConditionExpression=condition,
      ExpressionAttributeNames=names,
      ExpressionAttributeValues=values,
    )
  except Exception as e:
    if _error_code(e) == "ConditionalCheckFailedException":
      return False
    raise
  return True


def _restore(deps, name, previous):
  """Undo _mark_queued after a failed send, so the cooldown doesn't start for nothing."""
  try:
    keep = {k: v for k, v in previous.items() if v is not None}
    gone = [k for k, v in previous.items() if v is None]
    if keep:
      _update(deps, name, keep, remove=gone)
    else:
      names = {f"#r{i}": k for i, k in enumerate(gone)}
      deps.ddb.update_item(TableName=deps.env["USERS_TABLE"], Key={"username": {"S": name}},
                           UpdateExpression="REMOVE " + ", ".join(names),
                           ExpressionAttributeNames=names)  # fmt: skip
  except Exception:
    log.exception("could not undo the queued mark for %s", _tag(name))


# ---- queue tickets (AOTY-26; the counters are api_core.queue_place's) ----------------------

QUEUE_KEY = {"id": {"S": "queue"}}


def _take_ticket(deps):
  """The next place in line (the queue item's joined counter), or None if it can't be had: the
  sync is queued anyway, just without a position to show."""
  try:
    out = deps.ddb.update_item(
      TableName=deps.env["GUARD_TABLE"], Key=QUEUE_KEY, UpdateExpression="ADD #j :one",
      ExpressionAttributeNames={"#j": "joined"}, ExpressionAttributeValues={":one": {"N": "1"}},
      ReturnValues="UPDATED_NEW",
    )  # fmt: skip
    return int(out["Attributes"]["joined"]["N"])
  except Exception:
    log.exception("could not take a queue ticket")
    return None


def _burn_tickets(deps, ticket):
  """Count a ticket no sync will start with as used up, so the places behind it move up."""
  if ticket is None:
    return
  try:
    deps.ddb.update_item(
      TableName=deps.env["GUARD_TABLE"], Key=QUEUE_KEY, UpdateExpression="ADD #s :one",
      ExpressionAttributeNames={"#s": "started"}, ExpressionAttributeValues={":one": {"N": "1"}},
    )  # fmt: skip
  except Exception:
    log.exception("could not burn a queue ticket")


def _queue_counters(deps):
  """The queue item's counters, cached like the depth; None when unreadable (no position shown)."""
  now = deps.clock()
  if deps.counters_cache and now < deps.counters_cache[0]:
    return deps.counters_cache[1]
  try:
    item = deps.ddb.get_item(TableName=deps.env["GUARD_TABLE"], Key=QUEUE_KEY).get("Item") or {}
    counters = {k: int(v["N"]) for k, v in item.items() if "N" in v}
  except Exception:
    log.exception("could not read the queue counters")
    return None
  deps.counters_cache = (now + DEPTH_TTL_S, counters)
  return counters


IP_WINDOW_S = 3600


def _allow_new_name(deps, name, ip, now, limit):
  """Count name against ip's distinct new names this hour; False once over limit.

  The guard table item ip#<hash>#<hour> holds a string set of hashed names. Adding a name is
  conditional: room left, or the name is already there, so retrying the same name (say after
  lastfm_unavailable) never uses up the allowance. Items expire an hour after their window.
  """
  hour = now // IP_WINDOW_S
  return _allow_in_window(deps, core.ip_limit_key(ip, hour), name, hour, limit)


def _allow_member_add(deps, owner, name, now, limit):
  """Count name against owner's distinct member adds this hour (AOTY-53), across their groups, as
  the per-IP limit counts new names: item adds#<owner hash>#<hour>; the same name again is free."""
  hour = now // IP_WINDOW_S
  return _allow_in_window(deps, core.owner_adds_key(owner, hour), name, hour, limit)


def _allow_in_window(deps, key, name, hour, limit):
  tag = core.name_tag(name)
  try:
    deps.ddb.update_item(
      TableName=deps.env["GUARD_TABLE"],
      Key={"id": {"S": key}},
      UpdateExpression="ADD #n :h SET #e = if_not_exists(#e, :exp)",
      ConditionExpression="attribute_not_exists(#n) OR size(#n) < :lim OR contains(#n, :t)",
      ExpressionAttributeNames={"#n": "names", "#e": "expires_at"},
      ExpressionAttributeValues={
        ":h": {"SS": [tag]}, ":t": {"S": tag}, ":lim": {"N": str(limit)},
        ":exp": {"N": str((hour + 2) * IP_WINDOW_S)},
      },
    )  # fmt: skip
  except Exception as e:
    if _error_code(e) == "ConditionalCheckFailedException":
      return False
    raise
  return True


def _log_header_shape(headers, trusted):
  """Which client-IP headers arrive, without any address or secret (AOTY-26: confirm on staging
  that CloudFront's header arrives before enforcing, and which IP header to rely on)."""
  xff = [p for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]
  log.info(
    "ip headers: viewer_address=%s xff_entries=%d origin_header=%s origin_ok=%s",
    "cloudfront-viewer-address" in headers, len(xff), ORIGIN_HEADER in headers, trusted,
  )  # fmt: skip


DEPTH_TTL_S = 10  # status polls from a crowd of queued pages would otherwise each call SQS


def _queue_depth(deps, url=None):
  """A sync queue's waiting messages (the main queue when url is None), cached per queue."""
  url = url or deps.env["SYNC_QUEUE_URL"]
  now = deps.clock()
  cached = deps.depth_cache.get(url)
  if cached and now < cached[0]:
    return cached[1]
  try:
    out = deps.sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])
    depth = int(out["Attributes"]["ApproximateNumberOfMessages"])
  except Exception:
    log.exception("could not read the %s queue depth", syncq.name_of(deps.env, url))
    return 0
  deps.depth_cache[url] = (now + DEPTH_TTL_S, depth)
  return depth


def _error_code(e):
  return str((getattr(e, "response", None) or {}).get("Error", {}).get("Code", ""))


def _tag(username):
  """A short stable hash, so logs can follow one user without naming them (as sync's)."""
  if not username:
    return "-"
  return hashlib.sha256(str(username).lower().encode()).hexdigest()[:10]

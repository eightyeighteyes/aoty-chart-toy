"""Runtime guardrail settings (AOTY-26): SSM parameters that change behaviour without a deploy.

  /kamp-aoty/<env>/pause_new_users        true|false  new users get "we're at capacity"
  /kamp-aoty/<env>/pause_syncs            true|false  no syncs are queued at all
  /kamp-aoty/<env>/sync_cooldown_seconds  int > 0     per-user cooldown between page-visit syncs
  /kamp-aoty/<env>/new_users_per_ip_hour  int > 0     distinct new usernames one IP may try per hour
  /kamp-aoty/<env>/max_queue_for_new      int > 0     new users are refused while the sync queue is deeper
  /kamp-aoty/<env>/group_sync_cooldown_seconds
                                          int > 0     a group page's visit syncs its members at most this often
  /kamp-aoty/<env>/max_groups_per_owner   int > 0     groups one person may own (AOTY-53; soft: counted before
                                                      a create, so two racing creates can make one more)
  /kamp-aoty/<env>/max_group_member_adds_per_hour
                                          int > 0     member adds one owner may try per hour, across their groups
  /kamp-aoty/<env>/pause_groups           true|false  no group creates or member adds; group pages, renames,
                                                      removals, leaving and visit syncs carry on
  /kamp-aoty/<env>/pause_history          true|false  no history syncs (AOTY-163): a request naming any year but
                                                      the default and current ones is refused whole (users:
                                                      503 history_paused; group visits: 200, nothing queued)
  /kamp-aoty/<env>/max_history_years_per_hour
                                          int > 0     distinct history years one user may queue per hour
  /kamp-aoty/<env>/new_history_per_ip_hour
                                          int > 0     distinct new usernames one IP may try per hour with a
                                                      history request (on top of new_users_per_ip_hour)

Values are set by hand (`aws ssm put-parameter --type String --overwrite`); Terraform only knows the
names, as for the other parameters (infra/modules/stack/ssm.tf). A missing parameter means its
default. Reads are cached for TTL_S plus jitter per warm container, so a change lands within about
half a minute.

Failure rules:
- A malformed value is ignored: the last good value (else the default) stays, with an error log and
  a GuardrailBadValue metric, so a typo can't silently un-pause anything.
- If SSM can't be read, the last good settings stay. A container that has never read them treats
  new users, group writes and history as paused (Settings.new_users_paused, groups_paused,
  history_paused): during a surge, a cold start mustn't ignore an active pause.
- GetParameters takes at most 10 names, so NAMES is read in chunks; if any chunk fails, the whole
  read counts as failed (all the last good settings stay).
"""

import hmac
import json
import logging
import random
import time
from dataclasses import dataclass, replace

log = logging.getLogger()

TTL_S = 30
JITTER_S = 5
NAMESPACE = "kamp-aoty"


@dataclass(frozen=True)
class Settings:
  pause_new_users: bool = False
  pause_syncs: bool = False
  sync_cooldown_seconds: int = 600
  new_users_per_ip_hour: int = 10
  max_queue_for_new: int = 500
  group_sync_cooldown_seconds: int = 3600  # AOTY-55
  max_groups_per_owner: int = 10  # AOTY-53
  max_group_member_adds_per_hour: int = 50
  pause_groups: bool = False
  pause_history: bool = False  # AOTY-163
  max_history_years_per_hour: int = 30
  new_history_per_ip_hour: int = 3
  loaded: bool = True  # False until a read of SSM has succeeded once

  @property
  def new_users_paused(self):
    return self.pause_new_users or self.pause_syncs or not self.loaded

  @property
  def groups_paused(self):
    return self.pause_groups or not self.loaded

  @property
  def history_paused(self):
    return self.pause_history or not self.loaded


DEFAULTS = Settings()
NAMES = (
  "pause_new_users",
  "pause_syncs",
  "sync_cooldown_seconds",
  "new_users_per_ip_hour",
  "max_queue_for_new",
  "group_sync_cooldown_seconds",
  "max_groups_per_owner",
  "max_group_member_adds_per_hour",
  "pause_groups",
  "pause_history",
  "max_history_years_per_hour",
  "new_history_per_ip_hour",
)
MAX_NAMES_PER_CALL = 10  # SSM GetParameters' limit: the read is split into chunks of this many


def parse(name, raw):
  """The typed value of one parameter, or raise ValueError."""
  value = raw.strip().lower()
  if isinstance(getattr(DEFAULTS, name), bool):
    if value in ("true", "false"):
      return value == "true"
    raise ValueError(f"{name} must be true or false")
  if value.isdigit() and int(value) > 0:
    return int(value)
  raise ValueError(f"{name} must be a positive integer")


def merge(previous, values):
  """Settings from {name: raw string} over previous; returns (settings, names that were malformed).

  A name absent from values goes back to its default (the parameter was deleted).
  """
  out, bad = {}, []
  for name in NAMES:
    if name not in values:
      out[name] = getattr(DEFAULTS, name)
      continue
    try:
      out[name] = parse(name, values[name])
    except ValueError:
      bad.append(name)
      out[name] = getattr(previous, name) if previous.loaded else getattr(DEFAULTS, name)
  return replace(DEFAULTS, **out, loaded=True), bad


class Reader:
  """Cached settings for one environment's prefix. get() never raises."""

  def __init__(self, ssm, prefix, *, env_name="", clock=time.monotonic, jitter=random.uniform):
    self.ssm, self.prefix, self.env_name = ssm, prefix, env_name
    self._clock, self._jitter = clock, jitter
    self._settings = replace(DEFAULTS, loaded=False)
    self._expires = None

  def get(self):
    now = self._clock()
    if self._expires is not None and now < self._expires:
      return self._settings
    try:
      values = {}
      for i in range(0, len(NAMES), MAX_NAMES_PER_CALL):
        out = self.ssm.get_parameters(Names=[self.prefix + n for n in NAMES[i : i + MAX_NAMES_PER_CALL]])
        values.update({p["Name"].removeprefix(self.prefix): p["Value"] for p in out.get("Parameters", [])})
    except Exception:  # any chunk failing: half a read would reset the other half to defaults
      log.exception("could not read guardrail settings; keeping the last good ones")
      self._expires = now + 5  # retry soon, but don't hammer SSM from every request
      return self._settings
    self._settings, bad = merge(self._settings, values)
    for name in bad:
      log.error("guardrail %s has a malformed value; ignored", name)
    if bad:
      _emit_bad(self.env_name, len(bad))
    self._expires = now + TTL_S + self._jitter(0, JITTER_S)
    return self._settings


ORIGIN_SECRETS = ("origin_secret", "origin_secret_previous")
SECRET_TTL_S = 300


class Secrets:
  """Cached SecureStrings under one environment's prefix. get() returns {name: value} for the
  names that exist and are non-empty, and never raises.

  On an SSM failure the last good values stay, so a blip neither opens a lock nor locks everyone
  out. A cold container that can't read them has none: callers treat that as "no secret" and fail
  closed (a 403 for the origin lock, a 503 for sign-in).
  """

  def __init__(self, ssm, prefix, names, *, clock=time.monotonic):
    self.ssm, self.prefix, self.names, self._clock = ssm, prefix, tuple(names), clock
    self._values, self._expires = {}, None

  def get(self):
    now = self._clock()
    if self._expires is not None and now < self._expires:
      return self._values
    try:
      out = self.ssm.get_parameters(Names=[self.prefix + n for n in self.names], WithDecryption=True)
      self._values = {
        p["Name"].removeprefix(self.prefix): p["Value"] for p in out.get("Parameters", []) if p.get("Value")
      }
      self._expires = now + SECRET_TTL_S
    except Exception:
      log.exception("could not read %s; keeping the last good values", ", ".join(self.names))
      self._expires = now + 5
    return self._values


class OriginSecrets(Secrets):
  """kamp.fm's CloudFront origin secret(s) (AOTY-26), SecureStrings written by kamp-site.

  get() returns the values that exist (none in sandbox, which isn't behind CloudFront).
  _previous is only there while a rotation is rolling out. With none, the api treats a request as
  "not from CloudFront": with enforcement on, that's a 403 until SSM answers again.
  """

  def __init__(self, ssm, prefix, *, clock=time.monotonic):
    super().__init__(ssm, prefix, ORIGIN_SECRETS, clock=clock)

  def get(self):
    values = super().get()
    return tuple(values[n] for n in self.names if n in values)


def origin_ok(header, secrets):
  """True when the request's x-kamp-origin header matches one of the secrets (constant time)."""
  if not header or not secrets:
    return False
  given = header.encode()
  return any(hmac.compare_digest(given, s.encode()) for s in secrets)


def _emit_bad(env_name, count):
  print(json.dumps({
    "_aws": {
      "Timestamp": int(time.time() * 1000),
      "CloudWatchMetrics": [{"Namespace": NAMESPACE, "Dimensions": [["Environment"]],
                             "Metrics": [{"Name": "GuardrailBadValue", "Unit": "Count"}]}],
    },
    "Environment": env_name,
    "GuardrailBadValue": count,
  }))  # fmt: skip

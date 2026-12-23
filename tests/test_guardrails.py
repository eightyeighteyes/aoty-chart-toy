"""Runtime guardrail settings from SSM (lambdas/common/guardrails.py, AOTY-26)."""

import json
import re
from pathlib import Path

import pytest

from common import guardrails as g

PREFIX = "/kamp-aoty/test/"


class FakeSSM:
  def __init__(self, values=None, fail=False, fail_call=None):
    self.values, self.fail, self.calls = dict(values or {}), fail, 0
    self.fail_call = fail_call  # the 1-based call number that fails (a chunk of a read)
    self.sizes = []

  def get_parameters(self, Names):
    self.calls += 1
    self.sizes.append(len(Names))
    assert len(Names) <= 10, f"GetParameters takes at most 10 names, got {len(Names)}"
    if self.fail or self.calls == self.fail_call:
      raise RuntimeError("SSM down")
    return {
      "Parameters": [{"Name": n, "Value": self.values[n.removeprefix(PREFIX)]} for n in Names
                     if n.removeprefix(PREFIX) in self.values],
      "InvalidParameters": [n for n in Names if n.removeprefix(PREFIX) not in self.values],
    }  # fmt: skip


class Clock:
  def __init__(self):
    self.t = 1000.0

  def __call__(self):
    return self.t


def reader(ssm, clock=None):
  return g.Reader(ssm, PREFIX, clock=clock or Clock(), jitter=lambda a, b: 0)


def test_no_parameters_means_the_defaults_and_new_users_welcome():
  s = reader(FakeSSM()).get()
  assert s == g.DEFAULTS and not s.new_users_paused


def test_values_are_parsed():
  s = reader(FakeSSM({"pause_new_users": "True", "sync_cooldown_seconds": " 3600 ",
                      "max_queue_for_new": "50", "group_sync_cooldown_seconds": "7200"})).get()  # fmt: skip
  assert s.pause_new_users and s.new_users_paused and not s.pause_syncs
  assert s.sync_cooldown_seconds == 3600 and s.max_queue_for_new == 50
  assert s.group_sync_cooldown_seconds == 7200


def test_pausing_syncs_pauses_new_users_too():
  assert reader(FakeSSM({"pause_syncs": "true"})).get().new_users_paused


@pytest.mark.parametrize("name,raw", [("pause_new_users", "yes"), ("pause_syncs", "1"),
                                      ("sync_cooldown_seconds", "0"), ("new_users_per_ip_hour", "-3"),
                                      ("max_queue_for_new", "10.5"),
                                      ("group_sync_cooldown_seconds", "0"), ("pause_groups", "on"),
                                      ("max_groups_per_owner", "0"),
                                      ("max_group_member_adds_per_hour", "x")])  # fmt: skip
def test_malformed_values_are_rejected(name, raw):
  with pytest.raises(ValueError):
    g.parse(name, raw)


def test_a_typo_keeps_the_last_good_value(capsys):
  ssm, clock = FakeSSM({"pause_new_users": "true"}), Clock()
  r = reader(ssm, clock)
  assert r.get().pause_new_users
  ssm.values["pause_new_users"] = "flase"
  clock.t += g.TTL_S + 1
  assert r.get().pause_new_users  # still paused: a typo mustn't un-pause
  (line,) = [json.loads(x) for x in capsys.readouterr().out.splitlines() if '"GuardrailBadValue"' in x]
  assert line["GuardrailBadValue"] == 1 and "_aws" not in line  # a plain field (AOTY-171)


def test_a_typo_on_a_first_read_means_the_default():
  s = reader(FakeSSM({"sync_cooldown_seconds": "ten"})).get()
  assert s.sync_cooldown_seconds == 600 and s.loaded


def test_a_deleted_parameter_goes_back_to_its_default():
  ssm, clock = FakeSSM({"pause_new_users": "true"}), Clock()
  r = reader(ssm, clock)
  r.get()
  del ssm.values["pause_new_users"]
  clock.t += g.TTL_S + 1
  assert not r.get().pause_new_users


def test_reads_are_cached():
  ssm, clock = FakeSSM(), Clock()
  r = reader(ssm, clock)
  r.get()
  per_read = ssm.calls
  clock.t += g.TTL_S - 1
  r.get()
  assert ssm.calls == per_read
  clock.t += 2
  r.get()
  assert ssm.calls == 2 * per_read


def test_ssm_down_on_a_cold_start_pauses_new_users_and_groups_only():
  s = reader(FakeSSM(fail=True)).get()
  assert s.new_users_paused and not s.pause_syncs and s.sync_cooldown_seconds == 600
  assert s.groups_paused and not s.pause_groups  # AOTY-53


def test_group_knobs_parse_and_default():
  s = reader(FakeSSM()).get()
  assert (s.max_groups_per_owner, s.max_group_member_adds_per_hour, s.groups_paused) == (10, 50, False)
  s = reader(FakeSSM({"max_groups_per_owner": "3", "max_group_member_adds_per_hour": "7",
                      "pause_groups": "true"})).get()  # fmt: skip
  assert (s.max_groups_per_owner, s.max_group_member_adds_per_hour, s.groups_paused) == (3, 7, True)
  assert not s.new_users_paused  # pausing groups pauses nothing else


def test_the_read_is_split_into_chunks_of_ten():
  ssm = FakeSSM({"pause_history": "true", "pause_new_users": "true"})
  s = reader(ssm).get()
  assert len(g.NAMES) > 10 and sum(ssm.sizes) == len(g.NAMES) and max(ssm.sizes) <= 10
  assert s.pause_history and s.pause_new_users  # names from both chunks are read


def test_history_knobs_parse_and_default():  # AOTY-163
  s = reader(FakeSSM()).get()
  assert (s.pause_history, s.max_history_years_per_hour, s.new_history_per_ip_hour) == (False, 30, 3)
  assert not s.history_paused
  s = reader(FakeSSM({"pause_history": "true", "max_history_years_per_hour": "5",
                      "new_history_per_ip_hour": "1"})).get()  # fmt: skip
  assert (s.max_history_years_per_hour, s.new_history_per_ip_hour, s.history_paused) == (5, 1, True)
  assert not s.new_users_paused and not s.groups_paused  # pausing history pauses nothing else


@pytest.mark.parametrize("name,raw", [("pause_history", "yes"), ("max_history_years_per_hour", "0"),
                                      ("new_history_per_ip_hour", "x")])  # fmt: skip
def test_malformed_history_values_are_rejected(name, raw):
  with pytest.raises(ValueError):
    g.parse(name, raw)


def test_a_failed_second_chunk_on_a_cold_start_pauses_history():
  s = reader(FakeSSM({"pause_new_users": "false"}, fail_call=2)).get()
  assert not s.loaded and s.history_paused and s.new_users_paused and s.groups_paused


def test_a_failed_second_chunk_later_keeps_all_the_last_good_settings():
  ssm, clock = FakeSSM({"sync_cooldown_seconds": "3600", "pause_history": "true"}), Clock()
  r = reader(ssm, clock)
  first = r.get()
  calls = ssm.calls
  ssm.values["sync_cooldown_seconds"] = "60"  # in the first chunk, which succeeds
  ssm.values["pause_history"] = "false"
  ssm.fail_call = calls + 2  # the next read's second chunk fails
  clock.t += g.TTL_S + 1
  assert r.get() == first  # half a read is no read: nothing from the first chunk is applied


def test_a_cold_start_refuses_history():
  s = reader(FakeSSM(fail=True)).get()
  assert s.history_paused and not s.pause_history


def test_terraform_grants_exactly_the_guardrail_names():
  """ssm.tf's guardrail_names build the functions' GetParameters grant: a name missing there is
  refused by IAM in a deployed Lambda, which fails the whole read (the chunk) and keeps old settings."""
  tf = (Path(__file__).resolve().parent.parent / "infra" / "modules" / "stack" / "ssm.tf").read_text()
  block = tf.split("guardrail_names = [")[1].split("]")[0]
  assert re.findall(r'"([a-z_]+)"', block) == list(g.NAMES)


class SecretSSM(FakeSSM):
  def get_parameters(self, Names, WithDecryption=False):
    assert WithDecryption
    return super().get_parameters(Names)


def test_origin_secrets_are_read_cached_and_kept_through_a_blip():
  ssm, clock = SecretSSM({"origin_secret": "a", "origin_secret_previous": "b"}), Clock()
  r = g.OriginSecrets(ssm, PREFIX, clock=clock)
  assert r.get() == ("a", "b")
  clock.t += g.SECRET_TTL_S - 1
  r.get()
  assert ssm.calls == 1
  ssm.fail = True
  clock.t += 2
  assert r.get() == ("a", "b")


def test_no_origin_secret_means_none():
  assert g.OriginSecrets(SecretSSM(), PREFIX, clock=Clock()).get() == ()
  assert g.OriginSecrets(SecretSSM(fail=True), PREFIX, clock=Clock()).get() == ()


def test_secrets_returns_only_names_with_values():
  ssm = SecretSSM({"session_key": "k", "lastfm_api_secret": "", "other": "x"})
  r = g.Secrets(ssm, PREFIX, ("session_key", "session_key_previous", "lastfm_api_secret"), clock=Clock())
  assert r.get() == {"session_key": "k"}  # missing and empty values are left out
  assert g.Secrets(SecretSSM(fail=True), PREFIX, ("session_key",), clock=Clock()).get() == {}


def test_origin_ok():
  assert g.origin_ok("a", ("x", "a"))
  assert not g.origin_ok("a", ())
  assert not g.origin_ok("", ("",))
  assert not g.origin_ok(None, ("a",))
  assert not g.origin_ok("ab", ("a",))


def test_ssm_down_later_keeps_the_last_good_settings():
  ssm, clock = FakeSSM({"sync_cooldown_seconds": "3600"}), Clock()
  r = reader(ssm, clock)
  r.get()
  per_read = ssm.calls
  ssm.fail = True
  clock.t += g.TTL_S + 1
  s = r.get()
  assert s.sync_cooldown_seconds == 3600 and not s.new_users_paused
  ssm.fail = False
  clock.t += 6  # a failed read retries after 5 s, not a full TTL
  r.get()
  assert ssm.calls == 2 * per_read + 1  # the failed read stopped at its first chunk

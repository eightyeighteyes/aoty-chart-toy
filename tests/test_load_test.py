"""The load test's pure parts (tools/load_test.py, AOTY-26; history and probes AOTY-164)."""

import datetime as dt
import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from common.groups import SLUG_RE
from common.username import USERNAME_RE

TOOL = Path(__file__).resolve().parent.parent / "tools" / "load_test.py"


@pytest.fixture(scope="module")
def lt():
  spec = importlib.util.spec_from_file_location("load_test", TOOL)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def test_the_fake_switch_keeps_every_other_variable(lt):
  env = {"AOTY_ENV": "sandbox", "BASE_PATH": "/x/", "AOTY_METRICS": "none"}
  on = lt.with_fake(env, True)
  # AOTY-171: sandbox writes no metric (tier none); the run sets full, so the fake's FakeLastfmCalls is one.
  assert on == {**env, "LASTFM_FAKE": "1", "AOTY_METRICS": "full"}
  assert lt.with_fake(on, False) == env
  assert lt.with_fake(None, False) == {"AOTY_METRICS": "none"}


def test_restoring_deletes_what_wasnt_there(lt):
  assert lt.restore_plan({"max_queue_for_new": "50"}) == [
    ("new_users_per_ip_hour", None),
    ("max_queue_for_new", "50"),
  ]


def test_usernames_are_load_test_names(lt):
  assert lt.usernames(3) == ["loadtest-0001", "loadtest-0002", "loadtest-0003"]


def test_summary_and_report(lt):
  t = dt.datetime(2026, 11, 23, 12, 0, tzinfo=dt.UTC)
  minutes = {
    t: {"sync_concurrency": 2, "lastfm_calls": 240, "sync_invocations": 3, "sync_duration_ms": 120_000},
    t + dt.timedelta(minutes=1): {"sync_concurrency": 2, "lastfm_calls": 180, "oldest_age_s": 400},
  }
  s = lt.summarize(minutes)
  assert s["peak_sync_concurrency"] == 2 and s["peak_lastfm_per_s"] == 4.0 and s["mean_lastfm_per_s"] == 3.5
  assert s["sync_gb_s"] == 60.0 and s["peak_oldest_message_s"] == 400
  text = lt.report({"environment": "sandbox"}, SimpleNamespace(users=2, rate=1.5),
                   {"loadtest-0001": 202, "loadtest-0002": 202}, [(t, 2)], [(t, "loadtest-0001", "queued", 2)],
                   minutes, t, t + dt.timedelta(minutes=5))  # fmt: skip
  assert "| POST answers | 202: 2 |" in text and "| Peak sync queue depth | 2 |" in text
  assert "| 12:00:00 | loadtest-0001 | queued | 2 |" in text


def test_an_empty_run_still_summarizes(lt):
  assert lt.summarize({})["peak_lastfm_per_s"] == 0


# ---- groups (AOTY-53) ---------------------------------------------------------------------


def test_the_group_plan_uses_names_the_fake_knows_one_group_per_owner(lt):
  plan = lt.group_plan(10, 25)
  assert len(plan) == 10 and len({owner for _, owner, _ in plan}) == 10
  slug, owner, members = plan[0]
  assert (slug, owner) == ("loadtest-g01", "loadtest-owner-01")
  assert len(members) == 25 and members[0] == "loadtest-g01-m01" and members[-1] == "loadtest-g01-m25"
  every = [owner for _, owner, _ in plan] + [m for _, _, ms in plan for m in ms]
  assert all(n.startswith("loadtest-") for n in every)  # common/fakelastfm.py only knows these
  assert all(USERNAME_RE.match(n) for n in every) and all(SLUG_RE.match(s) for s, _, _ in plan)


def test_the_group_summary_shows_coalescing(lt):
  t = dt.datetime(2026, 11, 27, 12, 0, tzinfo=dt.UTC)
  minutes = {t: {"chart_duration_ms": 200_000, "card_duration_ms": 30_000}}
  builds = {"charts_built": "290", "built": "40", "coalesced": "210", "slowest_s": "6.5",
            "biggest": "25"}  # fmt: skip
  s = lt.group_summary({"create": {201: 10}, "add": {201: 250}}, builds, minutes)
  assert (s["group_builds"], s["coalesced"], s["coalesced_pct"], s["member_builds"]) == (40, 210, 84, 250)
  assert (s["slowest_group_s"], s["biggest_group"], s["chart_gb_s"], s["card_gb_s"]) == (6.5, 25, 100.0, 30.0)
  text = lt.group_report(SimpleNamespace(groups=10, members=25), s)
  assert "| Group builds / coalesced | 40 / 210 (84% saved) |" in text
  assert "| Member add answers | 201: 250 |" in text
  assert lt.group_report(SimpleNamespace(groups=0, members=25), s) == ""


def test_the_group_build_query_feeds_the_summary_and_no_alias_hides_its_field(lt, monkeypatch):
  """AOTY-175: Logs Insights drops a column whose alias equals the field it sums, so the row read 0 / 0."""
  seen = []

  def fake_query(log_group, query, started, ended, sleep=None):
    seen.append(query)
    return [{"charts_built": "722", "built": "610", "coalesced": "2", "slowest_s": "3.17", "biggest": "50"}]

  monkeypatch.setattr(lt, "logs_query", fake_query)
  t0 = dt.datetime(2026, 12, 23, 15, 0, tzinfo=dt.UTC)
  row = lt.group_builds({"function_names": {"chart": "chart-fn"}}, t0, t0 + dt.timedelta(minutes=46))
  s = lt.group_summary({}, row, {})
  assert (s["group_builds"], s["coalesced"], s["coalesced_pct"], s["member_builds"]) == (610, 2, 0, 112)
  aliases = re.findall(r"sum\((\w+)\) as (\w+)", seen[0])
  assert aliases
  assert [a for a in aliases if a[0] == a[1]] == []


def test_a_group_summary_with_no_logs_yet_is_zeros(lt):
  s = lt.group_summary({}, {}, {})
  assert (s["group_builds"], s["coalesced_pct"], s["chart_gb_s"]) == (0, 0, 0)


# ---- the history queue (AOTY-164) ---------------------------------------------------------------


def test_history_users_carry_their_registration_year_and_every_fourth_is_heavy(lt):
  names = lt.history_names(8, 2004)
  assert names[:4] == [
    "loadtest-h2004-0001",
    "loadtest-h2004-0002",
    "loadtest-h2004-0003",
    "loadtest-hx2004-0004",
  ]
  assert sum(n.startswith("loadtest-hx") for n in names) == 2
  assert all(USERNAME_RE.match(n) for n in names) and len(set(names)) == 8


def test_history_groups_are_groups_of_history_users_their_size_counting_the_owner(lt):
  """AOTY-161: the size includes the owner, so 25 is AOTY-164's group (owner + 24 adds; its 25th add was
  the old cap's 409) and 50 a full group now."""
  plan = lt.history_group_plan(2, 2004)
  assert [(s, o) for s, o, _ in plan] == [
    ("loadtest-hg01", "loadtest-owner-h01"),
    ("loadtest-hg02", "loadtest-owner-h02"),
  ]
  members = plan[0][2]
  assert (
    len(members) == 24 and members[0] == "loadtest-h2004-g01-m01" and members[-1] == "loadtest-hx2004-g01-m24"
  )
  full = lt.history_group_plan(1, 2004, 50)[0][2]
  assert len(full) == 49 == lt.grp.MAX_MEMBERS - 1 and full[-1] == "loadtest-h2004-g01-m49"
  assert members[3] == "loadtest-hx2004-g01-m04"  # every fourth heavy, as the users
  every = [o for _, o, _ in plan] + [m for _, _, ms in plan for m in ms]
  assert all(n.startswith("loadtest-") and USERNAME_RE.match(n) for n in every)
  assert all(SLUG_RE.match(s) for s, _, _ in plan)
  assert not set(every) & set(lt.history_names(30, 2004)) and not set(every) & {
    o for _, o, _ in lt.group_plan(10, 25)
  }


def test_probes_are_new_names_each_run(lt):
  a, b = lt.probe_names(3, "12221830"), lt.probe_names(3, "12221915")
  assert a == ["loadtest-p12221830-01", "loadtest-p12221830-02", "loadtest-p12221830-03"]
  assert not set(a) & set(b) and all(USERNAME_RE.match(n) for n in a + b)
  assert not any(n.startswith("loadtest-h") for n in a)  # current-year users: no registration year


def test_a_history_run_raises_the_history_limits_and_puts_them_back(lt):
  plain = SimpleNamespace(history=0, history_groups=0)
  hist = SimpleNamespace(history=20, history_groups=0)
  assert lt.raised(plain) == lt.RAISED
  assert lt.raised(hist) == {
    **lt.RAISED,
    "new_history_per_ip_hour": "100000",
    "max_history_years_per_hour": "100000",
  }
  assert lt.restore_plan({"max_history_years_per_hour": "30"}, lt.raised(hist)) == [
    ("new_users_per_ip_hour", None), ("max_queue_for_new", None),
    ("new_history_per_ip_hour", None), ("max_history_years_per_hour", "30"),
  ]  # fmt: skip


def test_a_probes_times_come_from_its_polls(lt):
  samples = [
    (10, {"stage": "queued"}),
    (40, {"stage": "queued"}),
    (70, {"stage": "reading", "finished_at": None}),
    (100, {"stage": "building", "finished_at": 1}),
    (130, {"stage": "idle", "finished_at": 1, "chart_built_at": 2}),
  ]
  assert lt.probe_times(0, samples) == {"started_s": 70, "finished_s": 100, "charted_s": 130}
  assert lt.probe_times(0, samples[:2]) == {"started_s": None, "finished_s": None, "charted_s": None}
  assert lt.probe_times(0, [(5, {"error": "busy"})])["started_s"] is None  # a refusal never started


def test_probe_summary_and_the_verdict_against_the_baseline(lt):
  times = [{"charted_s": s} for s in (60, 90, 120)] + [{"charted_s": None}]
  s = lt.probe_summary(times)
  assert s == {"probes": 4, "charted": 3, "p50_s": 90, "max_s": 120}
  base = {"probes": 5, "charted": 5, "p50_s": 80, "max_s": 100}
  # The run's slowest probe within the baseline's slowest x 1.25 + 30 s (155 s here).
  every = {**s, "probes": 3}
  assert lt.probe_verdict(base, every)[0] is True
  assert lt.probe_verdict(base, {**every, "max_s": 156})[0] is False
  assert lt.probe_verdict(base, s)[0] is False  # a probe never charted
  assert lt.probe_verdict(None, s)[0] is None  # no baseline yet: no verdict


def test_the_history_report(lt):
  t = dt.datetime(2026, 12, 22, 12, 0, tzinfo=dt.UTC)
  args = SimpleNamespace(
    history=20, since=2004, history_groups=1, history_members=50, probe=2, baseline=False
  )
  probes = {"loadtest-p1-01": {"started_s": 30, "finished_s": 60, "charted_s": 90},
            "loadtest-p1-02": {"started_s": None, "finished_s": None, "charted_s": None}}  # fmt: skip
  base = {"probes": 2, "charted": 2, "p50_s": 80, "max_s": 100}
  answers = {"history": 12, "add": {201: 49}}
  lt.record_visit(
    answers, 200, {"queued": 31, "members": {"queued": 31, "deferred": 19}, "creating": False}, 20.04
  )
  groups = lt.group_summary(answers, {"built": "3", "coalesced": "47", "slowest_s": "9.5",
                                      "biggest": "50"}, {})  # fmt: skip
  depths = [(t, 3, 1150), (t + dt.timedelta(minutes=40), 0, 0)]
  memory = {"max_mb": "612.4", "size_mb": "1769"}
  text = lt.history_report(args, depths, probes, base, answers, groups, memory)
  assert "20 history users and 1 groups of 50 since 2004" in text
  assert "| Peak history queue depth | 1150 |" in text and "| History queue drained after | 40 min |" in text
  assert "| deferred: 19, queued: 31 |" in text and "| History group visits | 200: 1 |" in text
  # AOTY-174: the visit's seconds, and the verdict on queued == members (the owner counts)
  assert "| Visit seconds (api limit 30 s) | 20.0 |" in text
  assert "| Visit verdict | FAIL: queued 31 of 50, slowest visit 20.0 s (" in text
  assert "| History group adds | 201: 49 |" in text and "| Slowest group build | 9.5 s (50 members) |" in text
  assert "| Group builds / coalesced | 3 / 47 (94% saved) |" in text
  assert "| Chart Lambda max memory | 612 of 1769 MB (35%) |" in text
  assert "| loadtest-p1-01 | 30 | 60 | 90 |" in text and "| loadtest-p1-02 | - | - | - |" in text
  assert "baseline" in text and "FAIL" in text  # one probe never charted
  assert "| 12:00:00 | 3 | 1150 |" in text
  # Without history groups (a plain history run) the group rows are left out.
  plain = lt.history_report(args, depths[:1], probes, base, {"history": 12})
  assert "Slowest group build" not in plain and "| History queue drained after | not in the watch |" in plain


def test_the_memory_cell_and_the_drain_tolerate_missing_numbers(lt):
  assert lt.memory_cell({}) == lt.memory_cell(None) == "-"
  assert lt.memory_cell({"max_mb": "100", "size_mb": "0"}) == "100 MB"
  assert lt.drained_after([]) == "-"
  t = dt.datetime(2026, 12, 22, 12, 0, tzinfo=dt.UTC)
  assert lt.drained_after([(t, 0, None)]) == "-"  # no history queue (before AOTY-164's apply)


def test_visit_members_are_summed_over_visits(lt):
  answers = {}
  lt.add_visit_members(answers, {"members": {"queued": 2, "deferred": 1}})
  lt.add_visit_members(answers, {"members": {"queued": 1, "history_limit": 1}})
  lt.add_visit_members(answers, {"queued": 0, "reason": "cooldown"})  # a refused visit has no tally
  lt.add_visit_members(answers, None)
  assert answers == {"visit_members": {"queued": 3, "deferred": 1, "history_limit": 1}}


def test_a_visit_that_timed_out_is_a_result_not_a_crash(lt, monkeypatch):
  """AOTY-174: a client timeout used to raise out of http() and lose the run. It answers TIMEOUT, the
  visit is recorded with no tally, and the report still sorts its mixed status codes."""
  import urllib.error

  def timed_out(req, timeout):
    raise urllib.error.URLError(TimeoutError("timed out"))

  monkeypatch.setattr(lt.urllib.request, "urlopen", timed_out)
  assert lt.http("POST", "https://x.invalid/api/groups/g/sync", b"{}") == (lt.TIMEOUT, {})

  def socket_timeout(req, timeout):
    raise TimeoutError("The read operation timed out")

  monkeypatch.setattr(lt.urllib.request, "urlopen", socket_timeout)
  assert lt.http("POST", "https://x.invalid/api/groups/g/sync", b"{}") == (lt.TIMEOUT, {})

  def refused(req, timeout):
    raise urllib.error.URLError(ConnectionRefusedError())

  monkeypatch.setattr(lt.urllib.request, "urlopen", refused)
  with pytest.raises(urllib.error.URLError):  # anything else still stops the run
    lt.http("GET", "https://x.invalid/")

  answers = {}
  lt.record_visit(answers, lt.TIMEOUT, {}, 30.01)
  lt.record_visit(answers, 504, {"message": "Service Unavailable"}, 30.0)
  assert answers["group_visits"] == {lt.TIMEOUT: 1, 504: 1}
  assert answers["visit_members"] == {"no tally": 2} and answers["visit_seconds"] == [30.0, 30.0]
  args = SimpleNamespace(
    history=20, since=2004, history_groups=1, history_members=50, probe=0, baseline=False
  )
  text = lt.history_report(args, [], {}, None, answers)
  assert "| History group visits | 504: 1, timeout: 1 |" in text and "no tally: 2" in text
  assert "| Visit verdict | FAIL: queued 0 of 50, slowest visit 30.0 s" in text


def test_the_visit_verdict(lt):
  """queued == members governs (a missing tally can't pass); then pass <= 20 s, marginal to 25, fail at 25."""
  args = SimpleNamespace(history_groups=1, history_members=50)

  def verdict(members, seconds):
    return lt.visit_verdict(args, {"visit_members": members, "visit_seconds": [seconds]})

  assert verdict({"queued": 50}, 9.8)[0] is True and verdict({"queued": 50}, 20.0)[0] is True
  assert verdict({"queued": 50}, 22.0) == (None, verdict({"queued": 50}, 22.0)[1])
  assert verdict({"queued": 50}, 22.0)[1].startswith("MARGINAL (re-run once): queued 50 of 50")
  assert verdict({"queued": 50}, 25.0)[0] is False
  assert verdict({"queued": 25, "deferred": 25}, 19.0)[0] is False
  assert verdict({"queued": 50, "no tally": 1}, 5.0)[0] is False
  assert lt.visit_verdict(args, {})[0] is False  # no visit at all


def test_the_visited_window_at_the_end(lt):
  """AOTY-174's end-to-end check: the group's 2004/all fills (waiting 0) without a second visit."""
  done = {"ready": 50, "waiting": 0, "unavailable": 0, "total": 50, "complete": [{"year": 2004, "all": True}]}
  assert lt.window_cell(2004, done) == "ready 50, waiting 0, unavailable 0 of 50; chart complete"
  part = {
    "ready": 30,
    "waiting": 20,
    "unavailable": 0,
    "total": 50,
    "complete": [{"year": 2004, "all": False}],
  }
  assert lt.window_cell(2004, part).endswith("waiting 20, unavailable 0 of 50; chart not complete")
  assert lt.window_cell(2004, {"error": 503}) == "no answer (503)"
  args = SimpleNamespace(
    history=20, since=2004, history_groups=1, history_members=50, probe=0, baseline=False
  )
  text = lt.history_report(args, [], {}, None, {"window_end": {"loadtest-hg01": done}})
  assert "| loadtest-hg01 2004/all at the end (pass: waiting 0) | ready 50, waiting 0" in text


def test_the_flags(lt):
  assert lt.parse_args([]).users == 300  # as before
  a = lt.parse_args(["--history", "20", "--since", "2004", "--history-groups", "1", "--probe", "5"])
  assert (a.users, a.history, a.since, a.history_groups, a.probe, a.baseline) == (0, 20, 2004, 1, 5, False)
  b = lt.parse_args(["--baseline"])
  assert b.baseline and b.probe == 5 and b.users == 0
  # AOTY-161: up to the cap, so --members 50 ends with the deployed cap's 409
  assert lt.parse_args(["--users", "0", "--groups", "10", "--members", "50"]).members == 50
  assert lt.parse_args([]).history_members == 25  # AOTY-164's group, for comparable numbers
  for bad in (
    ["--history", "3"],
    ["--baseline", "--history", "3", "--since", "2004"],
    ["--since", "1999", "--history", "1"],
    ["--groups", "1", "--members", "51"],
    ["--history", "1", "--since", "2004", "--history-groups", "1", "--history-members", "51"],
    ["--history", "1", "--since", "2004", "--history-groups", "1", "--history-members", "1"],
  ):
    with pytest.raises(SystemExit):
      lt.parse_args(bad)


def test_a_control_baseline_has_plain_users_ahead_of_its_probes(lt):
  """The history run's backlog also queues one current-year sync per history user and group member,
  and the probes wait behind them. The yardstick needs the same plain syncs ahead, with no history."""
  c = lt.parse_args(["--baseline", "--users", "45"])
  assert (c.baseline, c.users, c.probe) == (True, 45, 5)
  assert lt.parse_args(["--baseline"]).users == 0  # the old probes-alone yardstick still works
  assert (
    lt.control_users(lt.parse_args(["--history", "20", "--since", "2004", "--history-groups", "1"])) == 45
  )
  assert lt.control_users(lt.parse_args(["--history", "10", "--since", "2004"])) == 10
  # AOTY-161: a 50-member group (owner included) is 50 current-year syncs, so its yardstick is 70
  fifty = lt.parse_args(
    ["--history", "20", "--since", "2004", "--history-groups", "1", "--history-members", "50"]
  )
  assert lt.control_users(fifty) == 70
  args = SimpleNamespace(history=0, since=None, history_groups=0, probe=2, baseline=True, users=45)
  probes = {"p1": {"charted_s": 90, "started_s": 60, "finished_s": 80}}
  text = lt.history_report(args, [], probes, None, {})
  assert "45 plain users" in text


def test_tally_counts_answers_by_status_from_an_empty_dict(lt):
  """The first history POST crashed the live run: `answers.setdefault(k, {})[code] = answers[k].get(...)`
  reads answers[k] before setdefault makes it. Every kind starts empty in a real run."""
  answers = {}
  for kind, code in [
    ("history", 200),
    ("history", 200),
    ("history", 429),
    ("group_visits", 200),
    ("create", 201),
  ]:
    lt.tally(answers, kind, code)
  assert answers == {"history": {200: 2, 429: 1}, "group_visits": {200: 1}, "create": {201: 1}}

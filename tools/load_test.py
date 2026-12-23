"""AOTY-26 load test: synthetic new users against sandbox with Last.fm faked.

  .venv/bin/python tools/load_test.py --users 300            # about 15 min with the default rates
  .venv/bin/python tools/load_test.py --users 20 --watch 5   # a quick dry run
  .venv/bin/python tools/load_test.py --users 0 --groups 10 --members 50   # groups (AOTY-53, AOTY-161)
  .venv/bin/python scripts/sandbox_reset.py --yes --keep-albums   # afterwards

What it checks: the queue grows while sync concurrency, Last.fm's request rate and spend stay flat.

  1. Refuses anything that isn't sandbox (scripts/sandbox_reset.guard: names, account, region).
  2. Turns the fake on: LASTFM_FAKE=1 on sandbox's api, sync, chart and mb functions
     (common/fakelastfm.py, which only answers in sandbox) with AOTY_METRICS=full (sandbox writes no
     metric otherwise, AOTY-171), and raises the per-IP and new-user
     queue limits in SSM, since every POST comes from this one machine.
  3. POSTs sync for loadtest-0001.. at --rate per second (under the POST route's throttle) and
     polls a few users' status, recording their place in line.
  4. Samples the sync queue's depth every 30 s until it drains or --watch minutes pass.
  5. Reads CloudWatch per minute: sync ConcurrentExecutions (max), FakeLastfmCalls (the fake's EMF
     count, all functions), sync invocations and duration, chart throttles, the oldest message's
     age. Writes data/load_test/run-<ts>/report.md.
  6. Always (in `finally`) removes LASTFM_FAKE, sets AOTY_METRICS back to none and puts the SSM
     values back as they were.

With --groups (AOTY-53), after the users: synthetic owners loadtest-owner-NN each create one group
loadtest-gNN and add --members members loadtest-gNN-mMM, at --rate requests per second (the owner is
member one, so --members 50 makes a full group of 50 and its last add answers 409 full). The owners
are signed in with cookies minted here from sandbox's own session_key (read from SSM with the same
admin credentials and sandbox guard), so no deployed code has a fake sign-in. The report adds the
group answers, and from the chart builder's EMF fields (Logs Insights) its builds of groups against
the ones coalesced (AOTY-55), the slowest and biggest group build, the chart and card GB-s, and the
chart Lambda's peak memory (its REPORT lines, AOTY-161).

History and probes (AOTY-164): does a past-years backlog slow a new current-year user down?

  .venv/bin/python tools/load_test.py --baseline --users 45      # 5 probes behind 45 plain users: the yardstick
  .venv/bin/python tools/load_test.py --history 20 --since 2004 --history-groups 1 --probe 5
  # a 50-member group (AOTY-161): its own yardstick, 20 + 50
  .venv/bin/python tools/load_test.py --baseline --users 70
  .venv/bin/python tools/load_test.py --history 20 --since 2004 --history-groups 1 --history-members 50 --probe 5

The yardstick's --users matches the history run's current-year syncs (20 + --history-members per group,
control_users), because each history user and group member also queues one, and the probes wait behind
them. Without them the yardstick is the probes alone (--baseline), which a history run can't be fairly
measured against.

  --history N --since YEAR  N new users loadtest-h<YEAR>-NNNN (every fourth heavy, loadtest-hx...: its
                            years hit Last.fm's row cap and split) each ask for YEAR since release, which
                            queues YEAR..now, the past years on the history queue
  --history-groups G        G groups of such members, then one visit each to YEAR since release
                            (members x the years: 575 messages from 2004 at 25, 1,150 at 50)
  --history-members M       a history group's size, owner included (default 25, AOTY-164's; up to 50).
                            The report adds the visit's members tally (queued, deferred, ...), its
                            seconds and a verdict (AOTY-174: queued == members, <= 20 s; a timeout is
                            recorded, not fatal), the group builds, the slowest one, the chart Lambda's
                            peak memory and when the history queue drained
  --probe P                 P new current-year users, posted --probe-delay s after the backlog, polled
                            until each has its first chart
  --baseline                probes alone, saved to data/load_test/baseline.json for later runs
The report adds both queues' depths, each probe's queued/synced/charted seconds, and a verdict against
the baseline: the run's slowest probe within the baseline's slowest x 1.25 + 30 s. The fake gives
history users a registration year (common/fakelastfm.py). A history run also raises AOTY-163's history
limits in SSM, and puts them back like the others.

Needs admin credentials (aws CLI) and an initialised infra/envs/sandbox. Run nothing else
against sandbox meanwhile: the mb lane looks up the fake's 30 made-up albums once.
"""

import argparse
import datetime as dt
import json
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "lambdas"))

from common import groups as grp  # noqa: E402
from common import session  # noqa: E402
from scripts import sandbox_reset as sb  # noqa: E402

FAKED = ("api", "sync", "chart", "mb")
RAISED = {"new_users_per_ip_hour": "100000", "max_queue_for_new": "100000"}
# AOTY-163's history limits, raised for a history run (every POST comes from this one machine).
HISTORY_RAISED = {"new_history_per_ip_hour": "100000", "max_history_years_per_hour": "100000"}
SAMPLE_S = 30
PROBE_POLL_S = 10
FIRST_LASTFM_YEAR = 2002  # Last.fm's first; the fake registers history users in --since
VERDICT_FACTOR, VERDICT_SLACK_S = 1.25, 30
BASELINE = REPO / "data" / "load_test" / "baseline.json"
MEMORY_GB = {"sync": 0.5, "chart": 0.5, "card": 1.0}  # infra/modules/stack/functions.tf
LOGS_WAIT_S = 120
HTTP_TIMEOUT_S = 30  # API Gateway's own limit
TIMEOUT = "timeout"  # http()'s status for a request that got no answer in HTTP_TIMEOUT_S
# A group visit's seconds (AOTY-174): its budget is the api's GROUP_VISIT_BUDGET_S (20 s); past 25 s the
# tail and a cold start are eating into API Gateway's 30 s. Between the two: marginal, re-run once.
VISIT_PASS_S, VISIT_FAIL_S = 20, 25


# ---- pure parts (tests/test_load_test.py) -------------------------------------------------


def with_fake(variables, on):
  """A function's environment variables with LASTFM_FAKE set or removed, and the metric tier
  (AOTY-171) full for the run, so the fake's FakeLastfmCalls is a metric; afterwards back to none,
  sandbox's tier (its `alarms`), which Terraform sets anyway at the next apply."""
  out = {k: v for k, v in (variables or {}).items() if k != "LASTFM_FAKE"}
  out["AOTY_METRICS"] = "full" if on else "none"
  if on:
    out["LASTFM_FAKE"] = "1"
  return out


def usernames(n, prefix="loadtest-"):
  return [f"{prefix}{i:04d}" for i in range(1, n + 1)]


def group_plan(groups, members):
  """[(slug, owner, [members])] for the synthetic groups (AOTY-53): names the fake Last.fm knows
  (loadtest-*), each owner with one group, so no per-owner limit is touched."""
  return [(f"loadtest-g{g:02d}", f"loadtest-owner-{g:02d}", [f"loadtest-g{g:02d}-m{m:02d}" for m in range(1, members + 1)])
          for g in range(1, groups + 1)]  # fmt: skip


def group_summary(answers, builds, minutes):
  """Headline group numbers. answers: {"create": {status: n}, "add": {status: n}}; builds: the
  chart log query's one row of sums ({} if none); minutes as summarize's."""
  def col(name):
    return sum(row.get(name) or 0 for row in minutes.values())

  built, coalesced = int(builds.get("built") or 0), int(builds.get("coalesced") or 0)
  return {
    "creates": answers.get("create", {}),
    "adds": answers.get("add", {}),
    "group_builds": built,
    "coalesced": coalesced,
    # Of the group builds members' syncs asked for, the share that coalescing saved.
    "coalesced_pct": round(100 * coalesced / (built + coalesced)) if built + coalesced else 0,
    "member_builds": max(0, int(builds.get("charts_built") or 0) - built),
    "slowest_group_s": float(builds.get("slowest_s") or 0),
    "biggest_group": int(builds.get("biggest") or 0),
    "chart_gb_s": round(col("chart_duration_ms") / 1000 * MEMORY_GB["chart"], 1),
    "card_gb_s": round(col("card_duration_ms") / 1000 * MEMORY_GB["card"], 1),
  }


def memory_cell(memory):
  """The chart Lambda's peak memory against its size, from chart_memory's row (AOTY-161)."""
  try:
    used, size = float(memory["max_mb"]), float(memory["size_mb"])
  except (KeyError, TypeError, ValueError):
    return "-"
  return f"{used:.0f} of {size:.0f} MB ({100 * used / size:.0f}%)" if size else f"{used:.0f} MB"


def group_report(args, summary, memory=None):
  """The report's groups section (AOTY-53), or "" for a run without groups. --members counts the adds
  (the owner is member one), so --members MAX_MEMBERS ends with one 409 full: the deployed cap."""
  if not args.groups:
    return ""
  fmt = lambda d: ", ".join(f"{k}: {v}" for k, v in sorted(d.items(), key=lambda kv: str(kv[0]))) or "none"  # noqa: E731
  s = summary
  return "\n".join([
    "## Groups",
    "",
    f"{args.groups} groups, one owner each adding {args.members} members.",
    "",
    "| | |",
    "|---|---|",
    f"| Create answers | {fmt(s['creates'])} |",
    f"| Member add answers | {fmt(s['adds'])} |",
    f"| Member chart builds | {s['member_builds']} |",
    f"| Group builds / coalesced | {s['group_builds']} / {s['coalesced']} ({s['coalesced_pct']}% saved) |",
    f"| Slowest group build | {s['slowest_group_s']} s ({s['biggest_group']} members) |",
    f"| Chart builder, card GB-s | {s['chart_gb_s']}, {s['card_gb_s']} |",
    f"| Chart Lambda max memory | {memory_cell(memory)} |",
    "",
  ])


def add_visit_members(answers, body):
  """Sum a group visit's members tally (queued, deferred, history_limit, ...: AOTY-161's criterion-3
  number is `deferred`) into answers["visit_members"]."""
  for word, n in ((body or {}).get("members") or {}).items():
    by_word = answers.setdefault("visit_members", {})
    by_word[word] = by_word.get(word, 0) + (n if isinstance(n, int) else 0)


def record_visit(answers, code, body, seconds):
  """One history group visit (AOTY-174): its status (TIMEOUT when nothing came back), its members tally,
  and its seconds. A visit with no tally (a timeout, a 504, a refusal) is counted as "no tally", so the
  Visit members row never reads as a clean run."""
  tally(answers, "group_visits", code)
  add_visit_members(answers, body)
  if not (body or {}).get("members"):
    by_word = answers.setdefault("visit_members", {})
    by_word["no tally"] = by_word.get("no tally", 0) + 1
  answers.setdefault("visit_seconds", []).append(round(seconds, 1))


def window_cell(since, status):
  """A history group's visited window at the end of the watch, from GET groups/<slug>?year=&all=1
  (AOTY-174's end-to-end check): its ready / waiting / unavailable members, and whether its chart is built
  with nobody waiting (the window in `complete`)."""
  if not status or "error" in status:
    return f"no answer ({(status or {}).get('error', '-')})"
  built = any(w.get("year") == since and w.get("all") for w in status.get("complete") or [])
  return (f"ready {status.get('ready')}, waiting {status.get('waiting')}, unavailable "
          f"{status.get('unavailable')} of {status.get('total')}; chart {'complete' if built else 'not complete'}")  # fmt: skip


def visit_verdict(args, answers):
  """(ok, words) for the history groups' visits (AOTY-174): every member queued in one visit (queued ==
  members x groups; the owner counts) and the slowest visit within VISIT_PASS_S. ok is None while it's
  marginal (VISIT_PASS_S < s < VISIT_FAIL_S: re-run once). One visit is one sample, and its seconds include
  any cold start (inside API Gateway's 30 s, outside the visit's budget)."""
  expected = args.history_members * args.history_groups
  members, seconds = answers.get("visit_members", {}), answers.get("visit_seconds", [])
  queued, slowest = members.get("queued", 0), max(seconds, default=None)
  timing = "no visit" if slowest is None else f"slowest visit {slowest} s"
  rule = f"pass <= {VISIT_PASS_S} s, marginal to {VISIT_FAIL_S} s, fail at {VISIT_FAIL_S} s; one visit, one sample"
  if queued != expected or members.get("no tally") or slowest is None or slowest >= VISIT_FAIL_S:
    ok, word = False, "FAIL"
  elif slowest > VISIT_PASS_S:
    ok, word = None, "MARGINAL (re-run once)"
  else:
    ok, word = True, "PASS"
  return ok, f"{word}: queued {queued} of {expected}, {timing} ({rule})"


def _history_name(since, tail, i):
  """A history user's name: every fourth heavy (loadtest-hx...), as common/fakelastfm reads it."""
  return f"loadtest-h{'x' if i % 4 == 0 else ''}{since}-{tail}"


def history_names(n, since):
  """N new users registered in since (AOTY-164)."""
  return [_history_name(since, f"{i:04d}", i) for i in range(1, n + 1)]


def history_group_plan(groups, since, size=25):
  """[(slug, owner, [members])] for the history groups: groups of history users, with names no other
  part of the test uses. size (--history-members, AOTY-161) counts the owner, who is member one, so each
  owner adds size - 1 names: 25 is AOTY-164's group exactly (owner + 24; its 25th add was the old cap's
  409), 50 a full group now. The deployed cap's 409 is the groups run's (--members MAX_MEMBERS)."""
  return [(f"loadtest-hg{g:02d}", f"loadtest-owner-h{g:02d}",
           [_history_name(since, f"g{g:02d}-m{m:02d}", m) for m in range(1, size)])
          for g in range(1, groups + 1)]  # fmt: skip


def probe_names(n, tag):
  """N new current-year users, new each run (tag: the run's start, %m%d%H%M): a probe must be a new
  user, or the cooldown and its old chart would hide the wait."""
  return [f"loadtest-p{tag}-{i:02d}" for i in range(1, n + 1)]


def raised(args):
  """The SSM values the run raises: the history limits too when it posts history."""
  return {**RAISED, **(HISTORY_RAISED if args.history or args.history_groups else {})}


def probe_times(posted_at, samples):
  """Seconds from a probe's POST to its sync starting (stage past queued), finishing and its first
  chart, from its status polls [(time, status)]. None where it never got there."""
  out = {"started_s": None, "finished_s": None, "charted_s": None}
  for t, s in samples:
    if "stage" not in s:  # a refusal or an error answer
      continue
    if out["started_s"] is None and s["stage"] != "queued":
      out["started_s"] = round(t - posted_at)
    if out["finished_s"] is None and s.get("finished_at"):
      out["finished_s"] = round(t - posted_at)
    if out["charted_s"] is None and s.get("chart_built_at"):
      out["charted_s"] = round(t - posted_at)
  return out


def probe_summary(times):
  """{probes, charted, p50_s, max_s} of the probes' seconds to their first chart."""
  charted = sorted(t["charted_s"] for t in times if t.get("charted_s") is not None)
  return {
    "probes": len(times),
    "charted": len(charted),
    "p50_s": statistics.median_low(charted) if charted else None,
    "max_s": charted[-1] if charted else None,
  }


def probe_verdict(baseline, run):
  """(ok, words): every probe charted, and the slowest within the baseline's slowest x VERDICT_FACTOR
  + VERDICT_SLACK_S. ok is None with no baseline. A rule of thumb for the report: the user judges."""
  if not baseline or baseline.get("max_s") is None:
    return None, "no baseline: run --baseline first"
  limit = round(baseline["max_s"] * VERDICT_FACTOR + VERDICT_SLACK_S)
  if run["charted"] < run["probes"] or run["max_s"] is None:
    return False, f"FAIL: {run['probes'] - run['charted']} of {run['probes']} probes never charted (baseline max {baseline['max_s']} s)"
  ok = run["max_s"] <= limit
  return ok, (f"{'PASS' if ok else 'FAIL'}: slowest probe {run['max_s']} s against {limit} s "
              f"(baseline max {baseline['max_s']} s x {VERDICT_FACTOR} + {VERDICT_SLACK_S} s)")  # fmt: skip


def control_users(args):
  """How many plain current-year users a control baseline needs to match a history run's sync queue:
  each history user and each history-group member also queues one current-year sync, the owner included
  (a new loadtest name: create queues their sync). --history-members is the group's size, owner included
  (AOTY-161), so 20 users and one group of 25 is 45 (AOTY-164's), of 50 is 70."""
  return args.history + args.history_members * args.history_groups


def drained_after(depths):
  """Minutes from the first sample to the history queue's first empty sample after it held messages, or
  "not in the watch" (AOTY-161: criterion 3 asks that it drains)."""
  start, seen = (depths[0][0] if depths else None), False
  for t, _, h in depths:
    seen = seen or bool(h)
    if seen and h == 0:
      return f"{(t - start).total_seconds() / 60:.0f} min"
  return "not in the watch" if seen else "-"


def history_report(args, depths, probes, baseline, answers, groups=None, memory=None):
  """The report's history section (AOTY-164). depths: [(time, main depth, history depth)]; probes:
  {name: probe_times}; baseline: probe_summary of a --baseline run, or None; answers: {"history": {code:
  n}, "group_visits": {code: n}, "visit_members": {word: n}}. groups: group_summary for the history
  groups' builds, and memory chart_memory's row (AOTY-161), when the run had history groups."""
  def fmt(v):
    if not isinstance(v, dict):
      return str(v)
    return ", ".join(f"{k}: {n}" for k, n in sorted(v.items(), key=lambda kv: str(kv[0]))) or "none"

  def cell(v):
    return "-" if v is None else str(v)

  s = probe_summary(list(probes.values()))
  ok, words = probe_verdict(baseline, s) if not args.baseline else (None, "this is the baseline")
  visit_seconds = ", ".join(str(x) for x in answers.get("visit_seconds", [])) or "-"
  lines = [
    "## History and probes",
    "",
    ((f"Baseline: {args.probe} probes behind {args.users} plain users, no history." if args.users else
      f"Baseline: {args.probe} probes, no backlog.") if args.baseline else
     f"{args.history} history users and {args.history_groups} groups of {args.history_members} since "
     f"{args.since}; {args.probe} probes."),  # fmt: skip
    "",
    "| | |",
    "|---|---|",
    f"| History POST answers | {fmt(answers.get('history', {}))} |",
    f"| History group visits | {fmt(answers.get('group_visits', {}))} |",
    f"| Visit members (deferred = past the visit's budget; no tally = a timeout, 5xx or refusal) "
    f"| {fmt(answers.get('visit_members', {}))} |",
    f"| Visit seconds (api limit 30 s) | {visit_seconds} |",
  ]
  if args.history_groups and not args.baseline:
    lines.append(f"| Visit verdict | {visit_verdict(args, answers)[1]} |")
    lines += [f"| {slug} {args.since}/all at the end (pass: waiting 0) | {window_cell(args.since, g)} |"
              for slug, g in sorted(answers.get("window_end", {}).items())]  # fmt: skip
  if groups is not None:
    g = groups
    lines += [
      f"| History group adds | {fmt(g['adds'])} |",
      f"| Group builds / coalesced | {g['group_builds']} / {g['coalesced']} ({g['coalesced_pct']}% saved) |",
      f"| Slowest group build | {g['slowest_group_s']} s ({g['biggest_group']} members) |",
      f"| Chart Lambda max memory | {memory_cell(memory)} |",
    ]
  lines += [
    f"| Peak sync queue depth | {max((m for _, m, _ in depths), default=0)} |",
    f"| Peak history queue depth | {max((h or 0 for _, _, h in depths), default=0)} |",
    f"| History queue drained after | {drained_after(depths)} |",
    f"| Probes charted | {s['charted']} of {s['probes']} |",
    f"| Probe first chart, p50 / max | {cell(s['p50_s'])} / {cell(s['max_s'])} s |",
    f"| Baseline p50 / max | {cell((baseline or {}).get('p50_s'))} / {cell((baseline or {}).get('max_s'))} s |",
    "",
    f"**Verdict against the baseline:** {words}",
    "",
    "| Probe | Sync started (s) | Sync finished (s) | First chart (s) |",
    "|---|---|---|---|",
  ]
  lines += [f"| {n} | {cell(t['started_s'])} | {cell(t['finished_s'])} | {cell(t['charted_s'])} |"
            for n, t in probes.items()]  # fmt: skip
  lines += ["", "| Time (UTC) | Sync queue | History queue |", "|---|---|---|"]
  lines += [f"| {t:%H:%M:%S} | {m} | {cell(h)} |" for t, m, h in depths]
  return "\n".join(lines) + "\n"


def summarize(minutes):
  """Headline numbers from per-minute rows: {minute: {metric: value}}."""
  def col(name):
    return [row.get(name) or 0 for row in minutes.values()]

  calls = [c for c in col("lastfm_calls") if c]
  return {
    "minutes": len(minutes),
    "peak_sync_concurrency": max(col("sync_concurrency"), default=0),
    "peak_lastfm_per_s": round(max(calls, default=0) / 60, 2),
    "mean_lastfm_per_s": round(sum(calls) / len(calls) / 60, 2) if calls else 0,
    "sync_invocations": sum(col("sync_invocations")),
    "sync_gb_s": round(sum(col("sync_duration_ms")) / 1000 * 0.5, 1),  # 512 MB
    "chart_throttles": sum(col("chart_throttles")),
    "peak_oldest_message_s": max(col("oldest_age_s"), default=0),
  }


def report(stack, args, posts, depths, places, minutes, started, ended):
  s = summarize(minutes)
  codes = {}
  for c in posts.values():
    codes[c] = codes.get(c, 0) + 1
  lines = [
    f"# Load test, {started:%Y-%m-%d %H:%M} UTC",
    "",
    f"{args.users} synthetic users at {args.rate}/s against `{stack['environment']}`, Last.fm faked. "
    f"Ran {(ended - started).seconds // 60} min.",
    "",
    "## Summary",
    "",
    "| | |",
    "|---|---|",
    f"| POST answers | {', '.join(f'{k}: {v}' for k, v in sorted(codes.items(), key=lambda kv: str(kv[0])))} |",
    f"| Peak sync queue depth | {max((d for _, d in depths), default=0)} |",
    f"| Peak sync concurrency | {s['peak_sync_concurrency']} |",
    f"| Last.fm calls/s, peak minute / mean | {s['peak_lastfm_per_s']} / {s['mean_lastfm_per_s']} |",
    f"| Sync invocations, GB-s | {s['sync_invocations']}, {s['sync_gb_s']} |",
    f"| Oldest message, peak | {s['peak_oldest_message_s']} s |",
    f"| Chart builder throttles | {s['chart_throttles']} |",
    "",
    "## Per minute",
    "",
    "| Minute (UTC) | Sync concurrency | Last.fm calls | Sync invocations | Oldest message (s) | Chart throttles |",
    "|---|---|---|---|---|---|",
  ]
  for minute, row in sorted(minutes.items()):
    lines.append(f"| {minute:%H:%M} | {row.get('sync_concurrency', 0)} | {row.get('lastfm_calls', 0)} | "
                 f"{row.get('sync_invocations', 0)} | {row.get('oldest_age_s', 0)} | {row.get('chart_throttles', 0)} |")
  lines += ["", "## Queue depth", "", "| Time (UTC) | Messages |", "|---|---|"]
  lines += [f"| {t:%H:%M:%S} | {d} |" for t, d in depths]
  lines += ["", "## Places in line (sampled users)", "", "| Time (UTC) | User | Stage | Position |", "|---|---|---|---|"]
  lines += [f"| {t:%H:%M:%S} | {u} | {st} | {p if p is not None else ''} |" for t, u, st, p in places]
  return "\n".join(lines) + "\n"


# ---- AWS and HTTP -------------------------------------------------------------------------


def set_fake(stack, on):
  for key in FAKED:
    fn = stack["function_names"][key]
    conf = sb.run_aws(["lambda", "get-function-configuration", "--function-name", fn])
    env = with_fake((conf.get("Environment") or {}).get("Variables"), on)
    sb.run_aws(["lambda", "update-function-configuration", "--function-name", fn,
                "--environment", json.dumps({"Variables": env})])
    sb.run_aws(["lambda", "wait", "function-updated", "--function-name", fn])
    print(f"{fn}: LASTFM_FAKE {'on' if on else 'off'}, AOTY_METRICS {env['AOTY_METRICS']}")


def ssm_name(stack, name):
  return f"/kamp-aoty/{stack['environment']}/{name}"


def read_params(stack, names=RAISED):
  out = sb.run_aws(["ssm", "get-parameters", "--names", *(ssm_name(stack, n) for n in names)])
  return {p["Name"].rsplit("/", 1)[-1]: p["Value"] for p in out.get("Parameters", [])}


def restore_plan(previous, names=RAISED):
  """(name, value or None to delete) per raised parameter, to put things back as they were."""
  return [(name, previous.get(name)) for name in names]


def write_params(stack, pairs):
  for name, value in pairs:
    if value is not None:
      sb.run_aws(["ssm", "put-parameter", "--name", ssm_name(stack, name), "--type", "String",
                  "--value", value, "--overwrite"])
      continue
    try:
      sb.run_aws(["ssm", "delete-parameter", "--name", ssm_name(stack, name)])
    except Exception as e:  # already gone
      print(f"{name}: {e}")


def http(method, url, body=None, cookie=None):
  """(status, body). An API Gateway 5xx (a 504 at its 30 s) is its status like any error; a client-side
  timeout answers (TIMEOUT, {}) rather than ending the run (AOTY-174: a slow group visit is a result)."""
  headers = {"content-type": "application/json", "user-agent": "aoty-load-test/1"}
  if cookie:
    headers["cookie"] = cookie
  req = urllib.request.Request(url, method=method, data=body, headers=headers)
  try:
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
      return r.status, json.loads(r.read() or b"{}")
  except urllib.error.HTTPError as e:
    try:
      return e.code, json.loads(e.read() or b"{}")
    except ValueError:
      return e.code, {}
  except TimeoutError:  # socket.timeout is TimeoutError since 3.10
    return TIMEOUT, {}
  except urllib.error.URLError as e:
    if isinstance(e.reason, TimeoutError):
      return TIMEOUT, {}
    raise


def queue_depth(stack, key="sync"):
  """Messages waiting or in flight on one of the stack's queues; None when it has no such queue (the
  history queue before AOTY-164's apply)."""
  url = stack["queue_urls"].get(key)
  if not url:
    return None
  out = sb.run_aws(["sqs", "get-queue-attributes", "--queue-url", url,
                    "--attribute-names", "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])
  a = out["Attributes"]
  return int(a["ApproximateNumberOfMessages"]) + int(a["ApproximateNumberOfMessagesNotVisible"])


def metrics(stack, started, ended):
  """{minute: {name: value}} from CloudWatch."""
  fns, sync_q = stack["function_names"], stack["queue_urls"]["sync"].rsplit("/", 1)[-1]

  def q(id_, ns, metric, dims, stat):
    return {"Id": id_, "MetricStat": {"Metric": {"Namespace": ns, "MetricName": metric,
            "Dimensions": [{"Name": k, "Value": v} for k, v in dims.items()]}, "Period": 60, "Stat": stat}}

  queries = [
    q("sync_concurrency", "AWS/Lambda", "ConcurrentExecutions", {"FunctionName": fns["sync"]}, "Maximum"),
    q("sync_invocations", "AWS/Lambda", "Invocations", {"FunctionName": fns["sync"]}, "Sum"),
    q("sync_duration_ms", "AWS/Lambda", "Duration", {"FunctionName": fns["sync"]}, "Sum"),
    q("chart_throttles", "AWS/Lambda", "Throttles", {"FunctionName": fns["chart"]}, "Sum"),
    q("oldest_age_s", "AWS/SQS", "ApproximateAgeOfOldestMessage", {"QueueName": sync_q}, "Maximum"),
    q("lastfm_calls", "kamp-aoty", "FakeLastfmCalls", {"Environment": stack["environment"]}, "Sum"),
    q("chart_duration_ms", "AWS/Lambda", "Duration", {"FunctionName": fns["chart"]}, "Sum"),
    q("card_duration_ms", "AWS/Lambda", "Duration", {"FunctionName": fns["card"]}, "Sum"),
  ]
  out = sb.run_aws(["cloudwatch", "get-metric-data", "--metric-data-queries", json.dumps(queries),
                    "--start-time", started.isoformat(), "--end-time", (ended + dt.timedelta(minutes=2)).isoformat()])
  minutes = {}
  for r in out.get("MetricDataResults", []):
    for t, v in zip(r["Timestamps"], r["Values"]):
      minute = dt.datetime.fromisoformat(t).astimezone(dt.UTC).replace(second=0, microsecond=0)
      minutes.setdefault(minute, {})[r["Id"]] = int(v)
  return minutes


def session_cookie(stack, username):
  """A session cookie for username, signed with sandbox's own key: only after sb.guard passed."""
  name = ssm_name(stack, "session_key")
  out = sb.run_aws(["ssm", "get-parameter", "--name", name, "--with-decryption"])
  token = session.new_session(username, out["Parameter"]["Value"], int(time.time()))
  return f"{session.SESSION_COOKIE}={token}"


def tally(answers, kind, code):
  """Count one answer: answers[kind][code] += 1, creating the kind on its first answer. (Not
  `answers.setdefault(k, {})[c] = answers[k].get(c, 0) + 1`: its right side is read first, before
  setdefault has made the kind, and the first history POST crashed the live run.)"""
  by_code = answers.setdefault(kind, {})
  by_code[code] = by_code.get(code, 0) + 1


def run_groups(stack, args, answers, plan=None):
  """Create the synthetic groups (group_plan's, or plan) and add their members, counting answers by
  status."""
  api = f"{stack['api_endpoint']}{stack['base_path']}api/"
  plan = plan if plan is not None else group_plan(args.groups, args.members)
  print(f"creating {len(plan)} groups")
  for slug, owner, members in plan:
    cookie = session_cookie(stack, owner)
    code, _ = http("POST", f"{api}groups", json.dumps({"name": slug.replace("-", " "), "slug": slug}).encode(), cookie)
    tally(answers, "create", code)
    time.sleep(1 / args.rate)
    for m in members:
      code, _ = http("POST", f"{api}groups/{slug}/members", json.dumps({"username": m}).encode(), cookie)
      tally(answers, "add", code)
      time.sleep(1 / args.rate)
    print(f"  {slug}: adds so far {answers['add']}")


def logs_query(log_group, query, started, ended, sleep=time.sleep):
  """One Logs Insights query's rows as [{field: value}]."""
  qid = sb.run_aws(["logs", "start-query", "--log-group-name", log_group, "--query-string", query,
                    "--start-time", str(int(started.timestamp())), "--end-time", str(int(ended.timestamp()) + 300)])["queryId"]
  for _ in range(60):
    out = sb.run_aws(["logs", "get-query-results", "--query-id", qid])
    if out.get("status") in ("Complete", "Failed", "Cancelled", "Timeout"):
      return [{c["field"]: c["value"] for c in row} for row in out.get("results", [])]
    sleep(2)
  return []


def group_builds(stack, started, ended):
  rows = logs_query(
    f"/aws/lambda/{stack['function_names']['chart']}",
    "filter ispresent(ChartsBuilt) | stats sum(ChartsBuilt) as charts_built, sum(groups_built) as built, "
    "sum(groups_coalesced) as coalesced,max(group_seconds_max) as slowest_s, max(group_members_max) as biggest",
    started, ended,
  )  # fmt: skip
  return rows[0] if rows else {}


def chart_memory(stack, started, ended):
  """{max_mb, size_mb} from the chart Lambda's REPORT lines (AOTY-161: criterion 3's memory check)."""
  rows = logs_query(
    f"/aws/lambda/{stack['function_names']['chart']}",
    'filter @type = "REPORT" | stats max(@maxMemoryUsed / 1000 / 1000) as max_mb, '
    "max(@memorySize / 1000 / 1000) as size_mb",
    started, ended,
  )  # fmt: skip
  return rows[0] if rows else {}


# ---- the run ------------------------------------------------------------------------------


def run(args):
  stack = sb.stack_output()
  account = sb.run_aws(["sts", "get-caller-identity"])["Account"]
  sb.guard(stack, account)
  root = f"{stack['api_endpoint']}{stack['base_path']}api/"
  api = f"{root}users/"
  names = usernames(args.users)
  watched = random.Random(26).sample(names, min(5, len(names)))
  posts, depths, places, answers = {}, [], [], {}
  hdepths, probe_samples, probe_posted = [], {}, {}
  history = history_names(args.history, args.since) if args.history else []
  hplan = history_group_plan(args.history_groups, args.since, args.history_members) if args.history_groups else []
  if args.groups or hplan:
    session_cookie(stack, "loadtest-owner-01")  # sign-in set up in sandbox? Fail before changing anything.
  params = raised(args)
  previous = read_params(stack, params)
  started = dt.datetime.now(dt.UTC)
  probes = probe_names(args.probe, f"{started:%m%d%H%M}")
  try:
    write_params(stack, params.items())
    set_fake(stack, True)
    print(f"POSTing {len(names)} users at {args.rate}/s")
    for i, name in enumerate(names):
      posts[name], _ = http("POST", f"{api}{name}/sync", b"{}")
      time.sleep(1 / args.rate)
      if i % 50 == 49:
        print(f"  {i + 1} posted; answers so far {sorted(set(posts.values()), key=str)}")
    if args.groups:
      run_groups(stack, args, answers)
    window = json.dumps({"year": args.since, "all": True}).encode() if args.since else None
    if history:
      print(f"POSTing {len(history)} history users, {args.since} since release")
    for name in history:
      code, _ = http("POST", f"{api}{name}/sync", window)
      tally(answers, "history", code)
      time.sleep(1 / args.rate)
    if hplan:
      run_groups(stack, args, answers, hplan)
      for slug, _, _ in hplan:
        posted = time.monotonic()
        code, body = http("POST", f"{root}groups/{slug}/sync", window)
        record_visit(answers, code, body, time.monotonic() - posted)
        print(f"  {slug}: visit {code} in {answers['visit_seconds'][-1]} s {body}")
    if probes and (history or hplan or (args.baseline and names)):
      print(f"waiting {args.probe_delay:.0f} s for the backlog to build")
      time.sleep(args.probe_delay)
    for name in probes:
      probe_posted[name] = time.time()
      code, s = http("POST", f"{api}{name}/sync", b"{}")
      probe_samples[name] = [(time.time(), s if isinstance(code, int) and code < 400 else {"error": code})]
      time.sleep(1 / args.rate)
    deadline, sampled = time.time() + args.watch * 60, 0.0
    while time.time() < deadline:
      now = dt.datetime.now(dt.UTC)
      for name in probes:
        if not probe_times(probe_posted[name], probe_samples[name])["charted_s"]:
          _, s = http("GET", f"{api}{name}/status")
          probe_samples[name].append((time.time(), s))
      waiting = [n for n in probes if probe_times(probe_posted[n], probe_samples[n])["charted_s"] is None]
      if time.time() - sampled >= SAMPLE_S or not waiting:
        sampled = time.time()
        depth, hdepth = queue_depth(stack), queue_depth(stack, "sync-history")
        depths.append((now, depth))
        hdepths.append((now, depth, hdepth))
        for name in watched:
          code, s = http("GET", f"{api}{name}/status")
          places.append((now, name, s.get("stage", code), (s.get("queue") or {}).get("position")))
        print(f"{now:%H:%M:%S} queue {depth}, history {hdepth}, probes waiting {len(waiting)}")
        if depth == 0 and not hdepth and not waiting:
          break
      time.sleep(PROBE_POLL_S if waiting else SAMPLE_S)
  finally:
    try:
      set_fake(stack, False)
    finally:
      write_params(stack, restore_plan(previous, params))
      print("fake off, SSM restored")
  ended = dt.datetime.now(dt.UTC)
  for slug, _, _ in hplan:  # AOTY-174's end-to-end check: did the visited window fill without a second visit?
    code, g = http("GET", f"{root}groups/{slug}?year={args.since}&all=1")
    answers.setdefault("window_end", {})[slug] = g if code == 200 else {"error": code}
  print("waiting 3 min for CloudWatch's last minutes")
  time.sleep(180)
  out = REPO / "data" / "load_test" / f"run-{started:%Y%m%dT%H%M%S}"
  out.mkdir(parents=True, exist_ok=True)
  minutes = metrics(stack, started, ended)
  text = report(stack, args, posts, depths, places, minutes, started, ended)
  builds = group_builds(stack, started, ended) if args.groups or hplan else {}
  memory = chart_memory(stack, started, ended) if args.groups or hplan else {}
  if args.groups:
    text += "\n" + group_report(args, group_summary(answers, builds, minutes), memory)
  if probes or history or hplan:
    times = {n: probe_times(probe_posted[n], probe_samples[n]) for n in probes}
    baseline = None if args.baseline or not BASELINE.exists() else json.loads(BASELINE.read_text())
    groups = group_summary(answers, builds, minutes) if hplan else None
    text += "\n" + history_report(args, hdepths, times, baseline, answers, groups, memory)
    if args.baseline:
      BASELINE.write_text(json.dumps({**probe_summary(list(times.values())), "users": len(names), "run": out.name}, indent=2) + "\n")
      print(f"wrote {BASELINE}")
  (out / "report.md").write_text(text)
  print(f"wrote {out / 'report.md'}")


def parse_args(argv=None):
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--users", type=int, default=None, help="new users (300 unless a history or probe flag is given)")
  ap.add_argument("--rate", type=float, default=1.5, help="POSTs per second (the POST route allows 2)")
  ap.add_argument("--watch", type=float, default=30, help="minutes to watch the queue drain")
  ap.add_argument("--groups", type=int, default=0, help="synthetic groups to create (AOTY-53)")
  ap.add_argument("--members", type=int, default=25,
                  help=f"members each owner adds, the owner being one already ({grp.MAX_MEMBERS} at most: "
                       "that many ends with one 409 full, the deployed cap)")  # fmt: skip
  ap.add_argument("--history", type=int, default=0, help="history users, each asking for --since since release")
  ap.add_argument("--since", type=int, default=None, help="the history users' registration and release year")
  ap.add_argument("--history-groups", type=int, default=0,
                  help="groups of --history-members history users, each visited once")
  ap.add_argument("--history-members", type=int, default=25,
                  help=f"a history group's size, owner included (AOTY-161; 25, AOTY-164's, to {grp.MAX_MEMBERS})")
  ap.add_argument("--probe", type=int, default=0, help="new current-year users timed to their first chart")
  ap.add_argument("--probe-delay", type=float, default=60, help="seconds between the backlog and the probes")
  ap.add_argument("--baseline", action="store_true", help="probes alone (5 by default), saved as the baseline")
  args = ap.parse_args(argv)
  if not 1 <= args.members <= grp.MAX_MEMBERS or not 0 <= args.groups <= 99:
    ap.error(f"--members is 1-{grp.MAX_MEMBERS} (the group cap) and --groups 0-99")
  if not 2 <= args.history_members <= grp.MAX_MEMBERS:
    ap.error(f"--history-members is 2-{grp.MAX_MEMBERS}: the owner and at least one member")
  if not 0 <= args.history <= 500 or not 0 <= args.history_groups <= 9 or not 0 <= args.probe <= 25:
    ap.error("--history is 0-500, --history-groups 0-9 and --probe 0-25")
  if args.baseline:
    if args.history or args.history_groups or args.groups:
      ap.error("--baseline runs probes, behind --users plain users if given, and no history")
    args.probe = args.probe or 5
  if args.history or args.history_groups:
    if args.since is None or not FIRST_LASTFM_YEAR <= args.since < time.gmtime().tm_year:
      ap.error(f"--history and --history-groups need --since, a past year from {FIRST_LASTFM_YEAR}")
  if args.users is None:
    args.users = 0 if (args.history or args.history_groups or args.probe or args.baseline) else 300
  return args


def main():
  run(parse_args())


if __name__ == "__main__":
  main()

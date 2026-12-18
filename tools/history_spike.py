"""History cost spike (AOTY-115): what do albums of any year cost?

For each .env member, fetches every listening year from their Last.fm registration to now with
range album charts (user.getWeeklyAlbumChart takes any from/to; responses cap near 1,000 rows, so
ranges are halved with sync's own fetch_range), then asks the offline release index about every
album the histories hold, and models the mb lane's hours for what's left.

  .venv/bin/python tools/history_spike.py                              # every member (~20-40 min)
  .venv/bin/python tools/history_spike.py --members 3 --limit-years 2  # quick dry run

MusicBrainz is touched only through the local shards (data/mb_index/dump-*/shards, built by
tools/mb_index_eval.py shards), so this runs beside the deployed lanes. Last.fm calls use .env's key
at 4 req/s (AOTY-11 saw no rate limits there); nothing else should hit Last.fm meanwhile.

Two controls, both reported at the top:
  - Last.fm: for the lightest past year that needed a split, the range-chart total must equal the
    counted scrobbles that carry an album (sync_check's method), so fetch_range's split is exercised.
  - Index: lookup over M0's frozen candidates must give AOTY-20's answer (1,183 trusted and agreeing
    with M0, 0 trusted disagreements). A changed norm would make every lookup miss silently.

"Already known" uses M0's local year cache, a proxy biased toward albums played in late 2026; the
shared table's real overlap is the cross-member numbers.

Output: data/lastfm_spike/history-<ts>/ (git-ignored): report.md, summary.json, calls.csv. Members
are labelled m01.. by total history plays, never by username.
"""

import argparse
import calendar
import csv
import json
import math
import random
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "lambdas"))
sys.path.insert(0, str(REPO / "lambdas" / "sync"))
sys.path.insert(0, str(REPO / "jobs" / "index"))
sys.path.insert(0, str(REPO / "tools"))

import aoty  # noqa: E402  (loads .env: LASTFM_API_KEY, LASTFM_USERS)
import build  # noqa: E402  (jobs/index: shard_loader; sets up its own sys.path)
import prewarm  # noqa: E402
import sync_core  # noqa: E402
from common import lastfm, releaseindex  # noqa: E402
from common.albumkey import norm  # noqa: E402

MIN_INTERVAL = 0.25  # 4 req/s
PROD_INTERVAL = lastfm.MIN_INTERVAL  # the sync worker's pace
HOT_N = sync_core.HOT_N
# The mb lane's cost, in requests (mb_core): a year search per MB_BATCH_SIZE albums plus one per
# miss; a track search per MB_TRACK_BATCH_SIZE plus one per miss. Priced at AOTY-19's parity run,
# the lane's own code: 812 requests (53% 503s) in 17.2 min = 1.27 s per request, 503s included.
YEAR_BATCH, TRACK_BATCH = 20, 10
S_PER_REQUEST = 17.2 * 60 / 812
TRACK_LOOKUP_S = 1.8  # AOTY-13 track-probe: one release search per release group, the upper bound
# release.tar.xz (AOTY-13 release-probe, laptop): 23,001 MB; 5.04M records at 395 records/s on the
# laptop (330 CPU s for 219k). From AWS the download runs ~7.6 MB/s (AOTY-20's dump fetch).
DUMP_MB, DUMP_RECORDS, DUMP_CPU_S_PER_RECORD, AWS_MBPS = 23001, 5_041_598, 330.6 / 219188, 7.6
EXPECT_TRUSTED_AGREE = 1183  # AOTY-20, report_shards.md
SPIKE_DIR = aoty.DATA_DIR / "lastfm_spike"
LASTFM_EPOCH = 1009843200  # 2002-01-01: before any Last.fm account, for back-dated imports


# ---- pure helpers (tested) ------------------------------------------------------------


def year_start(year):
  return calendar.timegm((year, 1, 1, 0, 0, 0))


def listening_years(registered, now):
  """Every UTC calendar year from the registration's to now's, as (year, from, to)."""
  first, last = time.gmtime(registered).tm_year, time.gmtime(now).tm_year
  out = []
  for y in range(first, last + 1):
    out.append((y, max(year_start(y), 0), min(year_start(y + 1), now)))
  return out


def labels(totals):
  """{member: (label, tier)} by total plays, lightest first: m01.., light/medium/heavy terciles."""
  order = sorted(totals, key=lambda m: (totals[m], m))
  n = len(order)
  out = {}
  for i, m in enumerate(order):
    tier = "light" if i < n / 3 else ("medium" if i < 2 * n / 3 else "heavy")
    out[m] = (f"m{i + 1:02d}", tier)
  return out


def marginal(sets):
  """[(new, cumulative)] for each set in order: what each adds to the union before it."""
  seen, out = set(), []
  for s in sets:
    new = len(s - seen)
    seen |= s
    out.append((new, len(seen)))
  return out


def top_keys(plays, n=HOT_N):
  """The n keys with the most plays, ties by key (sync's ranked_keys order)."""
  return {k for k, _ in sorted(plays.items(), key=lambda kv: (-kv[1], kv[0]))[:n]}


def hit_year(hit):
  """The index's year as an int (records carry it as a string), or None."""
  if hit is None or not hit.year:
    return None
  try:
    return int(str(hit.year)[:4])
  except ValueError:
    return None


def classify(hit):
  """'trusted', 'untrusted' or 'miss' for an index answer."""
  if hit is None:
    return "miss"
  return "trusted" if hit.trusted else "untrusted"


def untrusted_reason(hit):
  """Why the trust rule refused a hit: the type, or an edition-stripped title for an Album."""
  return "edition-stripped title" if hit.type == "Album" else f"type {hit.type or 'none'}"


def lane_hours(keys, answers, known=frozenset()):
  """The mb lane's work for keys, skipping ones the albums table already has.

  answers: {key: 'trusted' | 'untrusted' | 'miss'}. Every key the index doesn't answer with trust
  goes to the live year search: batches of YEAR_BATCH, plus one retry per miss (an index miss is
  taken to be a live miss: AOTY-20 found 194 of 1,530 unknown to both and only 11 the other way).
  A track lookup for every key that ends up dated, taken to be the ones with any index hit (the
  untrusted hits all agreed with M0). Tracks are a range: batched with no misses (low), one search
  per album at AOTY-13's 1.8 s (high).
  """
  todo = [k for k in keys if k not in known]
  live = sum(1 for k in todo if answers[k] != "trusted")
  misses = sum(1 for k in todo if answers[k] == "miss")
  dated = sum(1 for k in todo if answers[k] != "miss")
  year_req = math.ceil(live / YEAR_BATCH) + misses
  year_h = year_req * S_PER_REQUEST / 3600
  track_low = math.ceil(dated / TRACK_BATCH) * S_PER_REQUEST / 3600
  track_high = dated * TRACK_LOOKUP_S / 3600
  return {
    "albums": len(todo),
    "year_searches": live,
    "year_requests": year_req,
    "track_lookups": dated,
    "year_hours": year_h,
    "track_hours_low": track_low,
    "track_hours_high": track_high,
  }


def dump_pass_hours():
  """One release.tar.xz pass on AWS: the download plus a single-core parse."""
  return DUMP_MB / AWS_MBPS / 3600 + DUMP_RECORDS * DUMP_CPU_S_PER_RECORD / 3600


def week_calls(year, now):
  """Calls to fetch a year in sync's current store format: one per chart week (no splits)."""
  return len(sync_core.week_ranges(year, now))


# ---- Last.fm ----------------------------------------------------------------------------


def fetch_year(client, user, frm, to):
  """Range-chart rows for [frm, to), split on the cap. Returns (rows, calls, seconds, error)."""
  calls0, t0 = client.calls, time.monotonic()
  try:
    rows = sync_core.fetch_range(lambda f, t: client.weekly_album_chart(user, f, t), frm, to)
    error = ""
  except sync_core.CapError as e:
    rows, error = [], f"cap: {e}"
  return rows, client.calls - calls0, time.monotonic() - t0, error


def scrobbles_with_album(client, user, frm, to):
  """Counted scrobbles in [frm, to) that carry an album name (sync_check's method)."""
  count, page, pages = 0, 1, 1
  while page <= pages:
    tracks, pages = client.recent_tracks(user, frm, page=page, to=to)
    for t in tracks:
      if not t.get("date"):  # the now-playing row
        continue
      album = t.get("album")
      name = album.get("#text") if isinstance(album, dict) else album
      if name:
        count += 1
    page += 1
  return count


def registered(client, user):
  data = client.call("user.getinfo", user=user)
  u = data.get("user") or {}
  reg = u.get("registered") or {}
  ts = reg.get("unixtime") if isinstance(reg, dict) else reg
  return int(ts or 0), int(u.get("playcount") or 0)


# ---- M0's answers ---------------------------------------------------------------------------


def index_control(load_shard, m0):
  """lookup over M0's frozen candidates vs M0's years: (trusted agreeing, trusted disagreeing)."""
  path = aoty.DATA_DIR / "mb_bench" / "candidates.json"
  agree = disagree = 0
  albums = json.loads(path.read_text(encoding="utf-8"))["albums"]
  albums.sort(key=lambda p: releaseindex.shard_of((releaseindex.title_keys(p[1]) or [""])[0]))
  for artist, album in albums:
    hit = releaseindex.lookup(artist, album, load_shard)
    key = f"{norm(artist)}␞{norm(album)}"
    if hit is None or not hit.trusted or key not in m0:
      continue
    if m0[key] is None or m0[key] == hit_year(hit):  # M0 null + index answer counts as a find, as AOTY-20
      agree += m0[key] is not None
    else:
      disagree += 1
  return agree, disagree


def m0_known():
  """M0's year cache as {key: year or None}, keyed like album_key where the two agree."""
  try:
    cache = json.loads((aoty.DATA_DIR / "mb_release_year_cache.json").read_text(encoding="utf-8"))
  except FileNotFoundError:
    return {}
  return {k: (int(v) if v else None) for k, v in cache.items()}


# ---- the run ------------------------------------------------------------------------------


def pct(a, b):
  return f"{100 * a / b:.0f}%" if b else "-"


def table(rows, cols):
  lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
  lines += ["| " + " | ".join(str(r.get(c, "")) for c in cols) + " |" for r in rows]
  return "\n".join(lines)


def find_shards():
  dumps = sorted(p for p in (aoty.DATA_DIR / "mb_index").glob("dump-*") if (p / "shards").is_dir())
  if not dumps:
    raise SystemExit("no shards: run tools/mb_index_eval.py shards first")
  return dumps[-1]


def main(argv=None):
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--members", type=int, default=0, help="only the first N members (0 = all)")
  p.add_argument("--limit-years", type=int, default=0, help="only each member's latest N years")
  p.add_argument("--prewarm-years", default="2015,2020", help="years to size a tag pre-warm for ('' = none)")
  p.add_argument("--prewarm-tag-pages", type=int, default=20, help="tag.getTopAlbums pages of 50")
  p.add_argument("--no-control", action="store_true", help="skip the getRecentTracks control")
  args = p.parse_args(argv)

  users = list(aoty.LASTFM_USERS)
  if args.members:
    users = users[: args.members]
  if not users or not aoty.LASTFM_API_KEY:
    raise SystemExit("set LASTFM_API_KEY and LASTFM_USERS in .env")

  run = SPIKE_DIR / time.strftime("history-%Y%m%d-%H%M%S")
  run.mkdir(parents=True)
  log_lines = []

  def log(msg):
    print(msg, flush=True)
    log_lines.append(msg)

  client = lastfm.Client(aoty.LASTFM_API_KEY, min_interval=MIN_INTERVAL)
  now = int(time.time())
  current = time.gmtime(now).tm_year
  t_start = time.monotonic()

  # 1. histories ------------------------------------------------------------------------
  years_of, meta, info, call_rows, skipped = {}, {}, {}, [], 0
  for n, user in enumerate(users, 1):
    tag = f"member {n}/{len(users)}"
    try:
      reg, playcount = registered(client, user)
    except lastfm.LastfmError as e:
      log(f"{tag}: skipped (Last.fm {e.code})")
      skipped += 1
      continue
    years = listening_years(reg or year_start(current), now)
    if args.limit_years:
      years = years[-args.limit_years :]
    per_year, total_calls, total_s = {}, 0, 0.0
    # Back-dated imports can sit before the registration year (AOTY-18): one probe range.
    before = {"plays": 0, "albums": 0, "calls": 0}
    first_from = years[0][1] if years else year_start(current)
    if first_from > LASTFM_EPOCH and not args.limit_years:  # a trimmed dry run would probe whole decades
      try:
        rows, calls, secs, error = fetch_year(client, user, LASTFM_EPOCH, first_from)
        plays, m = sync_core.chart_plays(rows)
        before = {"plays": sum(plays.values()), "albums": len(plays), "calls": calls, "error": error}
        total_calls += calls
        total_s += secs
      except lastfm.LastfmError as e:
        before["error"] = f"Last.fm {e.code}"
    for y, frm, to in years:
      try:
        rows, calls, secs, error = fetch_year(client, user, frm, to)
      except lastfm.LastfmError as e:
        rows, calls, secs, error = [], 0, 0.0, f"Last.fm {e.code}"
      plays, m = sync_core.chart_plays(rows)
      for k, v in m.items():
        meta.setdefault(k, v)
      per_year[y] = {
        "plays": plays,
        "raw_total": sum(int(r.get("playcount") or 0) for r in rows),
        "rows": len(rows),
        "calls": calls,
        "seconds": secs,
        "error": error,
        "range": (frm, to),
      }
      total_calls += calls
      total_s += secs
      call_rows.append({"member": n, "year": y, "calls": calls, "rows": len(rows), "seconds": round(secs, 2),
                        "error": error})  # fmt: skip
    years_of[user] = per_year
    info[user] = {"registered_year": time.gmtime(reg).tm_year if reg else None, "playcount": playcount,
                  "calls": total_calls + 1, "seconds": total_s, "before": before,
                  "week_calls": sum(week_calls(y, now) for y, _, _ in years)}  # fmt: skip
    log(f"{tag}: {len(years)} years, {total_calls + 1} calls, {total_s / 60:.1f} min")

  totals = {u: sum(sum(y["plays"].values()) for y in ys.values()) for u, ys in years_of.items()}
  lab = labels(totals)

  # 2. positive control: chart totals vs counted scrobbles with an album ------------------
  control = None
  if not args.no_control and years_of:
    # The lightest past year, any member, that needed a split: the control must exercise fetch_range.
    past = [(u, y, d) for u in years_of for y, d in years_of[u].items() if y < current and d["raw_total"] and not d["error"]]
    split = [c for c in past if c[2]["calls"] > 1]
    pick = min(split, key=lambda c: (c[2]["raw_total"], c[1]), default=None)
    if pick is None:
      log("control: no past year needed a split; NOT RUN")
    if pick:
      u, y, d = pick
      log(f"control: {lab[u][0]} {y} ({d['calls']} chart calls), paging getRecentTracks...")
      calls0 = client.calls
      counted = scrobbles_with_album(client, u, *d["range"])
      control = {"member": lab[u][0], "year": y, "chart_calls": d["calls"], "split": d["calls"] > 1,
                 "chart_total": d["raw_total"], "scrobbles_with_album": counted,
                 "recent_calls": client.calls - calls0, "pass": counted == d["raw_total"]}  # fmt: skip
      log(f"control: chart {d['raw_total']} vs scrobbles {counted}: {'PASS' if control['pass'] else 'FAIL'}")

  # 3. index ------------------------------------------------------------------------------
  dump = find_shards()
  load_shard = build.shard_loader(dump / "shards")
  keys_of = {u: set().union(*(set(d["plays"]) for d in ys.values())) if ys else set() for u, ys in years_of.items()}
  union = set().union(*keys_of.values()) if keys_of else set()
  log(f"index: {len(union)} distinct albums, dump {dump.name}")
  answers, hits = {}, {}

  def shard_order(k):  # by shard, so shard_loader's LRU loads each shard about once
    keys = releaseindex.title_keys(meta[k]["album"]) or [""]
    return (releaseindex.shard_of(keys[0]), k)

  for i, k in enumerate(sorted(union, key=shard_order), 1):
    m = meta[k]
    hit = releaseindex.lookup(m["artist"], m["album"], load_shard)
    answers[k], hits[k] = classify(hit), hit
    if i % 5000 == 0:
      log(f"  {i}/{len(union)}")

  m0 = m0_known()
  ic_agree, ic_disagree = index_control(load_shard, m0)
  index_ok = ic_agree == EXPECT_TRUSTED_AGREE and ic_disagree == 0
  log(f"index control: {ic_agree} trusted agree (expect {EXPECT_TRUSTED_AGREE}), {ic_disagree} disagree: "
      f"{'PASS' if index_ok else 'FAIL'}")  # fmt: skip

  def m0_year(k):
    for key in (k, f"{norm(meta[k]['artist'])}␞{norm(meta[k]['album'])}"):
      if key in m0:
        return True, m0[key]
    return False, None

  known = {k for k in union if m0_year(k)[0]}
  known_src = "M0's local year cache (a proxy, biased toward albums played in late 2026)"

  # 4. prewarm coverage ---------------------------------------------------------------------
  prewarm_rows = []
  for y in [int(s) for s in args.prewarm_years.split(",") if s.strip()]:
    calls0 = client.calls
    found = prewarm.gather(client, year=y, tag_pages=args.prewarm_tag_pages, artist_pages=0, albums_per_artist=0,
                           log=lambda s: None)  # fmt: skip
    dated_y = {k for k in union if hits[k] is not None and hit_year(hits[k]) == y}
    plays_y = Counter()
    for ys in years_of.values():
      for d in ys.values():
        for k, v in d["plays"].items():
          if k in dated_y:
            plays_y[k] += v
    covered = dated_y & set(found)
    prewarm_rows.append({
      "year": y, "tag albums": len(found), "calls": client.calls - calls0,
      "members' albums dated y": len(dated_y), "covered": f"{len(covered)} ({pct(len(covered), len(dated_y))})",
      "plays covered": pct(sum(plays_y[k] for k in covered), sum(plays_y.values())),
    })  # fmt: skip
    log(f"prewarm {y}: {len(found)} tag albums, covers {len(covered)}/{len(dated_y)}")

  # 5. report ----------------------------------------------------------------------------------
  order = sorted(years_of, key=lambda u: lab[u][0])
  member_rows, years_rows = [], []
  for u in order:
    ys, inf = years_of[u], info[u]
    calls = inf["calls"]
    member_rows.append({
      "member": lab[u][0], "tier": lab[u][1], "registered": inf["registered_year"], "years": len(ys),
      "plays": totals[u], "albums": len(keys_of[u]), "calls": calls,
      "max calls/year": max((d["calls"] for d in ys.values()), default=0),
      "minutes (4 req/s)": f"{inf['seconds'] / 60:.1f}",
      "min at sync's 0.5 s/call": f"{calls * PROD_INTERVAL / 60:.1f}",
      "calls as weeks": inf["week_calls"],
      "min as weeks": f"{inf['week_calls'] * PROD_INTERVAL / 60:.1f}",
      "plays before reg. year": inf["before"]["plays"],
      "errors": sum(1 for d in ys.values() if d["error"]) + bool(inf["before"].get("error")),
    })  # fmt: skip
  by_year = {}
  for u in order:
    for y, d in years_of[u].items():
      r = by_year.setdefault(y, {"year": y, "members": 0, "albums": set(), "calls": 0, "rows": 0})
      r["members"] += 1
      r["albums"] |= set(d["plays"])
      r["calls"] += d["calls"]
      r["rows"] += d["rows"]
  for y in sorted(by_year):
    r = by_year[y]
    years_rows.append({**r, "albums": len(r["albums"])})

  marg = marginal([keys_of[u] for u in order])
  shuffled = order[:]
  random.Random(115).shuffle(shuffled)
  marg_random = marginal([keys_of[u] for u in shuffled])
  overlap_rows = [
    {"member": lab[u][0], "tier": lab[u][1], "albums": len(keys_of[u]), "new (light→heavy)": new,
     "cumulative": cum, "new (random order)": dict(zip(shuffled, marg_random))[u][0]}
    for u, (new, cum) in zip(order, marg)
  ]  # fmt: skip
  member_count = Counter(k for u in order for k in keys_of[u])
  shared2 = sum(1 for k in union if member_count[k] >= 2)

  cls = Counter(answers.values())
  reasons = Counter(untrusted_reason(hits[k]) for k in union if answers[k] == "untrusted")
  old_cut = current - 2
  untrusted_old = [k for k in union if answers[k] == "untrusted" and hit_year(hits[k]) and hit_year(hits[k]) <= old_cut]
  agree = disagree = 0
  disagree_examples = []
  for k in untrusted_old:
    have, y = m0_year(k)
    if have and y is not None:
      if y == hit_year(hits[k]):
        agree += 1
      else:
        disagree += 1
        if len(disagree_examples) < 10:
          disagree_examples.append(f"index {hit_year(hits[k])} ({hits[k].type}) vs M0 {y}")
  t_agree = t_dis = 0
  for k in union:
    if answers[k] == "trusted":
      have, y = m0_year(k)
      if have and y is not None:
        t_agree += y == hit_year(hits[k])
        t_dis += y != hit_year(hits[k])
  # trusting old untrusted hits would save their year searches
  saved = len(untrusted_old)

  hot = set()
  for ys in years_of.values():
    for d in ys.values():
      hot |= top_keys(d["plays"])
  model_rows = []
  for name, keys in [("every history album", union), ("top 150 per (member, listening year)", hot)]:
    for known_label, kn in [("cold table", frozenset()), ("minus already known", known)]:
      h = lane_hours(keys, answers, kn)
      model_rows.append({"set": name, "table": known_label, "albums": h["albums"],
                         "live year searches": h["year_searches"], "year requests": h["year_requests"],
                         "year h": f"{h['year_hours']:.1f}", "track lookups": h["track_lookups"],
                         "track h (low–high)": f"{h['track_hours_low']:.1f}–{h['track_hours_high']:.1f}",
                         "lane days (high)": f"{(h['year_hours'] + h['track_hours_high']) / 24:.1f}"})  # fmt: skip
  per_member_model = []
  for u in order:
    alone = lane_hours(keys_of[u], answers)
    per_member_model.append({"member": lab[u][0], "tier": lab[u][1], "albums": alone["albums"],
                             "year h": f"{alone['year_hours']:.1f}",
                             "track h (low–high)": f"{alone['track_hours_low']:.1f}–{alone['track_hours_high']:.1f}"})  # fmt: skip
  dump_h = dump_pass_hours()

  summary = {
    "members": len(years_of), "skipped": skipped, "dump": dump.name, "current_year": current,
    "distinct_albums": len(union), "shared_by_2plus": shared2, "index": dict(cls),
    "untrusted_reasons": dict(reasons), "untrusted_old": saved, "untrusted_old_m0_agree": agree,
    "untrusted_old_m0_disagree": disagree, "trusted_m0_agree": t_agree, "trusted_m0_disagree": t_dis,
    "known_source": known_src, "known": len(known), "control": control, "model": model_rows,
    "index_control": {"agree": ic_agree, "disagree": ic_disagree, "pass": index_ok}, "dump_pass_hours": dump_h,
    "prewarm": prewarm_rows, "wall_minutes": round((time.monotonic() - t_start) / 60, 1),
    "lastfm_calls": client.calls,
  }  # fmt: skip
  (run / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
  with open(run / "calls.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["member", "year", "calls", "rows", "seconds", "error"])
    w.writeheader()
    for r in call_rows:
      w.writerow(r)

  md = [f"# History cost spike (AOTY-115), {time.strftime('%Y-%m-%d %H:%M')}", ""]
  if control:
    status = "PASS" if control["pass"] else "**FAIL**"
    md += [f"**Control {status}:** {control['member']} {control['year']}: range-chart total "
           f"{control['chart_total']} vs {control['scrobbles_with_album']} counted scrobbles with an album "
           f"({control['chart_calls']} chart calls, split: {control['split']}).", ""]  # fmt: skip
  else:
    md += ["**Last.fm control: NOT RUN.**", ""]
  md += [f"**Index control {'PASS' if index_ok else '**FAIL**'}:** M0's candidates give {ic_agree} trusted "
         f"answers agreeing with M0 (AOTY-20: {EXPECT_TRUSTED_AGREE}) and {ic_disagree} disagreeing (0).", ""]  # fmt: skip
  md += [
    f"{len(years_of)} members ({skipped} skipped), {client.calls} Last.fm calls, "
    f"{summary['wall_minutes']} min wall. Index: `{dump.name}`. Lane model, in requests (mb_core): "
    f"ceil(n/{YEAR_BATCH}) year searches plus one per miss, at {S_PER_REQUEST:.2f} s per request (AOTY-19 "
    f"parity, 503s included); tracks from ceil(n/{TRACK_BATCH}) requests (low) to {TRACK_LOOKUP_S} s per "
    "album (AOTY-13, high). An album is taken to end up dated when the index has any hit for it, and an "
    "index miss to be a live miss.",
    "",
    "## Last.fm: a whole history per member",
    "",
    table(member_rows, list(member_rows[0]) if member_rows else []),
    "",
    "Calls per listening year, all members:",
    "",
    table(years_rows, ["year", "members", "albums", "calls", "rows"]),
    "",
    "## New albums and overlap",
    "",
    f"{len(union)} distinct albums across all histories; {shared2} ({pct(shared2, len(union))}) are in "
    "two or more members' histories.",
    "",
    table(overlap_rows, list(overlap_rows[0]) if overlap_rows else []),
    "",
    "## What the index answers",
    "",
    f"Trusted {cls['trusted']} ({pct(cls['trusted'], len(union))}), untrusted {cls['untrusted']} "
    f"({pct(cls['untrusted'], len(union))}), no hit {cls['miss']} ({pct(cls['miss'], len(union))}).",
    "",
    "Untrusted, by reason: " + ", ".join(f"{r} {n}" for r, n in reasons.most_common()) + ".",
    "",
    f"Already known: {len(known)} of {len(union)}, from {known_src}.",
    "",
    "## Lane hours",
    "",
    table(model_rows, list(model_rows[0]) if model_rows else []),
    "",
    "Per member, alone on a cold table:",
    "",
    table(per_member_model, list(per_member_model[0]) if per_member_model else []),
    "",
    f"For comparison, one `release.tar.xz` pass on AWS (track counts for every release, any year): "
    f"~{dump_h:.1f} h ({DUMP_MB / 1000:.0f} GB at {AWS_MBPS} MB/s, plus a single-core parse of "
    f"{DUMP_RECORDS / 1e6:.1f}M records), whatever the album count; fresh twice a week, like the "
    "release-group dump. It runs outside the lane, so it costs no MusicBrainz requests.",
    "",
    "## Trusting old years more",
    "",
    f"Untrusted hits dated {old_cut} or earlier: {saved}. Trusting them would skip their live year "
    f"searches (~{(math.ceil(saved / YEAR_BATCH)) * S_PER_REQUEST / 3600:.1f} lane h batched). Where M0's "
    f"cache has the album: {agree} agree, {disagree} disagree. Trusted hits vs M0: {t_agree} agree, "
    f"{t_dis} disagree. M0's cache holds albums played in late 2026, so this sample leans recent.",
    "",
    *(f"- {e}" for e in disagree_examples),
    "",
    "## Tag pre-warm for past years",
    "",
    table(prewarm_rows, list(prewarm_rows[0]) if prewarm_rows else []) if prewarm_rows else "Not run.",
    "",
    "## Log",
    "",
    "```",
    *log_lines,
    "```",
  ]
  (run / "report.md").write_text("\n".join(md) + "\n")
  print(f"\nwrote {run / 'report.md'}")


if __name__ == "__main__":
  main()

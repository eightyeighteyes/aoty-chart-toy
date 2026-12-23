"""A stand-in Last.fm for the AOTY-26 load test (tools/load_test.py). Sandbox only.

lastfm.Client uses this module's urlopen instead of the network when enabled(): LASTFM_FAKE=1 *and*
AOTY_ENV=sandbox, both checked here, so a stray variable in staging or prod does nothing. The
load test sets LASTFM_FAKE on sandbox's functions for the run and removes it after, and sets
AOTY_METRICS to full for the run (sandbox's tier is none), so FakeLastfmCalls is a metric.

Because it replaces only urlopen, the real client's pacing (0.5 s between calls) and retries
still run. Each call sleeps LATENCY_S, about a real page's time (AOTY-11), so syncs take about
as long as real ones, and emits one EMF line per call (FakeLastfmCalls), so the test can chart
the aggregate request rate across functions minute by minute. It isn't LastfmCalls: the
Lambdas count their own client's calls into that once per run (AOTY-41), which would count
these twice.

What it answers, deterministically per user:
  user.getinfo             loadtest-* users exist, in their own casing; anyone else is error 6.
                           History users (AOTY-164) loadtest-h<YYYY>-... and loadtest-hx<YYYY>-... are
                           registered on Jan 1 of YYYY, so a since-release request syncs YYYY..now
  user.getweeklyalbumchart a few of ALBUMS per range. A heavy user's (loadtest-hx...) range over
                           HEAVY_SPAN_S comes back at the row cap, so sync splits each year into 8
                           ranges, 15 calls (AOTY-115's heaviest member: 371 calls over 22 years). The
                           capped answers are thrown away, so the albums kept are still ALBUMS
  user.getrecenttracks     one page of scrobbles from the same albums, without covers
  album.getinfo            ten tracks and no image
The albums are made up, so the mb lane looks each one up once (cached as misses) and the charts
rank nothing: the load test measures the queue, not the charts.
"""

import calendar
import hashlib
import io
import json
import os
import re
import time
import urllib.parse

from common import emf

LATENCY_S = 0.8
ALBUMS = [(f"Load Test Artist {i % 7}", f"Load Test Album {i:02d}") for i in range(30)]
HISTORY_RE = re.compile(r"^loadtest-h(x?)(\d{4})-")  # AOTY-164: x = heavy, then the registration year
HEAVY_SPAN_S = 60 * 86400  # a heavy user's longer ranges are capped
CAP_ROWS = 1000  # what Last.fm's capped answer holds (sync splits at 950)


def registered(user):
  """Epoch seconds of a history user's registration (Jan 1 of the year in the name), else None."""
  m = HISTORY_RE.match(user)
  return calendar.timegm((int(m.group(2)), 1, 1, 0, 0, 0)) if m else None


def heavy(user):
  m = HISTORY_RE.match(user)
  return bool(m and m.group(1))


def enabled():
  return os.environ.get("LASTFM_FAKE") == "1" and os.environ.get("AOTY_ENV") == "sandbox"


def _seed(*parts):
  return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def _picks(user, key, n):
  """n album indexes for (user, key), the same on every call."""
  s = _seed(user, key)
  return sorted({(s >> (i * 5)) % len(ALBUMS) for i in range(n)})


def answer(params):
  """The JSON body Last.fm would send for one request's query parameters."""
  method, user = params.get("method", ""), params.get("user", "")
  if method == "user.getinfo":
    if not user.startswith("loadtest-"):
      return {"error": 6, "message": "User not found"}
    reg = registered(user)
    return {"user": {"name": user, **({"registered": {"unixtime": str(reg)}} if reg else {})}}
  if method == "user.getweeklyalbumchart":
    frm = int(params.get("from") or 0)
    to = int(params.get("to") or frm)
    if heavy(user) and to - frm > HEAVY_SPAN_S:
      rows = [{"artist": {"#text": ALBUMS[i % len(ALBUMS)][0]}, "name": ALBUMS[i % len(ALBUMS)][1], "mbid": "",
               "playcount": "1"} for i in range(CAP_ROWS)]  # fmt: skip
      return {"weeklyalbumchart": {"album": rows}}
    rows = [{"artist": {"#text": ALBUMS[i][0]}, "name": ALBUMS[i][1], "mbid": "",
             "playcount": str(1 + _seed(user, frm, i) % 9)} for i in _picks(user, frm, 4)]  # fmt: skip
    return {"weeklyalbumchart": {"album": rows}}
  if method == "user.getrecenttracks":
    frm = int(params.get("from") or 0)
    to = int(params.get("to") or time.time())
    tracks = []
    for n, i in enumerate(_picks(user, "recent", 6) * 10):
      uts = max(frm, to - 3600 * (n + 1))
      tracks.append({"artist": {"#text": ALBUMS[i][0]}, "album": {"#text": ALBUMS[i][1], "mbid": ""},
                     "name": f"Track {n}", "image": [], "date": {"uts": str(uts)}})  # fmt: skip
    return {"recenttracks": {"track": tracks, "@attr": {"totalPages": "1", "page": "1"}}}
  if method == "album.getinfo":
    return {"album": {"tracks": {"track": [{"name": f"Track {n}"} for n in range(10)]}, "image": []}}
  return {"error": 3, "message": "Invalid method"}


class _Response(io.BytesIO):
  status = 200

  def __enter__(self):
    return self

  def __exit__(self, *exc):
    self.close()


def urlopen(req, timeout=None, *, sleep=time.sleep):
  """urllib.request.urlopen's shape: a context manager with .status and .read()."""
  params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(req.full_url).query))
  sleep(LATENCY_S)
  _emit(params.get("method", ""))
  return _Response(json.dumps(answer(params)).encode())


def _emit(method):
  # A metric only in the full tier: the load test sets sandbox's AOTY_METRICS to full for its run.
  emf.emit(
    os.environ.get("AOTY_ENV", ""),
    {"FakeLastfmCalls": (1, "Count")},
    method=method,
    function=os.environ.get("AWS_LAMBDA_FUNCTION_NAME", ""),
  )

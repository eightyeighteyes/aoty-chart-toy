"""Track counts from the MusicBrainz release dump (AOTY-125).

Runs as its own Fargate Spot task (infra/modules/stack/index.tf, family <prefix>-index-tracks),
daily after the index build. A run whose dump is already done exits in seconds, so in practice it
does the work once per new dump (twice a week), and a run lost to a Spot interruption is redone the
next day: the state is written last.

Live track lookups cost up to 1.8 s of the one MusicBrainz client each (AOTY-115: up to 35 lane
hours for a history's ~70k dated albums). release.tar.xz (~23 GB, ~5.0M releases) holds every
count, for no MusicBrainz request. Waiting users' albums keep the live path (mb-hot); this fills
the rest.

One run:
  1. Skip if tracks/state.json in the store bucket names the latest dump.
  2. Scan the albums table: items that are dated and still need a count (mbmatch.needs_tracks,
     with an rg_mbid) are wanted; items the live lane counted (tracks_source "musicbrainz") are
     the parity sample.
  3. Stream release.tar.xz over HTTP, never saved (a ResumingReader under tarfile, so a dropped
     connection resumes with a Range request). Only each line's "release-group" object is decoded
     until its id is a wanted one; those releases are kept in the shape a release search returns.
  4. Pick each item's release with mbmatch.pick_release itself (artist and title tiers, Official,
     group type, date, count), over its group's dump releases, with the media's track counts
     summed. A release with no count is never picked, so a 0 is never sent.
  5. Parity: the live lane's counts against the dump's picks. Pairs whose type differs are left out
     (the live search, by name, picked another release group). Under PARITY_FLOOR agreement over at
     least PARITY_MIN compared, nothing is sent: a systematic bug would otherwise write thousands of
     counts that are never replaced (a count is never dropped, AOTY-36).
  6. Send each answer to mb-cold as sync's album fields plus "dump_tracks": {"rg_mbid", "tracks",
     "type"}. The mb lane writes it only onto an item that still has no count and the same release
     group, so the lane stays the albums table's only writer.
  7. Write tracks/state.json last. One JSON log line per run (plain fields, no metric names:
     AOTY-41's cost rule; nothing alarms on it yet).

Locally, against a real environment's resources (admin credentials):
  STORE_BUCKET=... ALBUMS_TABLE=... MB_COLD_URL=... .venv/bin/python jobs/index/tracks.py
"""

import http.client
import json
import logging
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent / "lambdas")]

import dump  # noqa: E402
from common import musicbrainz  # noqa: E402
from common.dynamo import from_item  # noqa: E402
from common.mbmatch import needs_tracks, pick_release  # noqa: E402

log = logging.getLogger("tracks-dump")

UA_VERSION = "0.1.0"
RELEASE_ARCHIVE = "release.tar.xz"
RELEASE_MEMBER = "mbdump/release"
STATE_KEY = "tracks/state.json"
SEND_BATCH = 10  # SQS SendMessageBatch limit
MAX_RESUMES = 5
PARITY_MIN = 200  # compared pairs before the floor applies
PARITY_FLOOR = 0.90
EXAMPLES = 20
RG_MARK = b'"release-group":'
DECODER = json.JSONDecoder()


class Deps:
  """Everything a run touches, so tests can pass fakes. from_env() builds the real ones."""

  def __init__(self, *, s3, ddb, sqs, env, user_agent, latest_dump=dump.latest_dump, http=dump.http,
               clock=time.time, mono=time.monotonic):  # fmt: skip
    self.s3, self.ddb, self.sqs, self.env = s3, ddb, sqs, env
    self.user_agent, self.latest_dump, self.http = user_agent, latest_dump, http
    self.clock, self.mono = clock, mono

  @classmethod
  def from_env(cls):
    import boto3  # in the task image (public.ecr.aws/lambda/python); not needed by tests

    env = os.environ
    contact = ""
    if env.get("SSM_PREFIX"):
      param = boto3.client("ssm").get_parameter(Name=f"{env['SSM_PREFIX']}mb_contact", WithDecryption=True)
      contact = param["Parameter"]["Value"]
    return cls(
      s3=boto3.client("s3"),
      ddb=boto3.client("dynamodb"),
      sqs=boto3.client("sqs"),
      env=env,
      user_agent=musicbrainz.user_agent(UA_VERSION, contact),
    )


def run(deps):
  started = deps.mono()
  bucket = deps.env["STORE_BUCKET"]
  latest = deps.latest_dump(deps.user_agent)
  state = read_state(deps.s3, bucket)
  if state and state.get("dump") == latest:
    log.info("track counts already taken from %s", latest)
    summary = {"skipped": True, "dump": latest}
    emit(summary, deps.mono() - started)
    return summary

  need, check, scanned = scan_albums(deps)
  summary = {"skipped": False, "dump": latest, "scanned": scanned, "wanted_items": sum(map(len, need.values())),
             "wanted_groups": len(need), "parity_items": sum(map(len, check.values()))}  # fmt: skip
  # Parity alone isn't worth a 23 GB stream: with nothing to answer, nothing is read.
  releases, stream = read_releases(deps, latest, (set(need) | set(check)) if need else set())
  summary |= stream

  summary |= parity(check, releases)
  messages = picks(need, releases)
  summary["answered"] = len(messages)
  if summary["parity_failed"]:
    log.warning("parity %.1f%% over %d compared is under the floor; sending nothing",
                100 * summary["parity_agree_rate"], summary["parity_compared"])  # fmt: skip
    summary["sent"] = 0
  else:
    summary["sent"] = send(deps.sqs, deps.env["MB_COLD_URL"], messages)
  write_state(deps.s3, bucket, {"dump": latest, "finished_at": int(deps.clock()), **summary})
  emit(summary, deps.mono() - started)
  return summary


# ---- the albums table -------------------------------------------------------------------


def scan_albums(deps):
  """(need, check, scanned): rg_mbid -> [item] for dated items without a count, and for items the
  live lane counted (the parity sample). Items are plain values."""
  need, check, scanned, start = {}, {}, 0, None
  while True:
    page = deps.ddb.scan(
      TableName=deps.env["ALBUMS_TABLE"],
      ProjectionExpression="artist_key, title_key, artist, album, #y, rg_mbid, lastfm_mbid, tracks, "
      "tracks_type, tracks_source",
      ExpressionAttributeNames={"#y": "year"},
      **({"ExclusiveStartKey": start} if start else {}),
    )
    for raw in page.get("Items", []):
      item = from_item(raw)
      scanned += 1
      rg = item.get("rg_mbid")
      if not rg or not item.get("artist") or not item.get("album"):
        continue
      if needs_tracks(item):
        need.setdefault(rg, []).append(item)
      elif item.get("tracks_source") == "musicbrainz" and item.get("tracks"):
        check.setdefault(rg, []).append(item)
    start = page.get("LastEvaluatedKey")
    if not start:
      return need, check, scanned


# ---- the dump ---------------------------------------------------------------------------


class ResumingReader:
  """A file-like read() over an HTTP download that resumes after a dropped connection.

  It sits under tarfile's single xz decompressor, which only ever sees the bytes in order, so a
  resumed stream is indistinguishable from an unbroken one; xz's block checks catch corruption. A
  resume must answer 206 from exactly the offset reached, or the run fails (and the next day's
  retries it).
  """

  def __init__(self, open_at, max_resumes=MAX_RESUMES):
    self.open_at, self.max_resumes = open_at, max_resumes
    self.offset, self.resumes = 0, 0
    self.resp = open_at(0)

  def read(self, n=-1):
    while True:
      try:
        chunk = self.resp.read(n if n and n > 0 else 1 << 16)
      except (OSError, http.client.HTTPException) as e:
        partial = getattr(e, "partial", b"") or b""
        if partial:
          self.offset += len(partial)
          self._resume(e)
          return partial
        self._resume(e)
        continue
      self.offset += len(chunk)
      return chunk

  def _resume(self, err):
    if self.resumes >= self.max_resumes:
      raise RuntimeError(f"the dump stream dropped {self.resumes + 1} times; last: {err!r}") from err
    self.resumes += 1
    log.warning("dump stream dropped at %s bytes (%r); resuming", f"{self.offset:,}", err)
    try:
      self.resp.close()
    except Exception:
      pass
    resp = self.open_at(self.offset)
    status = getattr(resp, "status", None)
    got = (resp.headers.get("Content-Range") or "") if getattr(resp, "headers", None) is not None else ""
    if status != 206 or not got.startswith(f"bytes {self.offset}-"):
      raise RuntimeError(f"resume at {self.offset} answered {status} {got!r}, not 206 from that offset")
    self.resp = resp


def release_group_id(line):
  """The release's release-group id, decoding only that object; None if the line has none."""
  i = line.find(RG_MARK)
  if i < 0:
    return None
  try:
    rg, _ = DECODER.raw_decode(line[i + len(RG_MARK) :].decode("utf-8").lstrip())
  except ValueError:
    return None
  return rg.get("id") if isinstance(rg, dict) else None


def slim(rel):
  """A dump release in the shape a release search returns (what pick_release reads): its track
  count is the sum of its media's; a release with no counted medium has none."""
  counts = [m.get("track-count") for m in rel.get("media") or []]
  total = sum(c for c in counts if isinstance(c, int) and c > 0)
  return {
    "title": rel.get("title", ""),
    "status": rel.get("status"),
    "date": rel.get("date") or None,
    "track-count": total or None,
    "release-group": {"primary-type": (rel.get("release-group") or {}).get("primary-type")},
    "artist-credit": [
      {"name": c.get("name", ""), "joinphrase": c.get("joinphrase", "")}
      for c in rel.get("artist-credit") or []
    ],
  }


def read_releases(deps, dump_name, wanted):
  """(rg_mbid -> [slim releases], stats) for the wanted release groups, streaming the dump once."""
  url = f"{dump.DUMPS}/{dump_name}/{RELEASE_ARCHIVE}"
  found, lines, resumes, t0 = {}, 0, 0, deps.mono()
  if wanted:  # nothing to look for: no 23 GB stream
    reader = ResumingReader(lambda start: deps.http(url, deps.user_agent, start, timeout=120))
    for line in dump.dump_lines(reader, RELEASE_MEMBER):
      lines += 1
      rg = release_group_id(line)
      if rg in wanted:
        found.setdefault(rg, []).append(slim(json.loads(line)))
      if lines % 1_000_000 == 0:
        log.info("  %s releases read, %s groups found", f"{lines:,}", f"{len(found):,}")
    resumes = reader.resumes
  return found, {"releases": lines, "groups_found": len(found), "resumes": resumes,
                 "stream_s": round(deps.mono() - t0, 1)}  # fmt: skip


# ---- answers ----------------------------------------------------------------------------


def parity(check, releases):
  """The live lane's counts against the dump's picks, for the groups the dump has."""
  agree = differ = other_type = missing = 0
  examples = []
  for rg, items in check.items():
    rels = releases.get(rg)
    if not rels:
      continue  # newer than the dump: not in the denominator
    for item in items:
      pick = pick_release(item["artist"], item["album"], rels)
      if pick is None:
        missing += 1
      elif pick["type"] != item.get("tracks_type"):
        other_type += 1  # the live search picked another release group
      elif pick["tracks"] == item["tracks"]:
        agree += 1
      else:
        differ += 1
        if len(examples) < EXAMPLES:
          examples.append(
            {"artist": item["artist"], "album": item["album"], "live": item["tracks"], "dump": pick["tracks"]}
          )
  compared = agree + differ
  rate = agree / compared if compared else 1.0
  if examples:
    log.info("parity examples (live vs dump): %s", json.dumps(examples, ensure_ascii=False))
  return {
    "parity_compared": compared,
    "parity_agree": agree,
    "parity_differ": differ,
    "parity_other_type": other_type,
    "parity_missing": missing,
    "parity_agree_rate": round(rate, 4),
    "parity_failed": compared >= PARITY_MIN and rate < PARITY_FLOOR,
  }


def picks(need, releases):
  """mb-cold messages for the items the dump answers."""
  out = []
  for rg, items in need.items():
    rels = releases.get(rg)
    if not rels:
      continue
    for item in items:
      pick = pick_release(item["artist"], item["album"], rels)
      if pick is None or not pick["tracks"]:
        continue
      out.append({
        "artist_key": item["artist_key"],
        "title_key": item["title_key"],
        "artist": item["artist"],
        "album": item["album"],
        "mbid": item.get("lastfm_mbid") or "",
        "dump_tracks": {"rg_mbid": rg, "tracks": pick["tracks"], "type": pick["type"]},
      })  # fmt: skip
  return out


def send(sqs, queue_url, messages):
  sent = 0
  for i in range(0, len(messages), SEND_BATCH):
    batch = messages[i : i + SEND_BATCH]
    entries = [{"Id": str(j), "MessageBody": json.dumps(m, ensure_ascii=False)} for j, m in enumerate(batch)]
    out = sqs.send_message_batch(QueueUrl=queue_url, Entries=entries)
    sent += len(out.get("Successful", []))
    if out.get("Failed"):
      # Not fatal: those items still need a count, and the next dump answers them again.
      log.warning("could not queue %d dump counts", len(out["Failed"]))
  return sent


# ---- state and the log line -------------------------------------------------------------


def read_state(s3, bucket):
  try:
    body = s3.get_object(Bucket=bucket, Key=STATE_KEY)["Body"].read()
  except Exception as e:
    if getattr(e, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404"):
      return None
    raise
  return json.loads(body)


def write_state(s3, bucket, state):
  s3.put_object(Bucket=bucket, Key=STATE_KEY, Body=json.dumps(state).encode(), ContentType="application/json")


def emit(summary, elapsed):
  print(json.dumps({"job": "tracks-dump", "seconds": round(elapsed, 1), **summary}, separators=(",", ":")),
        flush=True)  # fmt: skip


def main():
  logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
  run(Deps.from_env())


if __name__ == "__main__":
  main()

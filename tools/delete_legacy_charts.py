"""Delete the yearless legacy chart.json (AOTY-126) and og files (AOTY-173) from an env's site bucket.

  .venv/bin/python tools/delete_legacy_charts.py --env staging            # dry run: what would go
  .venv/bin/python tools/delete_legacy_charts.py --env staging --yes      # do it
  .venv/bin/python tools/delete_legacy_charts.py --env prod --yes         # asks you to type "prod"
  .venv/bin/python tools/delete_legacy_charts.py --env staging --og       # og.html and og.png too

Since AOTY-126 nothing writes or reads data/users/<u>/chart.json or data/groups/<slug>/chart.json:
every chart lives at <id>/<year>[/all]/chart.json. Leftover legacy files are harmless; this tidies them.

  - Only a legacy file whose default year's chart (<id>/<default year>/chart.json) exists is deleted.
    One without is an **orphan** (a user or group whose rebuild never wrote the per-year chart): it's
    reported and kept. Run tools/rebuild_charts.py for that env, then this again.
  - --og also deletes the legacy og.html and og.png. Since AOTY-173 the chart builder no longer writes
    them and kamp-site's bot rewrite of a bare user/<name> or group/<slug> reads the default year's
    og.html (kamp-site #32), so run it only once both of those are deployed to the env.
  - Dry run unless --yes. In prod, --yes also asks for the env name typed back.

Reads list the site bucket (s3api list-objects-v2); deletes are s3api delete-objects. Admin credentials
(aws CLI). Output names users by a hash only; group slugs are public.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lambdas"))

from common.config import default_year  # noqa: E402

REGION = "us-east-1"
PREFIXES = {"prod": "toys/aoty/", "staging": "toys/aoty-staging/", "sandbox": "toys/aoty-sandbox/"}
DELETE_OBJECTS_MAX = 1000  # S3 DeleteObjects limit per call
OG_FILES = ("og.html", "og.png")


class RefuseError(Exception):
  """Nothing was deleted."""


def run_aws(args):
  """One aws CLI call. Returns parsed JSON, or None for empty output."""
  out = subprocess.run(
    ["aws", *args, "--region", REGION, "--output", "json"], check=True, capture_output=True, text=True
  ).stdout
  return json.loads(out) if out.strip() else None


def bucket(env):
  return f"kamp-aoty-{env}-site"


def _tag(name):
  return hashlib.sha256(name.encode()).hexdigest()[:10]  # as the Lambdas' logs


def list_keys(aws, env, kind):
  """Every key under <prefix>data/<kind>/ (the CLI pages for us)."""
  out = aws(["s3api", "list-objects-v2", "--bucket", bucket(env), "--prefix", f"{PREFIXES[env]}data/{kind}/"])
  return [o["Key"] for o in (out or {}).get("Contents") or []]


def plan(keys, prefix, year, og=False):
  """(to delete, orphans) from a listing. orphans: (kind, id) of legacy charts with no per-year default
  chart beside them, whose legacy files are all kept."""
  names = ("chart.json", *OG_FILES) if og else ("chart.json",)
  legacy = re.compile(rf"^{re.escape(prefix)}data/(users|groups)/([^/]+)/({'|'.join(map(re.escape, names))})$")
  present = set(keys)
  found = {}
  for k in keys:
    m = legacy.match(k)
    if m:
      found.setdefault((m.group(1), m.group(2)), []).append(k)
  deletes, orphans = [], []
  for (kind, ident), files in sorted(found.items()):
    if not has_year(present, prefix, kind, ident, year):
      orphans.append((kind, ident))
      continue
    deletes.extend(sorted(files))
  return deletes, orphans


def has_year(present, prefix, kind, ident, year):
  """Whether the default year's per-year chart is published beside a legacy one."""
  return f"{prefix}data/{kind}/{ident}/{year}/chart.json" in present


def chunks(items, size):
  for i in range(0, len(items), size):
    yield items[i : i + size]


def delete(aws, env, keys):
  for batch in chunks(keys, DELETE_OBJECTS_MAX):
    body = json.dumps({"Objects": [{"Key": k} for k in batch], "Quiet": True})
    out = aws(["s3api", "delete-objects", "--bucket", bucket(env), "--delete", body])
    errors = (out or {}).get("Errors") or []
    if errors:
      raise RuntimeError(f"{len(errors)} objects not deleted, e.g. {errors[0].get('Code')}")


def _label(kind, ident):
  return f"user {_tag(ident)}" if kind == "users" else f"group {ident}"


def run(aws, env, *, yes=False, og=False, now=None, ask=input, log=print):
  if env not in PREFIXES:
    raise RefuseError(f"unknown env {env!r}")
  prefix, year = PREFIXES[env], default_year(time.time() if now is None else now)
  keys = list_keys(aws, env, "users") + list_keys(aws, env, "groups")
  deletes, orphans = plan(keys, prefix, year, og)
  log(f"{'' if yes else 'DRY RUN: '}{env}: {len(deletes)} legacy files to delete"
      f" ({'chart.json, og.html, og.png' if og else 'chart.json only'}), default year {year}")  # fmt: skip
  for kind, ident in orphans:
    log(f"  orphan, kept: {_label(kind, ident)} has no {year}/chart.json (run tools/rebuild_charts.py)")
  log(f"{len(orphans)} orphans")
  if not yes or not deletes:
    return {"deleted": 0, "would_delete": len(deletes), "orphans": len(orphans)}
  if env == "prod" and ask(f"type the env name to delete {len(deletes)} files in it: ").strip() != env:
    raise RefuseError("confirmation didn't match")
  delete(aws, env, deletes)
  log(f"deleted {len(deletes)} files")
  return {"deleted": len(deletes), "would_delete": len(deletes), "orphans": len(orphans)}


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--env", required=True, choices=sorted(PREFIXES))
  ap.add_argument("--yes", action="store_true", help="actually delete (default: dry run)")
  ap.add_argument("--og", action="store_true", help="also the legacy og.html and og.png (see above)")
  args = ap.parse_args(argv)
  try:
    run(run_aws, args.env, yes=args.yes, og=args.og)
  except RefuseError as e:
    sys.exit(f"refusing: {e}")
  return 0


if __name__ == "__main__":
  sys.exit(main())

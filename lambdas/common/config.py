"""Settings shared by the Lambdas that aren't per-environment (those come from Terraform env vars)."""

import calendar
import time

# Years come from the clock, in UTC, the same clock as Last.fm's chart weeks (AOTY-116, user
# decisions 2026-12-18). web/src/year.js holds the same rules; tests/test_year.py keeps them equal.
#   - The latest year is the current UTC year.
#   - A page opens on last year until DEFAULT_YEAR_GRACE into the new one (Feb 1 00:00 UTC): in
#     January people share their year-end chart, and the new year has almost no plays.
#   - The earliest is FIRST_YEAR (the phonograph), or a user's earliest_year once known.
FIRST_YEAR = 1877
# The first year anyone could scrobble (Last.fm/Audioscrobbler, 2002): no registration is earlier, so a
# history limit counts from it when a user's registered_year isn't known yet (AOTY-163, option A).
FIRST_SCROBBLE_YEAR = 2002
DEFAULT_YEAR_GRACE = (2, 1)  # (month, day) the default year turns over, 00:00 UTC


def current_year(now):
  """The UTC calendar year of the epoch seconds now."""
  return time.gmtime(now).tm_year


def default_year(now):
  """The year a page, sync or build means when nothing names one."""
  year = current_year(now)
  month, day = DEFAULT_YEAR_GRACE
  return year - 1 if now < calendar.timegm((year, month, day, 0, 0, 0)) else year


def valid_year(year, now):
  """Whether year is one the app can chart: an int from FIRST_YEAR to the current year."""
  return isinstance(year, int) and not isinstance(year, bool) and FIRST_YEAR <= year <= current_year(now)


def listening_years(year, all_, now, registered_year=None):
  """The listening years a chart of year needs, in the order their syncs are queued (AOTY-117).

  Listened that year: [year]. Since release: year..now, never before the user's registration (when
  known; until then sync makes those years empty itself). The default year goes first, so a page's
  own year never waits behind a history; then the rest, newest first. The api queues syncs in this
  order, and groups.window_state (AOTY-160) judges a member on these years.
  """
  if not all_:
    return [year]
  first = max(year, registered_year or year)
  years = list(range(current_year(now), first - 1, -1)) or [year]
  default = default_year(now)
  return sorted(years, key=lambda y: (y != default, -y))


def hot_years(now, chart_year=None):
  """The listening years whose albums a waiting page needs first (AOTY-163): the default and current
  years, plus the year of the chart a request is for. Sync sends other stores' albums all to mb-cold,
  and the chart builder doesn't wait on their tops (`pending_top`)."""
  years = {default_year(now), current_year(now)}
  return years | {chart_year} if chart_year is not None else years


def history_years(years, now, registered_year=None):
  """The years among `years` that are history (AOTY-163): not the default or current year. A year
  before the user's registration is left out: its store is empty and settled without a Last.fm call
  (AOTY-117), so it costs nothing. Kept in the order given."""
  hot = {default_year(now), current_year(now)}
  return [y for y in years if y not in hot and not (registered_year and y < registered_year)]


# The product name, undecided (AOTY-23): a plain description, not a brand. The page's copy is
# scripts/build_shell.py NAME (tests/test_build_shell.py keeps them equal); the chart builder's
# link preview titles use this one (AOTY-85).
NAME = "albums of the year"

# The default link preview image (AOTY-90): web/src/og-default.png (tools/make_og_default.mjs),
# published by scripts/build_shell.py as <base>assets/<OG_DEFAULT>. The name carries the file's
# content hash, as build_shell names every asset, because the chart builder's og.html can't see the
# build's hashes; tests/test_build_shell.py fails until it matches the committed file, so a changed
# image always gets a new URL (assets are cached immutable for a year).
OG_DEFAULT = "og-default.c64f96b4225e.png"
OG_DEFAULT_WIDTH, OG_DEFAULT_HEIGHT = 1200, 630
OG_DEFAULT_ALT = f"{NAME}: your year in records · a kamp toy"
# Only kamp.fm serves <base>assets/: sandbox's PUBLIC_ORIGIN is its API Gateway endpoint.
OG_DEFAULT_ORIGIN = "https://kamp.fm"

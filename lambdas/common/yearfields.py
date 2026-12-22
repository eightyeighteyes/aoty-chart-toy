"""Per-year fields on the users row (AOTY-117), pure.

A user can sync any listening year, each with its own state, cooldown and progress. They are flat
attributes on the one users row: 2026 keeps the names every row already had (LEGACY_YEAR: all of M1
to M3 synced only 2026), and any other year carries a suffix, `state_2027`, `progress_2020`.

Flat, not a nested map, because dynamo.from_item drops maps, a nested SET fails when its parent map
is missing, and conditional updates on map paths would need a hand-off when the default year turns
over on Feb 1. With fixed names per year there's no hand-off: a year's fields are always where they
were, so a 2027 request is judged on 2027's fields alone, and a 2026 continuation writes 2026's.

Not per-year rows (`alice#2020`): the users table's only key is the username, and the pending pass,
tools/rebuild_charts.py and scripts/sandbox_reset.py would all need to skip them.

YEAR_FIELDS are per year. Everything else on the row is the account's: display_name(_at),
registered_year, earliest_year, theme(_set_at), background(_set_at), preview, queue_ticket,
block_group_adds, expires_at.
"""

LEGACY_YEAR = 2026

YEAR_FIELDS = (
  "state",
  "sync_requested_at",
  "sync_started_at",
  "sync_finished_at",
  "last_synced_at",
  "progress",
  "error_code",
  "last_full_sync_at",
  # the chart builder's (AOTY-119 builds a chart per year; until then only the default year's)
  "chart_built_at",
  "chart_pending",
  "chart_plays",
  "chart_albums",
  "chart_hits",
  # The year's listened chart is finished for the page (AOTY-142): built, nothing in its top still being
  # checked, something ranked. The since-release window's twin is the account field all_ready_<X>.
  "chart_ready",
)


def field(name, year):
  """The attribute that holds a per-year field for year: name itself for 2026, else name_<year>."""
  if name not in YEAR_FIELDS:
    raise ValueError(f"{name} isn't a per-year field")
  return name if int(year) == LEGACY_YEAR else f"{name}_{int(year)}"


def view(row, year):
  """The row as one year sees it: the account's fields, plus that year's under their plain names.

  Other years' fields are left out, so code written for one sync (api_core.stage, decide_sync,
  status, groups.window_state) reads the year it's given and nothing else.
  """
  out = {k: v for k, v in row.items() if not _is_year_field(k)}
  for name in YEAR_FIELDS:
    key = field(name, year)
    if key in row:
      out[name] = row[key]
  return out


def fields(values, year):
  """{plain name: value} -> {attribute name: value} for year. Account-level names pass through."""
  return {field(k, year) if k in YEAR_FIELDS else k: v for k, v in values.items()}


def synced_years(row):
  """The years this row has ever finished or started syncing, from their last_synced_at fields."""
  years = set()
  for k in row:
    if k == "last_synced_at":
      years.add(LEGACY_YEAR)
    elif k.startswith("last_synced_at_") and k[len("last_synced_at_") :].isdigit():
      years.add(int(k[len("last_synced_at_") :]))
  return years


def is_new(row):
  """A first sync: this user has never synced any year."""
  return not synced_years(row)


def _is_year_field(key):
  if key in YEAR_FIELDS:
    return True
  name, _, suffix = key.rpartition("_")
  return name in YEAR_FIELDS and suffix.isdigit()

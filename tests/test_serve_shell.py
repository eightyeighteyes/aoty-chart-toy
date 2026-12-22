"""The preview server's fake first visits (tools/serve_shell.py, AOTY-24) follow the real pipeline."""

import calendar
import copy
import importlib.util
import re
import types
from pathlib import Path

import pytest

SERVE = Path(__file__).resolve().parent.parent / "tools" / "serve_shell.py"
T0 = 1_795_400_000


@pytest.fixture(scope="module")
def ss():
  spec = importlib.util.spec_from_file_location("serve_shell", SERVE)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def module_state(module):
  """Every module-level value that isn't code (functions, classes, modules): what a test could leave
  behind for the next one, or for a running preview. Deep-copied where possible, else by identity."""
  out = {}
  for name, value in vars(module).items():
    if name.startswith("__") or callable(value) or isinstance(value, types.ModuleType):
      continue
    try:
      out[name] = ("value", copy.deepcopy(value))
    except Exception:
      out[name] = ("id", id(value))
  return out


@pytest.fixture(scope="module", autouse=True)
def preview_state_is_left_alone(ss):
  """AOTY-129: the tests must leave both preview modules' globals as they found them. Today all the
  preview's mutable state is per server (handler_for); a module-level dict, or a reassigned global
  like main()'s preview_groups.YEAR, would leak between tests and into a running preview."""
  before = {m.__name__: module_state(m) for m in (ss, ss.preview_groups)}
  yield
  after = {m.__name__: module_state(m) for m in (ss, ss.preview_groups)}
  assert after == before


def timeline(ss, kind, until=60):
  return [(e, ss.fake_first_status(kind, T0, T0 + e, f"{kind}-1")) for e in range(until)]


def stages(statuses):
  out = []
  for _, s in statuses:
    if not out or out[-1] != s["stage"]:
      out.append(s["stage"])
  return out


def test_a_newbie_walks_every_stage_and_the_wall_goes_once_the_chart_ranks(ss):
  statuses = timeline(ss, "newbie")
  assert stages(statuses) == ["queued", "reading", "building", "dating", "idle"]
  reading = [s for _, s in statuses if s["stage"] == "reading"]
  assert all(len(s["wall"]) == 60 for s in reading)
  assert "so_far" not in reading[0]  # nothing read yet
  assert reading[-1]["so_far"]["top"]["plays"] > reading[1]["so_far"]["top"]["plays"]
  first_dating = next(s for _, s in statuses if s["stage"] == "dating")
  assert first_dating["albums"]["hits"] == 0 and "wall" in first_dating
  assert "wall" not in statuses[-1][1] and statuses[-1][1]["albums"]["hits"] > 0


def test_a_newbie_chart_ranks_nothing_at_first_then_fills_in(ss):
  assert ss.fake_first_chart("newbie", T0, T0 + 5, "newbie-1") is None
  first = ss.fake_first_chart("newbie", T0, T0 + ss.FIRST_S["building"], "newbie-1")
  assert first["rankings"]["album"] == [] and first["username"] == "newbie-1"
  later = ss.fake_first_chart("newbie", T0, T0 + 50, "newbie-1")
  assert later["rankings"]["album"] and later["generated_at"] > first["generated_at"]


def test_nothing_ends_idle_with_every_album_checked_and_no_hits(ss):
  statuses = timeline(ss, "nothing")
  assert stages(statuses) == ["queued", "reading", "building", "dating", "idle"]
  end = statuses[-1][1]
  assert end["albums"] == {"checked": ss.FIRST_ALBUMS, "total": ss.FIRST_ALBUMS, "hits": 0}
  assert ss.fake_first_chart("nothing", T0, T0 + 50, "nothing-1")["rankings"]["album"] == []


def test_latecovers_paints_tiles_then_the_same_chart_with_covers_while_idle(ss):
  # AOTY-152's preview: idle with nothing pending throughout, so only the covers poll can see the swap.
  assert ss.first_visit_kind("latecovers1") == "latecovers" and ss.first_visit_kind("late1") == "late"
  statuses = timeline(ss, "latecovers", until=20)
  assert stages(statuses) == ["idle"] and all(not s.get("pending_top") for _, s in statuses)
  before = ss.fake_first_chart("latecovers", T0, T0 + 1, "latecovers-1")
  after = ss.fake_first_chart("latecovers", T0, T0 + ss.LATE_COVERS_S, "latecovers-1")
  assert before["covers_pending"] is True and all(a["art"] == "" for a in before["albums"])
  assert "covers_pending" not in after and all(
    a["art"].startswith("data:image/svg+xml,") for a in after["albums"]
  )
  assert before["rankings"] == after["rankings"] and after["generated_at"] > before["generated_at"]
  # The status's stamp passes the first chart's generated_at only once the second is there.
  stamp = lambda e: ss.fake_first_status("latecovers", T0, T0 + e, "latecovers-1")["chart_built_at"]  # noqa: E731
  assert stamp(1) == T0 and stamp(ss.LATE_COVERS_S) == T0 + ss.LATE_COVERS_S + 1


def test_the_returning_preview_still_walks_its_stages(ss, tmp_path):
  chart = tmp_path / "alice" / "2026" / "chart.json"  # the default year's (AOTY-126: no yearless path)
  seen = [ss.fake_status(T0, T0 + e, chart)["stage"] for e in range(15)]
  assert seen[0] == "queued" and "reading" in seen and "building" in seen and seen[-1] == "idle"
  assert ss.fake_status(T0, T0 + 10, chart)["new_plays"] == 42


def test_a_caller_waits_in_line_counting_down_then_goes_on_as_a_newbie(ss):
  statuses = timeline(ss, "caller", until=ss.CALLER_S + 60)
  queued = [s for e, s in statuses if e < ss.CALLER_S]
  assert all(s["stage"] == "queued" for s in queued)
  places = [s["queue"]["position"] for s in queued]
  assert places[0] == ss.CALLER_FROM and places[-1] == 1 and places == sorted(places, reverse=True)
  assert all(s["queue"]["wait_s"] > 0 for s in queued)
  assert stages(statuses) == ["queued", "reading", "building", "dating", "idle"]
  assert "queue" not in statuses[-1][1]
  assert ss.fake_first_chart("caller", T0, T0 + ss.CALLER_S, "caller-1") is None


def test_refusal_names_answer_like_the_api(ss):
  assert ss.fake_outcome("capacity-alice") == (503, {"error": "paused"})
  assert ss.fake_outcome("too-many") == (429, {"error": "too_many_new"})
  assert ss.fake_outcome("throttled")[0] == 429
  assert ss.first_visit_kind("crowded-1") == "crowded"


def test_history_names_refuse_past_years_like_the_api(ss):  # AOTY-163
  now = calendar.timegm((2026, 12, 22, 10, 13, 20))  # 46 min 40 s before the hour
  assert ss.fake_outcome("history-paused1", {"year": 1994}, now) == (503, {"error": "history_paused"})
  assert ss.fake_outcome("history-paused1", {"year": 2020, "all": True}, now)[0] == 503
  assert ss.fake_outcome("history-max1", {"year": 1994}, now) == (
    429,
    {"error": "history_limit", "retry_after": 2800},
  )
  for body in ({}, {"year": 2026}, {"year": 2026, "all": True}):  # this year's chart still works
    assert ss.fake_outcome("history-paused1", body, now) is None
    assert ss.fake_outcome("history-max1", body, now) is None


def test_the_old_years_group_answers_a_past_window_as_pause_history_would(ss):
  g = ss.preview_groups.FakeGroups()
  assert g.visit("old-years", {"year": 2020}) == (200, {"queued": 0, "reason": "history_paused"})
  assert g.visit("old-years", {"year": 2020, "all": True})[1]["reason"] == "history_paused"
  assert g.visit("old-years", {})[1]["queued"] == 2  # this year's window carries on


def test_the_preview_theme_route_answers_like_the_api(ss, tmp_path):
  import json

  # The per-year charts the page reads (AOTY-126): a restyle reaches every one, as the builder's does.
  f = tmp_path / "users" / "alice" / "2026" / "chart.json"
  past = tmp_path / "users" / "alice" / "2020" / "all" / "chart.json"
  for p in (f, past):
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(ss.sample_chart("alice")))

  def theme(method, name, body, signed_in):
    return ss.fake_style(method, name, body, signed_in, tmp_path, "theme")

  ok = theme("POST", "alice", {"theme": "beach-house"}, "alice")
  assert ok[0] == 200 and json.loads(f.read_text())["theme"] == "beach-house"
  assert json.loads(past.read_text())["theme"] == "beach-house"
  assert not (tmp_path / "users" / "alice" / "chart.json").exists()
  theme("POST", "alice", {"theme": "poster"}, "alice")
  assert "theme" not in json.loads(f.read_text())
  assert theme("POST", "alice", {"theme": "kamp"}, None)[0] == 401
  assert theme("POST", "alice", {"theme": "kamp"}, "bob")[0] == 403
  assert theme("POST", "alice", {"theme": "nope"}, "alice")[0] == 400
  assert theme("POST", "carol", {"theme": "kamp"}, "carol")[0] == 404
  assert theme("GET", "alice", {}, "alice")[0] == 405


def test_the_preview_background_route_answers_like_the_api(ss, tmp_path):
  # AOTY-96: the sample starts with borealis, as a new page does; none takes it away.
  import json

  f = tmp_path / "users" / "alice" / "2026" / "chart.json"
  f.parent.mkdir(parents=True)
  f.write_text(json.dumps(ss.sample_chart("alice")))
  assert json.loads(f.read_text())["background"] == "borealis"
  ok = ss.fake_style("POST", "alice", {"background": "none"}, "alice", tmp_path, "background")
  assert ok[0] == 200 and "background" not in json.loads(f.read_text())
  assert ss.fake_style("POST", "alice", {"background": "nope"}, "alice", tmp_path, "background")[0] == 400
  assert ss.fake_style("POST", "alice", {"background": "none"}, "bob", tmp_path, "background")[0] == 403


def test_no_image_on_the_page_comes_from_a_blob_url_which_the_csp_refuses(ss):
  # AOTY-106: kamp.fm's img-src (mirrored here) allows data: but not blob:, so the share image's
  # preview showed its alt text. The one blob URL left is the download's <a href>, which img-src
  # doesn't cover. A new one needs a reason, or kamp-site's CSP changing first.
  img_src = next(p for p in ss.CSP.split(";") if p.strip().startswith("img-src")).split()
  assert "data:" in img_src and "blob:" not in img_src
  app = (Path(__file__).resolve().parent.parent / "web" / "src" / "app.js").read_text()
  uses = [m.start() for m in re.finditer(r"URL\.createObjectURL\(", app)]
  assert len(uses) == 1, "a new blob: URL in app.js: the CSP refuses it as an image"
  assert "a.download = file.name" in app[uses[0] : uses[0] + 300]  # the download's, nothing else


def test_the_preview_wall_mixes_ready_slow_broken_and_missing_covers(ss):
  wall = ss.fake_wall()
  arts = [w["art"] for w in wall]
  assert any(a.startswith("data:image/svg+xml") for a in arts)
  assert any(
    a.startswith("../preview/slow-cover?") for a in arts
  )  # resolves to <base>preview/... from user/<name>
  assert any("doesnotexist" in a for a in arts) and "" in arts
  # Sized SVGs: Firefox gives a viewBox-only SVG naturalWidth 0, which the wall's loader drops.
  assert all("width='300'" in ss.urllib.parse.unquote(a) for a in arts if a.startswith("data:"))


def test_slow_covers_are_capped_and_tolerate_junk(ss):
  assert ss.slow_cover("ms=1500&hue=40")[0] == 1.5
  assert ss.slow_cover("ms=999999")[0] == ss.SLOW_COVER_MAX_MS / 1000
  assert ss.slow_cover("ms=nope&hue=x")[0] == 2.0
  assert ss.slow_cover("")[1].startswith(b"<svg")


class FakeRequest:
  """Enough of a request for Handler.api: headers, a query string and a recording send()."""

  def __init__(self, handler_cls, cookie=""):
    self.h = handler_cls.__new__(handler_cls)
    self.h.headers = {"Content-Type": "application/json", "Cookie": cookie}
    self.h.query = ""
    self.sent = []
    self.h.send = lambda status, payload, *a, **k: self.sent.append((status, payload))

  def call(self, method, rest, body):
    import json

    self.h.api(method, rest, json.dumps(body).encode())
    return self.sent[-1]


def test_two_preview_servers_never_share_their_groups(ss, tmp_path):
  """AOTY-129: each server's fake groups (and syncs) are its own. Hoisting FakeGroups() out of
  handler_for to module level makes this fail."""
  one = ss.handler_for("/toys/aoty/", tmp_path / "out", tmp_path / "data")
  two = ss.handler_for("/toys/aoty/", tmp_path / "out", tmp_path / "data")
  cookie = f"{ss.preview_groups.COOKIE}=zed"
  status, _ = FakeRequest(one, cookie).call("POST", "api/groups", {"name": "Isolation Check"})
  assert status == 201  # created
  assert FakeRequest(one, cookie).call("GET", "api/groups/isolation-check", {})[0] == 200
  assert FakeRequest(two, cookie).call("GET", "api/groups/isolation-check", {})[0] == 404


# ---- since-release windows (AOTY-165) -----------------------------------------------------------
#
# window-<kind>* names answer a since-release window's status (user/<name>/2020/all). The status must be
# the real handler's for the same users row, so the page's panels (none, stalled, late, hits) show what
# production would say.

WINDOW_KINDS = ("making", "none", "stalled", "late", "hits")
WINDOW_YEAR = 2020


@pytest.fixture
def api(monkeypatch):
  import test_api_handler as tah

  monkeypatch.setenv("BASE_PATH", tah.BASE)
  spec = importlib.util.spec_from_file_location("api_handler_serve_shell", tah.HANDLER)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def real_window_status(api, row, name, now):
  """GET status?year=2020&all=1 from the real api handler on a copy of the users row."""
  import copy as _copy

  import test_api_handler as tah

  d = tah.deps(api, now=int(now))
  d.ddb.rows[name] = _copy.deepcopy(row)
  code, body = tah.status(api, d, name, year=WINDOW_YEAR, all=1)
  assert code == 200
  body.pop("complete")
  return body


def end_of(s):
  """firstVisitEnd (web/src/firstvisit.js) for a status, no time-out."""
  a = s["albums"]
  if s["stage"] == "idle" and a["total"] is not None:
    if (a["checked"] or 0) >= a["total"] and not a["hits"]:
      return "none"
    if (a["checked"] or 0) < a["total"]:
      return "stalled"
  if s["stage"] == "idle" and a["total"] is None:
    return "late"
  return None


def test_window_names_have_a_kind(ss):
  assert hasattr(ss, "window_kind") and hasattr(ss, "window_row") and hasattr(ss, "fake_window_status")
  assert [ss.window_kind(f"window-{k}-1") for k in WINDOW_KINDS] == list(WINDOW_KINDS)
  assert ss.window_kind("newbie-1") is None and ss.window_kind("window-x") is None


def assert_is_real(ss, api, kind, elapsed, mine=None):
  assert hasattr(ss, "window_row"), "serve_shell has no since-release window rows yet"
  name, now = f"window-{kind}-1", T0 + elapsed
  row = ss.window_row(kind, name, WINDOW_YEAR, T0, now)
  mine = mine or ss.fake_window_status(kind, T0, now, name, WINDOW_YEAR)
  assert mine == real_window_status(api, row, name, now)


@pytest.mark.parametrize("kind", WINDOW_KINDS)
@pytest.mark.parametrize("elapsed", [0, 5, 20, 90])
def test_a_window_preview_status_is_the_real_handlers_for_its_row(ss, api, kind, elapsed):
  assert_is_real(ss, api, kind, elapsed)


def test_each_window_end_state_is_reachable(ss):
  assert hasattr(ss, "fake_window_status")

  def status(kind, e):
    return ss.fake_window_status(kind, T0, T0 + e, f"window-{kind}-1", WINDOW_YEAR)

  making = status("making", 5)
  assert making["stage"] == "reading" and making["albums"]["total"] is None
  assert status("making", 60)["stage"] == "building"
  assert status("making", 60)["years"] == {"done": 7, "total": 7}
  none = status("none", 5)
  assert end_of(none) == "none" and none["albums"] == {"checked": 40, "total": 40, "hits": 0}
  stalled = status("stalled", 5)
  assert end_of(stalled) == "stalled" and stalled["albums"]["checked"] < stalled["albums"]["total"]
  late = status("late", 5)
  assert end_of(late) == "late" and late["albums"]["total"] is None
  hits = status("hits", 5)
  assert hits["stage"] == "idle" and hits["albums"]["hits"] == 12 and end_of(hits) is None


def test_a_hand_built_window_status_is_not_the_real_one(ss, api):
  """Positive control: the status the window gave before AOTY-146 (no totals of its own) is not the real
  one for a row whose window chart has totals, so the equality test above is not vacuous."""
  assert hasattr(ss, "fake_window_status")
  real = ss.fake_window_status("none", T0, T0 + 5, "window-none-1", WINDOW_YEAR)
  hand = {**real, "albums": {"checked": None, "total": None, "hits": None}}
  with pytest.raises(AssertionError):
    assert_is_real(ss, api, "none", 5, mine=hand)


def test_the_window_hits_chart_waits_for_the_sync(ss, tmp_path):
  import json

  handler = ss.handler_for("/toys/aoty/", tmp_path / "out", tmp_path / "data")
  assert hasattr(ss, "window_kind")
  req = FakeRequest(handler)
  req.h.path = "/toys/aoty/data/users/window-hits-1/2020/all/chart.json"
  req.h.do_GET()
  assert req.sent[-1][0] == 404
  req.call("POST", "api/users/window-hits-1/sync", {"year": WINDOW_YEAR, "all": True})
  req.h.do_GET()
  status, payload = req.sent[-1]
  assert status == 200 and json.loads(payload)["all"] is True


def test_the_window_api_answers_sync_and_status_for_the_window(ss, tmp_path):
  import json

  handler = ss.handler_for("/toys/aoty/", tmp_path / "out", tmp_path / "data")
  req = FakeRequest(handler)
  status, payload = req.call("POST", "api/users/window-late-1/sync", {"year": WINDOW_YEAR, "all": True})
  assert status in (200, 202)
  body = json.loads(payload)
  assert body["status"]["years"]["total"] == 7
  req.h.query = f"year={WINDOW_YEAR}&all=1"
  status, payload = req.call("GET", "api/users/window-late-1/status", {})
  assert status == 200 and json.loads(payload)["albums"]["total"] is None

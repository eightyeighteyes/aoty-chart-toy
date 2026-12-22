"""The static shell build (scripts/build_shell.py): hashed assets, absolute URLs, CSP checks."""

import json
import re
import time
from html.parser import HTMLParser

import pytest

from scripts import build_shell as bs

BASE = "/toys/aoty-test/"


@pytest.fixture
def src(tmp_path):
  d = tmp_path / "src"
  d.mkdir()
  for name in [*bs.ASSETS, *bs.BACKGROUNDS.values(), bs.OG_IMAGE]:
    (d / name).write_bytes((bs.SRC / name).read_bytes())
  (d / "index.html").write_text((bs.SRC / "index.html").read_text())
  return d


def test_the_real_shell_builds_with_absolute_hashed_urls(tmp_path):
  out = tmp_path / "web"
  published = bs.build(BASE, out=out)
  html = (out / "index.html").read_text()
  for name, path in published.items():
    assert re.fullmatch(rf"assets/{name.split('.')[0]}\.[0-9a-f]{{12}}\.{name.split('.')[1]}", path)
    assert (out / path).read_bytes() == (bs.SRC / name).read_bytes()
    # The default preview image is named with the origin: crawlers need an absolute URL (AOTY-90).
    assert f'"{BASE}{path}"' in html or f'"{bs.ORIGIN}{BASE}{path}"' in html
  assert f'<meta name="aoty-base" content="{BASE}">' in html
  assert "{{" not in html


def test_the_same_source_gives_the_same_names_and_a_change_gives_new_ones(src, tmp_path):
  first = bs.build(BASE, src=src, out=tmp_path / "a")
  assert bs.build(BASE, src=src, out=tmp_path / "b") == first
  (src / "app.js").write_text((src / "app.js").read_text() + "\n// changed\n")
  second = bs.build(BASE, src=src, out=tmp_path / "c")
  assert second["app.js"] != first["app.js"] and second["app.css"] == first["app.css"]


def test_a_rebuild_leaves_no_stale_assets(src, tmp_path):
  out = tmp_path / "web"
  bs.build(BASE, src=src, out=out)
  (src / "app.css").write_text("body{}")
  bs.build(BASE, src=src, out=out)
  assert len(list((out / "assets").iterdir())) == len(bs.ASSETS) + len(bs.BACKGROUNDS) + 1  # + og image


@pytest.mark.parametrize("base", ["toys/aoty/", "/toys/aoty", ""])
def test_the_base_must_be_slash_wrapped(src, tmp_path, base):
  with pytest.raises(SystemExit, match="slash"):
    bs.build(base, src=src, out=tmp_path / "web")


@pytest.mark.parametrize(
  "snippet, message",
  [
    ("<script>alert(1)</script>", "inline <script>"),
    ('<img src="x" onerror="coverFallback(this)">', "event handlers"),
    ('<button ONCLICK = "go()">x</button>', "event handlers"),
    ('<script src="/x.js">alert(1)</script>', "must be empty"),
  ],
)
def test_csp_violations_fail_the_build(src, tmp_path, snippet, message):
  html = (src / "index.html").read_text().replace("</body>", f"{snippet}\n</body>")
  (src / "index.html").write_text(html)
  with pytest.raises(SystemExit, match=message):
    bs.build(BASE, src=src, out=tmp_path / "web")


def test_a_json_data_block_is_allowed():
  bs.check_csp('<script type="application/json" id="d">{"a": 1}</script>')


def test_unfilled_placeholders_fail_the_build(src, tmp_path):
  (src / "index.html").write_text((src / "index.html").read_text() + "{{OOPS}}")
  with pytest.raises(SystemExit, match="OOPS"):
    bs.build(BASE, src=src, out=tmp_path / "web")


def test_app_js_has_no_inline_handlers_or_eval():
  js = (bs.SRC / "app.js").read_text()
  assert "onerror=" not in js and "onclick=" not in js
  assert "eval(" not in js and "new Function" not in js
  assert 'addEventListener("error"' in js


# The polite live regions. Only the sync banner speaks on its own (chart pages); every other one
# is empty until it answers something the visitor just did: a form's message (the intro's, and
# AOTY-52's create, rename and add) or an action's (sign in or out, share or copy a link, leave a
# group or block adds: AOTY-49's optout-msg; save or share the image from its preview, AOTY-98;
# an owner's theme or background, AOTY-65 and AOTY-96: one style-msg in the tool bar's status rail;
# a sign-out that failed, in your name's dialog: you-msg).
LIVE_REGIONS = {"banner-msg", "intro-msg", "account-msg", "share-msg", "create-msg", "rename-msg", "add-msg",
                "style-msg", "optout-msg", "preview-msg", "you-msg", "make-msg"}  # fmt: skip


def test_tool_messages_live_in_the_status_rail_never_beside_a_button(tmp_path):
  # A message beside a button moves it when it appears; the rail between the buttons and the
  # choices has a fixed height instead.
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  rail = re.search(r'<div class="tool-rail" id="tool-rail">(.*?)\n      </div>', html, re.S)
  assert rail, "the status rail is missing"
  for el in ("style-msg", "share-msg", "share-url"):
    assert f'id="{el}"' in rail.group(1), f"{el} isn't in the rail"
  tools = re.search(r'<div class="page-tools" id="page-tools" hidden>(.*?)</div>', html, re.S).group(1)
  assert "tool-msg" not in tools and "share-url" not in tools


def test_the_shell_has_one_live_region_that_speaks_on_its_own(tmp_path):
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  found = set(re.findall(r'id="([a-z-]+)" role="status" aria-live="polite"', html))
  assert found == LIVE_REGIONS
  assert html.count("aria-live=") == len(LIVE_REGIONS)
  assert 'id="banner-detail" aria-hidden="true"' in html


def test_placeholders_name_year_title_and_icon_are_filled(tmp_path):
  published = bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert f"<title>{bs.NAME} · a kamp toy</title>" in html
  # The headline's year is year.js's at runtime; the shell carries the build day's default as a fallback.
  from common.config import default_year

  assert f'your <span id="intro-year">{default_year(time.time())}</span> <span' in html
  assert f'<meta name="aoty-name" content="{bs.NAME}">' in html
  assert f'<link rel="icon" type="image/svg+xml" href="{BASE}{published["favicon.svg"]}">' in html
  # intro.js and firstvisit.js load before app.js, which reads their globals.
  assert html.index(published["intro.js"]) < html.index(published["app.js"])
  assert html.index(published["firstvisit.js"]) < html.index(published["app.js"])
  assert html.index(published["backgrounds.js"]) < html.index(published["app.js"])  # AOTY-77
  assert html.index(published["lastfm.js"]) < html.index(published["app.js"])  # AOTY-43
  assert html.index(published["year.js"]) < html.index(published["app.js"])  # AOTY-116
  assert 'name="aoty-year"' not in html  # the year is the clock's, never baked in


def test_backgrounds_are_published_but_loaded_only_from_the_map(tmp_path):
  # AOTY-77: each background is a hashed asset that no <script src> names; the page loads the one
  # it picks from the #aoty-backgrounds JSON block, whose keys are build_shell.BACKGROUNDS'.
  published = bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  block = re.search(r'<script type="application/json" id="aoty-backgrounds">(.*?)</script>', html, re.DOTALL)
  assert block, "the backgrounds map is missing"
  urls = json.loads(block.group(1))
  assert set(urls) == set(bs.BACKGROUNDS)
  for bg_id, name in bs.BACKGROUNDS.items():
    assert urls[bg_id] == f"{BASE}{published[name]}"
    assert (tmp_path / "web" / published[name]).is_file()
    assert f'<script src="{BASE}{published[name]}"' not in html  # never loaded up front
    # The file registers the id the map gives it, or load() would resolve null.
    assert f'register("{bg_id}"' in (bs.SRC / name).read_text()


def test_analytics_is_off_unless_a_measurement_id_is_given(tmp_path):
  # AOTY-38: only prod's deploy passes --ga-id, so staging and previews send nothing.
  published = bs.build(BASE, out=tmp_path / "a")
  html = (tmp_path / "a" / "index.html").read_text()
  assert '<meta name="aoty-ga" content="">' in html
  # kampstats.js loads before app.js, which reads globalThis.aotyStats.
  assert html.index(published["kampstats.js"]) < html.index(published["app.js"])
  # consent.js loads before kampstats.js, which reads globalThis.kampConsent (AOTY-28).
  assert html.index(published["consent.js"]) < html.index(published["kampstats.js"])
  bs.build(BASE, out=tmp_path / "b", ga_id="G-QNJVBYWDYN")
  html = (tmp_path / "b" / "index.html").read_text()
  assert '<meta name="aoty-ga" content="G-QNJVBYWDYN">' in html
  bs.check_csp(html)  # gtag.js is injected by kampstats.js, never inline


@pytest.mark.parametrize("ga_id", ["UA-1234-5", 'G-X"><script>', "g-abcdef", "G-"])
def test_a_malformed_measurement_id_fails_the_build(tmp_path, ga_id):
  with pytest.raises(SystemExit, match="ga-id"):
    bs.build(BASE, out=tmp_path / "web", ga_id=ga_id)


def test_share_links_are_short_only_on_prod(tmp_path):
  # AOTY-84: aoty.kamp.fm (kamp-site, AOTY-69) redirects into prod alone, so only prod's deploy
  # passes --short-host; staging and previews share the page's own address.
  published = bs.build(BASE, out=tmp_path / "a")
  html = (tmp_path / "a" / "index.html").read_text()
  assert '<meta name="aoty-short" content="">' in html
  assert html.index(published["share.js"]) < html.index(published["app.js"])
  assert html.index(published["sharecard.js"]) < html.index(published["app.js"])  # AOTY-70
  assert html.index(published["carddraw.js"]) < html.index(published["app.js"])  # AOTY-91
  bs.build(bs.SHORT_BASE, out=tmp_path / "b", short_host="aoty.kamp.fm")
  assert '<meta name="aoty-short" content="aoty.kamp.fm">' in (tmp_path / "b" / "index.html").read_text()


@pytest.mark.parametrize("host", ["evil.com", "aoty.kamp.fm/", 'aoty.kamp.fm"><script>', "AOTY.KAMP.FM"])
def test_only_the_known_short_host_is_accepted(tmp_path, host):
  with pytest.raises(SystemExit, match="short-host"):
    bs.build(bs.SHORT_BASE, out=tmp_path / "web", short_host=host)


def test_the_short_host_needs_prods_base(tmp_path):
  # Its redirects land on /toys/aoty/: on staging they'd send people to prod.
  with pytest.raises(SystemExit, match="short-host"):
    bs.build("/toys/aoty-staging/", out=tmp_path / "web", short_host="aoty.kamp.fm")


def test_the_kamp_link_sends_only_the_origin_as_referrer(tmp_path):
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert re.search(r'<a [^>]*href="https://kamp\.fm/"[^>]*referrerpolicy="origin"', html)


def test_the_chart_pages_eyebrow_links_to_the_intro_and_the_intros_does_not(tmp_path):
  # AOTY-109: the way back from a shared page, in the same tab. The base isn't prod's, so a
  # hard-coded /toys/aoty/ can't pass.
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  eyebrow = re.search(r'<div class="eyebrow" id="eyebrow">(.*?)</div>', html).group(1)
  assert eyebrow == f'<a class="home-link" id="home-link" href="{BASE}">{bs.NAME}</a>'
  intro = re.search(r'<div class="eyebrow intro-eyebrow">(.*?)</div>', html).group(1)
  assert intro == bs.NAME
  # A repaint sets the link's text, never the eyebrow's, which would drop the link.
  js = (bs.SRC / "app.js").read_text()
  assert '$("eyebrow")' not in js and '$("home-link").textContent = NAME' in js


def test_the_make_your_own_form_sits_under_the_chart_before_the_groups_prompt(tmp_path):
  # AOTY-110: in the poster's main, after the ranking and before "compare with friends", hidden
  # until app.js decides. Bound once: bindLookup adds listeners, so a re-render must never bind it.
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  poster = html.split('<main class="poster" id="poster"')[1].split("</main>")[0]
  ranking, make, groups = (poster.index(s) for s in ('id="ranking"', 'id="make-cta"', 'id="groups-cta"'))
  assert ranking < make < groups
  assert re.search(r'<section [^>]*id="make-cta"[^>]*hidden>', poster)
  for el in ('id="make-form"', 'id="make-name"', 'aria-describedby="make-msg"', 'for="make-name"'):
    assert el in poster, el
  js = (bs.SRC / "app.js").read_text()
  assert js.count('bindLookup($("make-form")') == 1
  assert js.count("bindLookup(") == 4  # the definition, the intro's, the error states', and this one


def test_every_chart_fetch_names_a_year():
  # AOTY-126: the builder no longer writes the yearless data/users/<u>/chart.json or
  # data/groups/<slug>/chart.json, so the page must never fall back to them.
  js = (bs.SRC / "app.js").read_text()
  fetches = re.findall(r"fetch\(`\$\{BASE\}data/(?:users|groups)/[^`]*`", js)
  assert len(fetches) == 2, fetches  # loadChart and loadGroup
  for f in fetches:
    assert "${windowPath(w)}/chart.json" in f, f
  assert not re.search(r"data/(?:users|groups)/\$\{[^}]+\}/chart\.json", js)


def test_app_js_never_needs_the_analytics_script():
  # An ad blocker can drop kampstats.js: app.js falls back to a no-op, never a TypeError.
  js = (bs.SRC / "app.js").read_text()
  assert "const kampStats = globalThis.aotyStats;" in js
  assert "try { if (kampStats) kampStats[method](...args); } catch (_) {}" in js
  assert js.count("aotyStats") == 1 and js.count("kampStats[") == 1  # every call goes through track()


def test_app_js_parses(tmp_path):
  # A redeclared name is a SyntaxError that kills the whole page, and no JS unit test loads app.js.
  import shutil
  import subprocess

  node = shutil.which("node")
  if not node:
    pytest.skip("node isn't installed")
  subprocess.run([node, "--check", str(bs.SRC / "app.js")], check=True)


def test_the_shell_has_generic_link_preview_tags(tmp_path):
  # AOTY-85: the intro's preview, and the fallback for a bot kamp-site doesn't route to og.html.
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert f'<meta property="og:title" content="{bs.TITLE}">' in html
  assert '<meta property="og:site_name" content="a kamp toy">' in html
  # Bots read these, and nothing deploys on Jan 1: no year in them (AOTY-116).
  desc = "the albums you adored, in a chart that updates every time you visit."
  assert f'<meta name="description" content="{desc}">' in html
  assert f'<meta property="og:description" content="{desc}">' in html
  # AOTY-90: the default image, by an absolute URL (crawlers need one), large.
  from common.config import OG_DEFAULT

  assert f'<meta property="og:image" content="https://kamp.fm{BASE}assets/{OG_DEFAULT}">' in html
  assert '<meta property="og:image:width" content="1200">' in html
  assert f'<meta property="og:image:alt" content="{bs.OG_ALT}">' in html
  assert '<meta name="twitter:card" content="summary_large_image">' in html


def test_the_default_preview_image_is_published_under_the_lambdas_name(tmp_path):
  # og.html names it too, by config.OG_DEFAULT: the committed file's hash, so a changed image fails
  # here until the constant is updated, and never keeps an old URL (assets are cached immutable).
  from common.config import OG_DEFAULT

  published = bs.build(BASE, out=tmp_path / "web")
  assert published[bs.OG_IMAGE] == f"assets/{OG_DEFAULT}"
  src = (bs.SRC / bs.OG_IMAGE).read_bytes()
  assert (tmp_path / "web" / "assets" / OG_DEFAULT).read_bytes() == src
  assert (
    src[:8] == b"\x89PNG\r\n\x1a\n"
    and int.from_bytes(src[16:20]) == 1200
    and int.from_bytes(src[20:24]) == 630
  )


def test_the_origin_is_checked_and_used(tmp_path):
  html = (lambda: (bs.build(BASE, out=tmp_path / "web", origin="https://example.org"),
                   (tmp_path / "web" / "index.html").read_text())[1])()  # fmt: skip
  assert f'content="https://example.org{BASE}assets/og-default.' in html
  with pytest.raises(SystemExit, match="origin"):
    bs.build(BASE, out=tmp_path / "web", origin="http://kamp.fm/")


def test_the_name_matches_the_lambdas():
  from common.config import NAME, OG_DEFAULT_ALT

  assert bs.NAME == NAME  # the chart builder's link preview titles (AOTY-85)
  assert bs.OG_ALT == OG_DEFAULT_ALT  # the default image's alt text (AOTY-90)


def test_the_placeholder_name_avoids_other_brands():
  assert bs.NAME == bs.NAME.lower()
  assert "aoty" not in bs.NAME.lower().split() and "wrapped" not in bs.NAME.lower()


def test_dm_sans_and_the_kamp_bar_are_in_the_shell(tmp_path):
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert "family=DM+Sans" in html
  assert 'class="kampbar"' in html and 'href="https://kamp.fm/"' in html and "a kamp toy" in html
  bs.check_csp(html)  # the inline <svg> mark is fine


class _Links(HTMLParser):
  """Each <a href>, with the open elements (tag, class) around it, and every <footer>'s."""

  VOID = {"meta", "link", "input", "br", "img", "circle", "path"}

  def __init__(self):
    super().__init__()
    self.stack, self.links, self.footers = [], [], []

  def handle_starttag(self, tag, attrs):
    a = dict(attrs)
    if tag == "a":
      self.links.append((a.get("href"), [t for t, _ in self.stack], [c for _, c in self.stack]))
    if tag == "footer":
      self.footers.append([t for t, _ in self.stack])
    if tag not in self.VOID:
      self.stack.append((tag, a.get("class") or ""))

  def handle_startendtag(self, tag, attrs):
    self.handle_starttag(tag, attrs)
    if tag not in self.VOID:
      self.stack.pop()

  def handle_endtag(self, tag):
    if tag in self.VOID:
      return
    while self.stack:
      if self.stack.pop()[0] == tag:
        break


def _shell_links(tmp_path):
  bs.build(BASE, out=tmp_path / "web")
  p = _Links()
  p.feed((tmp_path / "web" / "index.html").read_text())
  return p


def test_one_footer_on_every_page_with_the_credits(tmp_path):
  # AOTY-29: outside main (hidden on the intro) and the intro's section, so every page has it.
  p = _shell_links(tmp_path)
  assert len(p.footers) == 1 and "main" not in p.footers[0] and "section" not in p.footers[0]
  in_footer = {href for href, tags, _ in p.links if "footer" in tags}
  assert {"https://www.last.fm/", "https://musicbrainz.org/", "https://coverartarchive.org/"} <= in_footer


def test_the_footer_links_to_support_kamp_without_third_party_code(tmp_path):
  # AOTY-111: a plain link, not Buy Me a Coffee's script, font or iframe.
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  p = _Links()
  p.feed(html)
  in_footer = {href for href, tags, _ in p.links if "footer" in tags}
  assert "https://www.buymeacoffee.com/88eyes" in in_footer
  tag = re.search(r'<a [^>]*href="https://www\.buymeacoffee\.com/88eyes"[^>]*>', html).group(0)
  assert 'target="_blank"' in tag and 'id="support-link"' in tag
  rel = re.search(r'rel="([^"]*)"', tag).group(1).split()
  assert "noopener" in rel and "noreferrer" in rel
  assert "support kamp" in html
  for third_party in ("cdnjs.cloudflare.com", "fonts.googleapis.com/css?family=Cookie", "bmc-button"):
    assert third_party not in html
  assert not re.search(r"<script[^>]+src=[^>]*buymeacoffee", html)
  bs.check_csp(html)


class _Mains(HTMLParser):
  """Each <main>'s attributes, and the id of the main each <h1> sits in."""

  def __init__(self):
    super().__init__()
    self.mains, self.h1_in, self.open = [], [], None

  def handle_starttag(self, tag, attrs):
    if tag == "main":
      self.mains.append(dict(attrs))
      self.open = dict(attrs).get("id")
    elif tag == "h1":
      self.h1_in.append(self.open)

  def handle_endtag(self, tag):
    if tag == "main":
      self.open = None


def test_every_page_has_exactly_one_visible_main(tmp_path):
  # AOTY-45: the intro is its own main, hidden until showIntro hides the poster's. Several mains
  # are fine while all but one are hidden.
  bs.build(BASE, out=tmp_path / "web")
  p = _Mains()
  p.feed((tmp_path / "web" / "index.html").read_text())
  assert [m.get("id") for m in p.mains] == ["intro", "poster"]
  assert [m.get("id") for m in p.mains if "hidden" in m] == ["intro"]  # a chart page shows the poster
  assert "intro" in p.h1_in
  # So the two are never shown together: only showIntro changes either, hiding the poster.
  js = (bs.SRC / "app.js").read_text()
  assert "poster.hidden = false" not in js and '$("intro").hidden = true' not in js
  assert re.search(r"poster\.hidden = true;\s*\$\(\"intro\"\)\.hidden = false;", js)


def test_new_bands_for_old_heads_is_in_the_top_bar_apart_from_kamp(tmp_path):
  # A primary endorsement in the header (user, 2026-11-23), never inside kamp's own nav.
  p = _shell_links(tmp_path)
  ((tags, classes),) = [(t, c) for href, t, c in p.links if href == "https://www.newbandsforoldheads.com/"]
  assert "topbar" in classes and "kampbar" not in classes and "footer" not in tags and "main" not in tags


def test_nothing_overwrites_the_credits():
  # The footer has no id, and only #footer-user is filled from script (never innerHTML).
  html, js = (bs.SRC / "index.html").read_text(), (bs.SRC / "app.js").read_text()
  assert '<footer class="credits">' in html and '$("footer")' not in js
  assert (
    'id="footer-user"' in html and "innerHTML" not in js.split("function profileLine")[1].split("\n  }\n")[0]
  )


def test_app_js_sets_up_the_switches_once_and_polls_politely():
  js = (bs.SRC / "app.js").read_text()
  assert js.count('setupSwitch("rank"') == 1 and "switchesReady" in js  # no doubled listeners
  # The share image's #1 | top 3 (AOTY-73) and square | story (AOTY-72), each set up once.
  assert js.count('setupSwitch("content"') == 1 and js.count('setupSwitch("shape"') == 1
  page = (bs.SRC / "index.html").read_text()
  # Defaults, or the card's format reads undefined.
  assert 'data-content="top1"' in page and 'data-shape="square"' in page
  assert "visibilitychange" in js and "document.hidden" in js
  assert '"content-type": "application/json"' in js  # the API refuses anything else (415)


def test_both_seam_fixes_stay():
  # M0: the root paints --bg too. AOTY-23: body never paints as one flat colour (Chrome renders flat
  # tiles and content tiles' near-black differently, so short pages showed a darker strip).
  css = (bs.SRC / "app.css").read_text()
  assert "html { background: var(--bg)" in css
  # AOTY-65: the gradient's other end is a token (themes set it 1/255 from their --bg), poster by default.
  assert "background-image: linear-gradient(var(--bg), var(--bg-seam))" in css
  assert "--bg: #0d0c12;" in css and "--bg-seam: #0d0c13;" in css


def test_the_page_loads_charts_through_the_generation_loader(tmp_path):
  # AOTY-118: every chart fetch goes through web/src/pageload.js, so a stale year never paints, and
  # it loads before app.js. The before-signup line is quiet (no new live region).
  published = bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert html.index(published["pageload.js"]) < html.index(published["app.js"])
  js = (bs.SRC / "app.js").read_text()
  assert "aotyPageLoad" in js and "createLoader(" in js and "userLoader.load(" in js
  assert '<p class="year-note" id="year-note" hidden></p>' in html


def test_the_year_picker_and_window_switch_are_in_the_shell(tmp_path):
  # AOTY-120: the picker is a plain .sheet dialog (not .preview: no 520 px width, no overflow clip), the
  # switch starts hidden, and neither adds a live region (LIVE_REGIONS is unchanged).
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert '<dialog class="sheet" id="years" aria-labelledby="years-title">' in html
  assert 'id="window-switch" role="group" aria-label="count plays" hidden>' in html
  assert html.index('id="window-switch"') < html.index('id="year-note"')  # the note takes the switch's row
  js = (bs.SRC / "app.js").read_text()
  assert "year_pick" in js  # a pick is counted


def _fn(js, name):
  """The body of app.js's function `name`, up to its closing brace at two spaces' indent."""
  start = js.index(f"function {name}(")
  return js[start : js.index("\n  }\n", start)]


def test_a_year_or_window_changes_in_place(tmp_path):
  # AOTY-130: a pick and the window switch change the page in place, not with a page load. app.js has
  # no runtime tests, so these are the wiring guards; each fails on the page-load version.
  published = bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert html.index(published["yearswitch.js"]) < html.index(published["app.js"])
  js = (bs.SRC / "app.js").read_text()
  # Both controls go through switchWindow, which pushes the new path keeping the query (?user=).
  assert "function goTo(" not in js and "aoty-focus-year" not in js
  assert js.count("switchWindow({...route, year: ") == 2
  switch = _fn(js, "switchWindow")
  assert "pushState" in switch and "${location.search}" in switch and "yearSwitch.inPlace(" in switch
  assert 'track("setPage")' in switch  # a path change, never a new page view (AOTY-38)
  assert 'addEventListener("popstate"' in js
  # Nothing outside the chart is rebuilt: the heading keeps #year-pick (so focus stays on it) ...
  head = _fn(js, "heading")
  assert head.index('$("year-pick")') < head.index("createElement(pickable")
  assert "button.firstChild.nodeValue = String(year)" in head
  # ... the old window's watcher stops, and a group's first-paint wiring runs once per page.
  assert "return {stop:" in _fn(js, "watchSync") and "userWatch.stop()" in _fn(js, "showWindow")
  paint_group = _fn(js, "paintGroup")
  assert "if (!groupWired)" in paint_group
  assert paint_group.index("if (!groupWired)") < paint_group.index('addEventListener("change"')
  # The switches stay on screen while a window has no chart, so a click must not reach a null chart.
  assert "if (!chart) return;" in _fn(js, "renderChart")
  # The before-signup move to since release is in place too (it was location.replace).
  assert "location.replace(" not in js
  css = (bs.SRC / "app.css").read_text()
  assert "#ranking.switching { opacity: .4; }" in css


def test_both_style_pickers_share_one_controller(tmp_path):
  # AOTY-128: the theme and background pickers are two web/src/stylepick.js instances, loaded before
  # app.js. app.js has no runtime tests, so this is the wiring guard: none of the duplicated state the
  # controller replaced may come back (a leftover name is a ReferenceError only an owner would hit).
  published = bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert html.index(published["stylepick.js"]) < html.index(published["app.js"])
  js = (bs.SRC / "app.js").read_text()
  assert js.count("createStylePicker(") == 2
  gone = ["savedTheme", "pickedTheme", "themeTarget", "themeSaveTimer", "bgTarget", "savedBackground",
          "pickedBackground", "bgSaveTimer", "rememberBackground", "rememberTheme", "THEME_ERRORS",
          "BACKGROUND_ERRORS", "saveTheme(", "saveBackground("]  # fmt: skip
  assert [name for name in gone if name in js] == []


def test_a_chart_still_being_checked_keeps_the_page_watching(tmp_path):
  # AOTY-133: where the watcher used to stop (idle, the dating cap, the timeout, a failure) it asks
  # firstvisit.checkingNext first, which keeps polling quietly while the chart's pending_top > 0. The
  # rule is node-tested (web/test/firstvisit.test.mjs); this is the wiring, which app.js can't test.
  js = (bs.SRC / "app.js").read_text()
  watch = _fn(js, "watchSync")
  assert "fv.checkingNext({reason, chart: current" in watch
  assert 'if (s.stage === "idle") return keepChecking("idle") || stop("");' in watch
  assert 'DATING_FOR_MS) return keepChecking("dating_cap") || stop("");' in watch
  assert 'if (current && keepChecking("timeout")) return;' in watch
  assert 'const quiet = () => { if (!keepChecking("failure")) stop(' in watch
  assert "checkingSince = fv.checkingReset(s.stage, checkingSince);" in watch
  # Quiet: it clears the banner rather than saying anything.
  keep = watch[watch.index("const keepChecking") : watch.index("const quiet")]
  assert 'say("")' in keep and "schedule(next.ms)" in keep


def test_a_chart_waiting_on_its_covers_keeps_the_page_polling(tmp_path):
  # AOTY-152: a chart written before its cover lookups carries covers_pending; the page polls every 3 s
  # (fv.coversPollMs, node-tested) until the second write lands, even where the watcher would stop: the
  # idle stage (a past year with nothing pending), the dating cap and the timeout. This is the wiring.
  js = (bs.SRC / "app.js").read_text()
  watch = _fn(js, "watchSync")
  handle = watch[watch.index("async function handle(") : watch.index("async function tick(")]
  assert "fv.coversPollMs({chart: current, now: Date.now()})" in handle
  stops = {
    "idle": 'if (s.stage === "idle") return keepChecking("idle") || stop("");',
    "dating_cap": 'if (!firstSession && Date.now() - datingSince > DATING_FOR_MS) return keepChecking("dating_cap")',
    "timeout": 'if (current && keepChecking("timeout")) return;',
  }
  for name, stop in stops.items():
    at = handle.index(stop)
    before = handle[:at].rstrip()
    # Each stop is preceded by the covers check, which clears the banner and schedules the poll.
    assert before.endswith("coversWait()) return;"), name
  wait = watch[watch.index("const coversWait") : watch.index("async function maybeRefresh")]
  assert 'say("")' in wait and "schedule(coversMs)" in wait
  assert "delay = Math.min(delay, coversMs)" in handle


def test_a_group_page_keeps_looking_while_its_window_is_created(tmp_path):
  # AOTY-136: the visit answers creating when it asked the builder for the window's chart; the page keeps
  # re-reading (group.createWatch) until the chart is there, and a year change in place starts over.
  js = (bs.SRC / "app.js").read_text()
  assert "r.body.creating && !current" in _fn(js, "visitSync")
  assert "createW = grp.createWatch(createW, !!chart, Date.now());" in _fn(js, "refreshGroup")
  assert "createW = null;" in _fn(js, "showWindow")


def test_a_long_check_offers_a_finished_year_instead_of_going_quiet(tmp_path):
  # AOTY-142: the wiring app.js can't runtime-test. The copy is the Brand Guardian's, exactly.
  js = (bs.SRC / "app.js").read_text()
  span = _fn(js, "pendingSpan")
  assert '"still checking older albums…"' in span
  link = _fn(js, "nudgeLink")
  assert (
    "is ready`" in link and '"compare with friends while you wait"' in link and "${location.search}" in link
  )
  assert "switchWindow(JSON.parse(a.dataset.route))" in js  # in place, never a page load
  assert "if (next.slow) offerNudge(lastComplete);" in _fn(js, "watchSync")
  assert "resetNudge();" in _fn(js, "showWindow")
  assert 'track("event", "checking_nudge", {offer: offer.kind});' in _fn(js, "offerNudge")
  for render in ("renderChart", "renderGroup"):
    assert "nudgeFocused()" in _fn(js, render)  # the offer keeps a keyboard user's focus across repaints
  assert 'meta[name="aoty-checking-ms"]' in js
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert "aoty-checking-ms" not in html  # a preview knob: never in a real build
  assert 'id="groups-cta" aria-labelledby="groups-cta-title" tabindex="-1"' in html


def test_a_late_chart_is_watched_not_called_a_failure(tmp_path):
  # AOTY-143: firstvisit's "late" goes into the quiet watch like "stalled", and keeps looking for as long
  # as the chart's request can still run; only a page past that (or with no sync) reaches gaveUp.
  js = (bs.SRC / "app.js").read_text()
  first = _fn(js, "watchSync")
  assert 'if (end === "stalled" || end === "late") {' in first
  assert (
    "fv.LATE_MAX_MS" in first
    and "if (Date.now() < lateUntil) { schedule(fv.CHECKING_SLOW_MS); return true; }" in first
  )


def test_a_page_with_no_chart_keeps_its_remembered_theme(tmp_path):
  # AOTY-157: with no chart the stored theme is unknown, not the default. themeForPage must repaint the
  # remembered one and must not write the default over it, or a light page flashes dark on every reload
  # while its chart is made.
  js = (bs.SRC / "app.js").read_text()
  fn = _fn(js, "themeForPage")
  unknown = fn[fn.index("if (unknown)") : fn.index("themePick.setSaved(chart &&")]
  assert "themePick.setSaved(null)" in unknown and "themePick.recall(target)" in unknown
  assert "remember(" not in unknown


def test_a_refused_group_visit_says_when_and_asks_again_once(tmp_path):
  # AOTY-158: the api answers a refused visit with retry_after; group.js's rules are node-tested
  # (retryAfterMs, waitLine, VISIT_RETRIES). This is the wiring app.js can't test: the retry is checked
  # against the page's generation (a window changed in place or a rename must never fire the old one), waits
  # for a hidden tab, is bounded, and every per-window piece of state is cleared with the window.
  js = (bs.SRC / "app.js").read_text()
  visit = _fn(js, "visitSync")
  assert "grp.retryAfterMs(r.body)" in visit and "tries >= grp.VISIT_RETRIES" in visit
  timer = visit[visit.index("visitTimer = setTimeout") :]
  assert "if (gen !== groupGen) return;" in timer and "document.hidden" in timer
  assert "visitSync(tries + 1)" in timer
  # a hidden tab's retry resumes on visibilitychange, for the same generation only
  assert "visitDue && visitDue.gen === groupGen" in js
  # a window changed in place drops the old window's wait and timer
  switch = js[js.index("groupGen++;  // nothing the old window's poller") :][:700]
  assert "clearTimeout(visitTimer)" in switch and "visitWait = visitDue = null" in switch
  # the wait reaches the sub line through the pure rule, never a hand-built string
  assert "grp.loadingLine(chart, wait, loadingNow(chart))" in _fn(
    js, "pendingSpan"
  ) and "grp.waitLine(" in _fn(js, "pendingSpan")


def test_the_caller_number_is_one_number_on_every_poll(tmp_path):
  # AOTY-160: firstvisit.callerBanner and tabTitle are node-tested. The wiring: in line, the banner shows the
  # poll's position (the one the request line and the title get) in an aria-hidden span, and the live region
  # keeps makeQueue's once-a-minute text, visually hidden then. No new live region.
  js = (bs.SRC / "app.js").read_text()
  first = _fn(js, "watchSync")
  assert 'if (position) say(place.live, "", fv.callerBanner(position)); else say(live, detail);' in first
  assert "updateFirstVisit(s, position);" in first and "fv.tabTitle(baseTitle, position, percent)" in first
  say = _fn(js, "say")
  assert 'live.classList.toggle("quiet", !!shown);' in say and "seen.hidden = !shown;" in say
  bs.build(BASE, out=tmp_path / "web")
  html = (tmp_path / "web" / "index.html").read_text()
  assert (
    '<span id="banner-shown" aria-hidden="true" hidden></span><span id="banner-msg" role="status"' in html
  )
  css = (bs.SRC / "app.css").read_text()
  assert ".banner #banner-msg.quiet {" in css


def test_the_banner_and_the_sub_line_show_one_loading_count(tmp_path):
  # AOTY-160: group.loadingCount and groupedit.rebuild are node-tested. This is the wiring app.js can't test:
  # one count per refresh, from that refresh's GET api/groups answer (else the chart's), shown by both lines;
  # neither formats total - ready or chart.waiting itself; the count never outlives its window or a rename.
  js = (bs.SRC / "app.js").read_text()
  assert "const loadingNow = chart => grp.loadingCount(chart, groupLive);" in js
  refresh = _fn(js, "refreshGroup")
  assert "groupLive = needInfo && info ? info : null;" in refresh
  assert refresh.index("groupLive = needInfo") < refresh.index(
    "paintGroup(chart)"
  )  # set before the sub line paints
  assert (
    "ge.rebuild(watch, groupLive, chart || null, Date.now(), chart ? loadingNow(chart) : null)" in refresh
  )
  for fn in ("pendingSpan", "refreshGroup", "renderGroup"):
    body = _fn(js, fn)
    assert ".total - " not in body and "still loading" not in body
  assert "chart.waiting" not in _fn(js, "pendingSpan")
  switch = js[js.index("groupGen++;  // nothing the old window's poller") :][:900]
  assert "groupLive = null;" in switch
  rename = js[js.index("const moved = !!out.id && out.id !== groupId;") :][:400]
  assert "groupLive = null;" in rename


def test_a_year_before_anyone_scrobbled_is_since_release_only(tmp_path):
  # AOTY-159: parseRoute makes such an address since release (node-tested, with its fixed point), and the
  # picker links straight there. This is the wiring app.js can't test: the window switch is hidden for
  # users and groups alike, the note says why, and the user watcher's own "you weren't scrobbling yet" note
  # (a year from 2002 on) doesn't write over it.
  js = (bs.SRC / "app.js").read_text()
  render = _fn(js, "renderWindow")
  assert "const early = w.year < years.FIRST_SCROBBLE_YEAR;" in render
  assert "const forced = early || (" in render and "sw.hidden = !page.id || forced" in render
  assert "years.FIRST_SCROBBLE_YEAR}, so this counts every play since" in render
  handle = js[js.index("async function handle(s)") :][:1800]
  assert "w.year >= years.FIRST_SCROBBLE_YEAR" in handle
  year = (bs.SRC / "year.js").read_text()
  assert "const FIRST_SCROBBLE_YEAR = 2002;" in year

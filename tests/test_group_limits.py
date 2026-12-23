"""common/groups.py's limits and the page's copies of them (AOTY-161), as test_username keeps USERNAME_RE."""

import re
from pathlib import Path

from common import groups as grp

GROUPEDIT_JS = Path(__file__).resolve().parent.parent / "web" / "src" / "groupedit.js"


def _js_const(name):
  return int(re.search(rf"const {name} = (\d+);", GROUPEDIT_JS.read_text()).group(1))


def test_the_page_has_the_same_member_cap():
  assert _js_const("MAX_MEMBERS") == grp.MAX_MEMBERS


def test_the_page_has_the_same_name_limit():
  assert _js_const("NAME_MAX") == grp.NAME_MAX

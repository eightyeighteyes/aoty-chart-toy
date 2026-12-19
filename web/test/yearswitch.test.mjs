// Changing a page's year or window in place (web/src/yearswitch.js, AOTY-130).
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const ys = require("../src/yearswitch.js");
const years = require("../src/year.js");

const NOW = Date.parse("2026-12-19T12:00:00Z");
const route = rest => years.parseRoute(rest, NOW);

test("another year or window on the same user's page is in place", () => {
  assert.equal(ys.inPlace(route("user/alice/2026"), route("user/alice/2020")), true);
  assert.equal(ys.inPlace(route("user/alice/2020"), route("user/alice/2020/all")), true);
  assert.equal(ys.inPlace(route("user/alice/2020/all"), route("user/alice/2019/all")), true);
});

test("a user's name matches in any casing (the display-name rewrite)", () => {
  assert.equal(ys.inPlace(route("user/Alice/2026"), route("user/alice/2020")), true);
});

test("groups switch in place too; a slug a rename moved does not", () => {
  assert.equal(ys.inPlace(route("group/full-house/2026"), route("group/full-house/2020/all")), true);
  assert.equal(ys.inPlace(route("group/full-house/2020"), route("group/full-house-2/2019")), false);
});

test("the same window is nothing to do", () => {
  assert.equal(ys.inPlace(route("user/alice/2020"), route("user/alice/2020")), false);
  assert.equal(ys.inPlace(route("user/alice/2020/all"), route("user/Alice/2020/all")), false);
});

test("another page, a user vs a group of the same id, or the intro is a full load", () => {
  assert.equal(ys.inPlace(route("user/alice/2020"), route("user/bob/2020")), false);
  assert.equal(ys.inPlace(route("user/alice/2020"), route("group/alice/2019")), false);
  assert.equal(ys.inPlace(route("user/alice/2020"), route("")), false);
  assert.equal(ys.inPlace(route(""), route("user/alice/2020")), false);
  assert.equal(ys.inPlace(null, route("user/alice/2020")), false);
});

test("samePage ignores the window", () => {
  assert.equal(ys.samePage(route("user/Alice/2020/all"), route("user/alice/2026")), true);
  assert.equal(ys.samePage(route("user/alice/2020"), route("user/alice/2020")), true);
  assert.equal(ys.samePage(route("user/alice/2020"), route("group/alice/2020")), false);
  assert.equal(ys.samePage(route(""), route("")), false);
});

test("a route with no name is no page", () => {
  assert.equal(ys.pageOf({kind: "user", name: "", year: 2020}), null);
  assert.deepEqual(ys.pageOf(route("user/Alice/2020")), {kind: "user", id: "alice"});
});

test("only 'album of the year' fades to the default while a window loads", () => {
  assert.equal(ys.themeWhileLoading("match1"), "default");
  for (const id of ["poster", "gabbie", "deep-purple"]) assert.equal(ys.themeWhileLoading(id), null);
});

test("the match id is the theme module's", () => {
  const th = require("../src/theme.js");
  assert.equal(ys.themeWhileLoading(th.MATCH, th.MATCH), "default");
  assert.equal(ys.themeWhileLoading(th.MATCH), "default");  // the default argument is the same id
});

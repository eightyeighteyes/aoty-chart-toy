// Group editing's pure rules (web/src/groupedit.js). Run with: node --test web/test/
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const ge = require("../src/groupedit.js");
const {checkName, answer, isOwner, rebuild, removeText, MESSAGES: MSG} = ge;
const intro = require("../src/intro.js");

test("group names collapse whitespace and keep their casing", () => {
  assert.deepEqual(checkName("  New   Bands\tfor Old Heads "), {name: "New Bands for Old Heads"});
  assert.deepEqual(checkName("日本"), {name: "日本"});  // the API asks for a slug, not the page
});

test("group names must be 1 to 60 characters with no control characters", () => {
  assert.deepEqual(checkName("   "), {error: "noName"});
  assert.deepEqual(checkName(null), {error: "noName"});
  assert.deepEqual(checkName("x".repeat(60)), {name: "x".repeat(60)});
  assert.deepEqual(checkName("x".repeat(61)), {error: "longName"});
  assert.deepEqual(checkName("a\u0007b"), {error: "noName"});
});

test("a full group says the cap, 50 since AOTY-161", () => {
  assert.equal(ge.MAX_MEMBERS, 50);
  assert.equal(MSG.full, "this group is full: 50 people is the most.");
});

test("member names reuse the intro's parser", () => {
  assert.equal(ge.MESSAGES.format, intro.MESSAGES.format);
  assert.deepEqual(intro.cleanName("https://www.last.fm/user/Bob"), {name: "bob"});
});

test("successful writes", () => {
  assert.deepEqual(answer("create", 201, {id: "crew", sync: "queued"}), {ok: true, id: "crew"});
  assert.deepEqual(answer("rename", 200, {id: "crew-two"}), {ok: true, id: "crew-two"});
  assert.deepEqual(answer("delete", 204, null), {ok: true});
  assert.deepEqual(answer("remove", 204, null), {ok: true});
  assert.deepEqual(answer("add", 201, {member: "bob", added: true, sync: "queued"}), {ok: true, member: "bob", note: ""});
  assert.deepEqual(answer("add", 201, {member: "bob", added: true, sync: "cooldown"}), {ok: true, member: "bob", note: ""});
});

test("an add that wasn't queued or was already there says so", () => {
  for (const sync of ["paused", "busy", "not_queued", "unavailable"]) {
    assert.equal(answer("add", 201, {member: "bob", added: true, sync}).note, MSG.addedLater);
  }
  assert.deepEqual(answer("add", 200, {member: "bob", added: false}), {ok: true, note: MSG.already});
});

test("refusals are told apart by their error word, not only the status", () => {
  const cases = [
    [404, {error: "unknown user"}, MSG.unknown],
    [404, {error: "no such group"}, MSG.gone],
    [400, {error: "invalid username"}, MSG.format],
    [409, {error: "cannot_add"}, MSG.cannotAdd],
    [409, {error: "full", max: ge.MAX_MEMBERS}, MSG.full],
    [409, {error: "taken"}, MSG.taken],
    [400, {error: "bad_name", max: 60}, MSG.longName],
    [400, {error: "needs_slug"}, MSG.needsSlug],
    [403, {error: "not your group"}, MSG.forbidden],
    [429, {error: "too_many_new"}, MSG.tooMany],
    [503, {error: "paused"}, MSG.paused],
    [503, {error: "busy"}, MSG.busy],
    [503, {error: "lastfm_unavailable"}, MSG.lastfm],
    [503, {error: "queue_unavailable"}, MSG.busy],
    [503, {error: "groups_unavailable"}, MSG.groupsOff],
    [503, {error: "signin_unavailable"}, MSG.signinOff],
  ];
  for (const [status, body, message] of cases) assert.equal(answer("add", status, body).message, message, body.error);
});

test("signed out and gone are flagged for the page", () => {
  assert.deepEqual(answer("rename", 401, {error: "signed_out"}), {message: MSG.signedOut, signedOut: true, gone: false});
  assert.equal(answer("delete", 404, {error: "no such group"}).gone, true);
});

test("bodiless answers fall back on the status", () => {
  assert.equal(answer("add", 429, {message: "Too Many Requests"}).message, MSG.throttled);
  assert.equal(answer("add", 401, null).signedOut, true);
  assert.equal(answer("add", 0, null).message, MSG.generic);
  assert.equal(answer("add", 415, {error: "send content-type: application/json"}).message, MSG.generic);
  assert.equal(answer("add", 502, null).message, MSG.generic);
});

test("only the owner edits, member or not", () => {
  assert.equal(isOwner("alice", {owner: "alice", members: []}), true);  // removed themselves
  assert.equal(isOwner("bob", {owner: "alice", members: ["bob"]}), false);
  assert.equal(isOwner(null, {owner: "alice"}), false);
  assert.equal(isOwner("alice", null), false);
  assert.equal(isOwner("alice", {}), false);
});

test("a rebuild is watched until the chart is newer and everyone's in", () => {
  const watch = {since: 0, before: "2026-11-24T10:00:00Z"};
  const old = {generated_at: "2026-11-24T10:00:00Z", members: ["a", "b", "c"], waiting: 0};
  const fresh = {generated_at: "2026-11-24T10:01:00Z", members: ["a", "b", "c"], waiting: 0};
  const info = (ready, waiting, unavailable = 0) => ({ready, waiting, unavailable, total: ready + waiting + unavailable});
  assert.deepEqual(rebuild(watch, info(3, 0), old, 5000), {state: "rebuilding", line: "rebuilding the chart…"});
  assert.deepEqual(rebuild(watch, info(3, 0), null, 5000).state, "rebuilding");
  // M is ready + waiting: an unavailable member is never "still loading" (AOTY-160)
  assert.deepEqual(rebuild(watch, info(2, 2, 1), fresh, 5000), {state: "loading", line: "2 of 4 still loading"});
  assert.deepEqual(rebuild(watch, info(4, 0), {...fresh, waiting: 1}, 5000), {state: "loading", line: ""});
  assert.deepEqual(rebuild(watch, null, {...fresh, waiting: 1}, 5000), {state: "loading", line: "1 of 4 still loading"});
  assert.deepEqual(rebuild(watch, info(4, 0), fresh, 5000), {state: "done", line: ""});
  // an api answer from before AOTY-160 (no waiting): the chart's count
  assert.deepEqual(rebuild(watch, {ready: 2, total: 4}, fresh, 5000), {state: "done", line: ""});
});

test("a first chart counts as rebuilt, and watching ends quietly", () => {
  const watch = {since: 0, before: null};
  const chart = {generated_at: "x", members: ["a"], waiting: 0};
  const loading = {generated_at: "x", members: [], waiting: 1};
  assert.equal(rebuild(watch, {ready: 1, waiting: 0, total: 1}, chart, 1).state, "done");
  assert.equal(rebuild(watch, {ready: 1, waiting: 0, total: 1}, null, ge.REBUILD_FOR_MS + 1).state, "timeout");
  assert.equal(rebuild(watch, {ready: 0, waiting: 1, total: 1}, loading, ge.REBUILD_FOR_MS + 1).state, "loading");
  assert.equal(rebuild(watch, {ready: 0, waiting: 1, total: 1}, loading, ge.LOADING_FOR_MS + 1).state, "timeout");
});

test("an owner removing themselves is told they keep the group", () => {
  assert.match(removeText("alice", "alice")[1], /still own/);
  assert.equal(removeText("bob", "alice")[0], "remove bob?");
});

test("each group guardrail has a friendly refusal (AOTY-53)", () => {
  assert.equal(answer("create", 503, {error: "groups_paused"}).message, MSG.groupsPaused);
  assert.equal(answer("add", 503, {error: "groups_paused"}).message, MSG.groupsPaused);
  assert.equal(answer("create", 409, {error: "too_many_groups", max: 10}).message,
               "you can have up to 10 groups. delete one to start another.");
  assert.equal(answer("create", 409, {error: "too_many_groups"}).message,
               "you can have only so many groups. delete one to start another.");
  assert.equal(answer("add", 429, {error: "too_many_adds", max: 50}).message, MSG.tooManyAdds);
  // API Gateway's own throttle has no error word: still the throttled message.
  assert.equal(answer("add", 429, {message: "Too Many Requests"}).message, MSG.throttled);
});

test("leaving says what happens and how to stop being added back (AOTY-49)", () => {
  const [title, text, yes] = ge.leaveText("Full House");
  assert.equal(title, "leave Full House?");
  assert.match(text, /add you back/);
  assert.equal(yes, "leave");
  assert.deepEqual(ge.leaveAllText(3).map(s => s.slice(0, 15)), ["leave all 3 gro", "your plays leav", "leave all"]);
});

test("the line after leaving counts what went through", () => {
  assert.equal(ge.leftLine(1, 1, "Full House"), "you left Full House.");
  assert.equal(ge.leftLine(3, 3, null), "you left 3 groups.");
  assert.equal(ge.leftLine(2, 3, null), "left 2 of 3. try again?");
});

test("a settings write's refusals use the shared messages", () => {
  assert.deepEqual(answer("settings", 200, {block_group_adds: true}), {ok: true});
  assert.equal(answer("settings", 503, {error: "groups_unavailable"}).message, MSG.groupsOff);
  assert.equal(answer("settings", 401, {error: "signed_out"}).signedOut, true);
  assert.equal(answer("settings", 0, null).message, MSG.generic);
});

test("a member leaving uses the remove answers: a gone group counts as left", () => {
  assert.deepEqual(answer("remove", 204, null), {ok: true});
  assert.equal(answer("remove", 404, {error: "no such group"}).gone, true);
});

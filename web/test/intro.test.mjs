// The intro page's pure rules (web/src/intro.js). Run with: node --test web/test/
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const {cleanName, outcome, MESSAGES, lastfmUserUrl, ownChart, makePromptShown, remember, readMine, MINE_MAX} =
  require("../src/intro.js");

// ---- "ready to see your chart?" (AOTY-110) ----

test("ownChart: built or being pressed is a chart; a bare row or unknown user isn't; a failure is unknown", () => {
  assert.equal(ownChart(200, {stage: "idle", chart_built_at: 1700000000}), true);
  for (const stage of ["queued", "reading", "building"]) assert.equal(ownChart(200, {stage, chart_built_at: null}), true, stage);
  assert.equal(ownChart(200, {stage: "idle", chart_built_at: null}), false);
  assert.equal(ownChart(200, {stage: "error", reason: "private"}), false);
  assert.equal(ownChart(404, {error: "unknown user"}), false);
  for (const [status, body] of [[0, null], [503, {}], [500, null], [200, null], [429, {}]]) {
    assert.equal(ownChart(status, body), null, String(status));
  }
});

const base = {painted: true, meLoaded: true, me: null, own: undefined, mine: [], pageUsers: ["alice"]};

test("the prompt waits for a painted chart and for api/me", () => {
  assert.equal(makePromptShown({...base, painted: false}), false);
  assert.equal(makePromptShown({...base, meLoaded: false}), false);
  assert.equal(makePromptShown(base), true);  // signed out
  assert.equal(makePromptShown({...base, me: undefined}), true);  // api/me failed: show
});

test("signed in: hidden while the own-chart check is pending and when they have one", () => {
  const me = {username: "zed"};
  assert.equal(makePromptShown({...base, me, own: undefined}), false);
  assert.equal(makePromptShown({...base, me, own: true}), false);
  assert.equal(makePromptShown({...base, me, own: false}), true);
  assert.equal(makePromptShown({...base, me, own: null}), true);  // the check failed: show
});

test("never on the visitor's own page or a group they're in, signed in or remembered", () => {
  assert.equal(makePromptShown({...base, me: {username: "Alice"}, own: false}), false);
  assert.equal(makePromptShown({...base, mine: ["alice"]}), false);
  assert.equal(makePromptShown({...base, mine: ["bob"], pageUsers: ["carol", "Bob"]}), false);
  assert.equal(makePromptShown({...base, mine: ["bob"], pageUsers: ["carol"]}), true);
  assert.equal(makePromptShown({...base, pageUsers: undefined}), true);
});

test("remembered names: newest first, no repeats, capped", () => {
  assert.deepEqual(remember([], "Alice"), ["alice"]);
  assert.deepEqual(remember(["bob", "alice"], "alice"), ["alice", "bob"]);
  let list = [];
  for (let i = 0; i < MINE_MAX + 3; i++) list = remember(list, `u${i}`);
  assert.equal(list.length, MINE_MAX);
  assert.equal(list[0], `u${MINE_MAX + 2}`);
  assert.deepEqual(remember(null, "x"), ["x"]);
});

test("a stored list that's malformed reads as none, and bad entries are dropped", () => {
  assert.deepEqual(readMine(null), []);
  assert.deepEqual(readMine("not json"), []);
  assert.deepEqual(readMine('{"a":1}'), []);
  assert.deepEqual(readMine('["alice", 3, "Bad Name", ".x", "bob"]'), ["alice", "bob"]);
});

test("names are trimmed and lowercased", () => {
  assert.deepEqual(cleanName("  AliCe "), {name: "alice"});
  assert.deepEqual(cleanName("dj_k.9-x"), {name: "dj_k.9-x"});
});

test("names may start with an underscore, as older Last.fm accounts do (AOTY-80)", () => {
  for (const name of ["_korps_", "__x", "_a_"]) assert.deepEqual(cleanName(name), {name}, name);
  assert.deepEqual(cleanName("https://www.last.fm/user/_Korps_"), {name: "_korps_"});
});

test("a leading @ is dropped", () => {
  assert.deepEqual(cleanName("@Alice"), {name: "alice"});
});

test("pasted profile links work", () => {
  for (const url of ["https://www.last.fm/user/Alice", "http://last.fm/user/alice/library",
                     "www.last.fm/user/ALICE?date=1", "last.fm/user/alice#top"]) {
    assert.deepEqual(cleanName(url), {name: "alice"}, url);
  }
  assert.deepEqual(cleanName("https://www.last.fm/user/a%2Eb"), {name: "a.b"});
});

test("empty and malformed names are caught before any request", () => {
  assert.deepEqual(cleanName(""), {error: "empty"});
  assert.deepEqual(cleanName("   "), {error: "empty"});
  assert.deepEqual(cleanName("@"), {error: "empty"});
  for (const bad of ["a b", "-smoke-", "<script>", "x".repeat(65), "-lead", ".lead", "..", "a/b"]) {
    assert.deepEqual(cleanName(bad), {error: "format"}, bad);
  }
});

test("a queued or running sync goes to the chart in Last.fm's casing", () => {
  const body = {queued: true, status: {stage: "queued", display_name: "AliCe"}};
  assert.deepEqual(outcome(202, body, "alice"), {go: "AliCe"});
  const cooldown = {queued: false, reason: "cooldown", status: {stage: "idle", display_name: "AliCe"}};
  assert.deepEqual(outcome(200, cooldown, "alice"), {go: "AliCe"});
});

test("a display name that isn't this user's is ignored", () => {
  assert.deepEqual(outcome(202, {status: {display_name: "mallory"}}, "alice"), {go: "alice"});
  assert.deepEqual(outcome(202, {status: {}}, "alice"), {go: "alice"});
  assert.deepEqual(outcome(202, null, "alice"), {go: "alice"});
});

test("a known private profile says so", () => {
  const body = {queued: false, reason: "cooldown", status: {stage: "error", reason: "private"}};
  assert.deepEqual(outcome(200, body, "alice"), {message: MESSAGES.private});
});

test("API errors map to friendly messages", () => {
  assert.deepEqual(outcome(400, {error: "invalid username"}, "x"), {message: MESSAGES.format});
  assert.deepEqual(outcome(404, {error: "unknown user"}, "x"), {message: MESSAGES.unknown});
  assert.deepEqual(outcome(503, {error: "lastfm_unavailable"}, "x"), {message: MESSAGES.lastfm});
  assert.deepEqual(outcome(503, {error: "busy"}, "x"), {message: MESSAGES.busy});
  assert.deepEqual(outcome(503, {error: "paused"}, "x"), {message: MESSAGES.paused});
  assert.deepEqual(outcome(429, {error: "too_many_new"}, "x"), {message: MESSAGES.tooMany});
  assert.deepEqual(outcome(429, {message: "Too Many Requests"}, "x"), {message: MESSAGES.throttled});
  assert.deepEqual(outcome(429, null, "x"), {message: MESSAGES.throttled});
});

test("history refusals have their own words (AOTY-163)", () => {
  assert.deepEqual(outcome(503, {error: "history_paused"}, "x"),
                   {message: "older years are taking a break right now. this year's chart still works."});
  assert.deepEqual(outcome(429, {error: "history_limit", retry_after: 2800}, "x"),
                   {message: "that's a lot of years for one hour. try again in about 47 min."});
  assert.equal(MESSAGES.historyPaused, "older years are taking a break right now. this year's chart still works.");
});

test("a paused sync for a known user still goes to their chart", () => {
  const st = {stage: "idle", display_name: "AliCe"};
  assert.deepEqual(outcome(200, {queued: false, reason: "paused", status: st}, "alice"), {go: "AliCe"});
});

test("anything else is the generic message", () => {
  for (const [status, body] of [[503, {error: "queue_unavailable"}], [503, {error: "unavailable"}],
                                [502, null], [504, null], [415, {}], [0, null]]) {
    assert.deepEqual(outcome(status, body, "x"), {message: MESSAGES.generic}, String(status));
  }
});

test("copy stays lowercase", () => {
  for (const [key, text] of Object.entries(MESSAGES)) {
    assert.equal(text, text.toLowerCase(), key);
  }
});

test("the last.fm profile link keeps the name's casing and escapes it", () => {
  assert.equal(lastfmUserUrl("AliCe"), "https://www.last.fm/user/AliCe");
  assert.equal(lastfmUserUrl("a.b_c-d"), "https://www.last.fm/user/a.b_c-d");
  assert.equal(lastfmUserUrl("x/../y?z"), "https://www.last.fm/user/x%2F..%2Fy%3Fz");
});

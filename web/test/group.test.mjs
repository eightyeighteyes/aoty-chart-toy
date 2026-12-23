// The group page's pure rules (web/src/group.js). Run with: node --test web/test/*.test.mjs
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const {rows, memberIndex, loadingLine, valid, ID_RE, retryAfterMs, waitLine, VISIT_RETRIES} = require("../src/group.js");

const ID = "abcdefghijklmnopqrstuvwxyz";
const chart = {
  version: 1, kind: "group", id: ID, top: 100, waiting: 2,
  members: ["alice", "Bob", "carol"],
  albums: [
    {album: "Shared", listeners: 3, tracks: 10, single: false, by: {0: 5, 1: 1, 2: 2}},
    {album: "Loop", listeners: 1, tracks: 2, single: false, by: {1: 40}},
    {album: "Single", listeners: 2, tracks: 1, single: true, by: {0: 9, 1: 30}},
  ],
  rankings: {listener: [[0, 0.8], [1, 20]], album: [[1, 20], [0, 0.8]], weighted: [[0, 0.267]]},
};
const names = rs => rs.map(r => r.album);

test("everyone's rankings come straight from the chart", () => {
  assert.deepEqual(names(rows(chart, "listener")), ["Shared", "Loop"]);
  assert.deepEqual(names(rows(chart, "album")), ["Loop", "Shared"]);
  assert.deepEqual(rows(chart, "weighted").map(r => r.rank), [1]);
});

test("By Listener is the default, and a saved By Track falls back to it", () => {
  assert.deepEqual(names(rows(chart, "nonsense")), ["Shared", "Loop"]);
  assert.deepEqual(names(rows(chart, "track")), ["Shared", "Loop"]);
});

test("a chart built before By Listener shows By Play until it's rebuilt", () => {
  const old = {...chart, rankings: {track: [[0, 8], [2, 39], [1, 40]], album: [[1, 20], [0, 0.8]]}};
  assert.deepEqual(names(rows(old, "listener")), ["Loop", "Shared"]);
});

test("a member re-ranks by their own album plays in every mode, singles out", () => {
  const bob = memberIndex(chart, "BOB");
  assert.equal(bob, 1);
  for (const mode of ["listener", "album", "weighted"]) {
    assert.deepEqual(names(rows(chart, mode, bob)), ["Loop", "Shared"], mode);
    assert.deepEqual(rows(chart, mode, bob).map(r => r.score), [20, 0.1], mode);
  }
});

test("ties go to the group's listeners", () => {
  const tie = {...chart, albums: [
    {album: "Few", listeners: 1, tracks: 1, single: false, by: {0: 5}},
    {album: "Many", listeners: 3, tracks: 1, single: false, by: {0: 5}},
  ]};
  assert.deepEqual(names(rows(tie, "listener", 0)), ["Many", "Few"]);
});

test("the share image's #1 is the one on screen, or null for an empty ranking", () => {
  const {top} = require("../src/group.js");
  assert.equal(top(chart, "listener").album, "Shared");
  assert.equal(top(chart, "album").album, "Loop");
  assert.equal(top(chart, "weighted").album, "Shared");
  assert.equal(top(chart, "listener", memberIndex(chart, "bob")).album, "Loop");
  const old = {...chart, rankings: {album: [[1, 20], [0, 0.8]]}};
  assert.equal(top(old, "listener").album, "Loop");  // no listener ranking yet: By Play
  assert.equal(top({...chart, rankings: {...chart.rankings, weighted: []}}, "weighted"), null);
  assert.equal(top(old, "weighted"), null);
  const silent = {...chart, members: [...chart.members, "dave"]};
  assert.equal(top(silent, "listener", 3), null);  // a member with no plays from the year
});

test("a top 3 is the first three on screen, or fewer", () => {
  const {tops} = require("../src/group.js");
  assert.deepEqual(names(tops(chart, "listener", -1, 3)), ["Shared", "Loop"]);  // only two rank
  assert.deepEqual(names(tops(chart, "album", -1, 3)), ["Loop", "Shared"]);
  assert.deepEqual(names(tops(chart, "weighted", -1, 3)), ["Shared"]);
  assert.deepEqual(names(tops(chart, "listener", memberIndex(chart, "bob"), 3)), ["Loop", "Shared"]);
  const many = {...chart, rankings: {...chart.rankings, album: [[1, 20], [0, 0.8], [2, 0.5], [0, 0.1]]}};
  assert.deepEqual(names(tops(many, "album", -1, 3)), ["Loop", "Shared", "Single"]);
});

test("unknown names are everyone", () => {
  assert.equal(memberIndex(chart, "nobody"), -1);
  assert.equal(memberIndex(chart, ""), -1);
});

test("the loading line counts members still syncing", () => {
  assert.equal(loadingLine(chart), "2 of 5 still loading");
  assert.equal(loadingLine({...chart, waiting: 0}), "");
});

test("a refused visit's wait joins the loading line, and only while something is loading", () => {
  const wait = waitLine(1_000_000 + 12 * 60000 - 1, 1_000_000);
  assert.equal(wait, "the next sync starts in about 12 min");
  assert.equal(loadingLine(chart, wait), "2 of 5 still loading · the next sync starts in about 12 min");
  assert.equal(loadingLine({...chart, waiting: 0}, wait), "");
});

// AOTY-160: the banner (groupedit.rebuild) and the sub line said different numbers on one refresh: the
// api's total - ready (14 of 22, unavailable members counted as loading) against the chart's waiting
// (10 of 18). Now both read one count: the api's when this refresh fetched it, else the chart's.
test("the banner and the sub line say the same N of M on one refresh", () => {
  const {loadingCount} = require("../src/group.js");
  const ge = require("../src/groupedit.js");
  const built = {members: Array.from({length: 8}, (_, i) => `m${i}`), waiting: 10, unavailable: 4,
                 generated_at: "2026-12-22T12:00:00Z"};
  const watch = {since: 0, before: "2026-12-22T11:00:00Z"};
  const info = {ready: 8, total: 22, waiting: 10, unavailable: 4};
  // positive control: what the banner said before, from total - ready
  assert.equal(`${info.total - info.ready} of ${info.total} still loading`, "14 of 22 still loading");
  for (const [live, want] of [[info, "10 of 18 still loading"], [null, "10 of 18 still loading"],
                              [{...info, ready: 15, waiting: 3}, "3 of 18 still loading"]]) {  // fmt: skip
    const count = loadingCount(built, live);
    const sub = loadingLine(built, "", count);
    assert.equal(sub, want);
    assert.equal(ge.rebuild(watch, live, built, 1000, count).line, sub);
  }
  // an api answer from before AOTY-160 (no waiting) falls back to the chart's count
  assert.deepEqual(loadingCount(built, {ready: 8, total: 22}), {waiting: 10, of: 18});
  // the api says nobody's waiting but the chart hasn't caught up: nothing to say, and the watch goes on
  const caughtUp = loadingCount(built, {...info, ready: 18, waiting: 0});
  assert.equal(loadingLine(built, "", caughtUp), "");
  assert.deepEqual(ge.rebuild(watch, info, built, 1000, caughtUp), {state: "loading", line: ""});
});

test("waitLine rounds up, says an hour at an hour, and is empty once it has passed", () => {
  const now = 5_000_000;
  assert.equal(waitLine(now + 1, now), "the next sync starts in about a minute");
  assert.equal(waitLine(now + 60000, now), "the next sync starts in about a minute");
  assert.equal(waitLine(now + 60001, now), "the next sync starts in about 2 min");
  assert.equal(waitLine(now + 59 * 60000, now), "the next sync starts in about 59 min");
  assert.equal(waitLine(now + 3600000, now), "the next sync starts in about an hour");
  assert.equal(waitLine(now, now), "");
  assert.equal(waitLine(now - 1, now), "");
  assert.equal(waitLine(undefined, now), "");
});

test("retryAfterMs clamps the wait, adds at most a tenth, and a second of slack", () => {
  const refused = s => ({queued: 0, reason: "cooldown", why: "spacing", retry_after: s});
  assert.equal(retryAfterMs(refused(100), () => 0), 101000);
  assert.equal(retryAfterMs(refused(100), () => 1), 111000);  // never more than a tenth over
  assert.equal(retryAfterMs(refused(1), () => 0), 6000);  // at least 5 s
  assert.equal(retryAfterMs(refused(999999), () => 0), 3601000);  // at most an hour
  assert.equal(retryAfterMs(refused(100)) >= 101000 && retryAfterMs(refused(100)) <= 111000, true);
});

test("only a refusal that names a wait is retried", () => {
  assert.equal(retryAfterMs(null), null);
  assert.equal(retryAfterMs({queued: 3}), null);  // it queued: nothing to wait for
  assert.equal(retryAfterMs({queued: 0, reason: "paused"}), null);  // pause_syncs says nothing about when
  assert.equal(retryAfterMs({queued: 0, retry_after: "soon"}), null);
  assert.equal(retryAfterMs({queued: 0, reason: "cooldown"}), null);  // an older api
  assert.equal(VISIT_RETRIES, 2);  // the page never loops on a guard that keeps refusing
});

test("a visit refused for history says so, and nothing else does (AOTY-163)", () => {
  const {visitNote} = require("../src/group.js");
  assert.equal(visitNote({queued: 0, reason: "history_paused"}),
               "older years are taking a break right now. this year's chart still works.");
  assert.equal(retryAfterMs({queued: 0, reason: "history_paused"}), null);  // no wait: never retried
  for (const body of [null, {queued: 0, reason: "paused"}, {queued: 2}, {queued: 0, reason: "cooldown", retry_after: 9}]) {
    assert.equal(visitNote(body), "");
  }
});

test("only this group's chart is accepted", () => {
  assert.ok(valid(chart, ID));
  assert.ok(!valid({...chart, id: "zzzzzzzzzzzzzzzzzzzzzzzzzz"}, ID));
  assert.ok(!valid({...chart, kind: "user"}, ID));
  assert.ok(ID_RE.test(ID) && ID_RE.test("the-server") && !ID_RE.test("../users"));
  assert.ok(!ID_RE.test("-edge") && !ID_RE.test("edge-") && !ID_RE.test("Caps"));
});

test("checking lines: top albums first, then deep cuts on groups only, never a number", () => {
  const {checkingLine} = require("../src/group.js");
  assert.equal(checkingLine({kind: "group", pending: 900, pending_top: 3}), "still checking…");
  assert.equal(checkingLine({kind: "group", pending: 900, pending_top: 0}), "still counting deep cuts…");
  assert.equal(checkingLine({kind: "group", pending: 0, pending_top: 0}), "");
  assert.equal(checkingLine({pending: 900, pending_top: 2}), "still checking your top albums…");
  assert.equal(checkingLine({pending: 900, pending_top: 0}), "");  // a user's cold tail: quiet
  assert.equal(checkingLine({pending: 900}), "");  // a chart built before pending_top
});

test("after a visit's syncs, the page keeps looking while members sync, then a grace, then stops", () => {
  const {syncWatch, SYNC_GRACE_MS, SYNC_WATCH_MAX_MS} = require("../src/group.js");
  const t0 = 1_000_000;
  let w = syncWatch(null, undefined, t0);  // started on the POST: the record isn't re-read yet
  assert.deepEqual(w, {since: t0, lastBusy: t0});
  w = syncWatch(w, {syncing: 3}, t0 + 60000);
  assert.equal(w.lastBusy, t0 + 60000);
  w = syncWatch(w, {syncing: 0}, t0 + 120000);  // all finished: one more look for the build
  assert.ok(w);
  assert.equal(syncWatch(w, {syncing: 0}, t0 + 60000 + SYNC_GRACE_MS), null);
  assert.equal(syncWatch(null, {syncing: 0}, t0) !== null, true);  // grace from the start
});

test("a sync watch never outlives its cap, even with a member stuck as syncing", () => {
  const {syncWatch, SYNC_WATCH_MAX_MS} = require("../src/group.js");
  let w = syncWatch(null, {syncing: 1}, 0);
  for (let t = 60000; t < SYNC_WATCH_MAX_MS; t += 60000) w = syncWatch(w, {syncing: 1}, t);
  assert.ok(w);
  assert.equal(syncWatch(w, {syncing: 1}, SYNC_WATCH_MAX_MS), null);
});

// ---- AOTY-122's positive control ----

test("a member's view of a since-release group chart is their own chart's order", async () => {
  // Built by tests/test_chart_handler.py from the same stores as the member's own chart (chart_core).
  const {readFile} = await import("node:fs/promises");
  const f = JSON.parse(await readFile(new URL("./fixtures/group_since_release.json", import.meta.url), "utf8"));
  const who = memberIndex(f.group, f.member);
  assert.ok(who >= 0);
  assert.deepEqual(rows(f.group, "album", who).map(r => r.album), f.expected);
  // and the control fails when it should: another member's view isn't alice's order
  assert.notDeepEqual(rows(f.group, "album", memberIndex(f.group, "bob")).map(r => r.album), f.expected);
});

// ---- a window being created (AOTY-136) ----

test("createWatch keeps a page with no chart looking, backing off, until the chart or 15 minutes", () => {
  const g = require("../src/group.js");
  let w = g.createWatch(null, false, 0);
  assert.deepEqual(w, {since: 0, ms: 5000});
  w = g.createWatch(w, false, 5000);
  assert.equal(w.ms, 7500);
  for (let t = 0; t < 20; t++) w = g.createWatch(w, false, 10000 + t);
  assert.equal(w.ms, g.CREATE_MAX_MS);
  assert.equal(g.createWatch(w, true, 20000), null);  // the chart arrived
  assert.equal(g.createWatch(w, false, g.CREATE_WATCH_MAX_MS), null);  // the time is up
});

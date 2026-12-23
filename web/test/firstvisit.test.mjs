// The banner's and first visit's pure rules (web/src/firstvisit.js). Run with: node --test web/test/
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const {isFirstVisit, describe, makeProgress, soFar, firstVisitEnd, endMessage, makeQueue, waitText, queueLines,
       tabTitle, refusal, wallSources, queuedPollMs, wallRows, drift} = require("../src/firstvisit.js");

const reading = (done, total, scrobbles = 0) => ({stage: "reading", weeks: {done, total}, scrobbles});
const dating = (checked, total, hits = 0) => ({stage: "dating", albums: {checked, total, hits}});

test("no chart, or a chart that ranks nothing, is a first visit", () => {
  assert.equal(isFirstVisit(null), true);
  assert.equal(isFirstVisit({rankings: {album: []}}), true);
  assert.equal(isFirstVisit({rankings: {album: [[0, 9]]}}), false);
  // By Play is the one ranking (AOTY-63): a chart whose only ranked albums are singles ranks nothing.
  assert.equal(isFirstVisit({rankings: {track: [[0, 9]], album: []}}), true);
  assert.equal(isFirstVisit({}), true);
});

test("the returning banner is unchanged", () => {
  assert.deepEqual(describe(reading(3, 4)), ["Checking for new scrobbles…", "3 of 4 weeks"]);
  assert.deepEqual(describe({stage: "building", new_plays: 1200}), ["+1,200 new plays · updating chart", ""]);
  assert.deepEqual(describe(dating(5, 10)), ["Checking release years…", "5 of 10 albums"]);
  assert.deepEqual(describe({stage: "idle"}), ["", ""]);
});

test("the live text changes only with the stage and each quarter", () => {
  const p = makeProgress();
  const lives = [];
  for (const s of [{stage: "queued"}, reading(0, 47), reading(5, 47), reading(11, 47), reading(12, 47),
                   reading(24, 47), reading(36, 47), reading(47, 47), {stage: "building"}, dating(0, 600)]) {
    const {live} = p(s);
    if (lives.at(-1) !== live) lives.push(live);
  }
  assert.deepEqual(lives, [
    "waiting for a turn to read your scrobbles",
    "reading your scrobbles",
    "reading your scrobbles · a quarter of the way",
    "reading your scrobbles · halfway",
    "reading your scrobbles · three quarters of the way",
    "sorting your albums",
    "checking release years",
  ]);
});

test("the numbers are readable and never fake-precise", () => {
  const p = makeProgress();
  assert.equal(p(reading(24, 47, 8412)).detail, "24 of 47 weeks · 8,412 plays · about a minute in all");
  assert.equal(p(dating(212, 640)).detail, "212 of 640 albums");
});

test("a retried sync that recounts its weeks never shows progress going backwards", () => {
  const p = makeProgress();
  p(reading(16, 47, 5000));
  const after = p(reading(0, 31, 5000));  // the retry: 31 weeks left, done back to 0
  assert.equal(after.detail, "16 of 47 weeks · 5,000 plays · about a minute in all");
  assert.equal(after.live, "reading your scrobbles · a quarter of the way");
  assert.equal(p(reading(20, 31, 9000)).detail, "20 of 31 weeks · 9,000 plays · about a minute in all");
});

test("a stage that reads as an earlier one for a poll doesn't step back", () => {
  const p = makeProgress();
  p(dating(10, 100));
  assert.equal(p(reading(47, 47)).live, "checking release years");
});

test("the running stats name the most played album so far", () => {
  assert.equal(soFar({so_far: {albums: 1204, top: {artist: "Band", album: "LP", plays: 61}}}),
               "albums found so far: 1,204 · most played: LP by Band (61 plays)");
  assert.equal(soFar({so_far: {albums: 1, top: {artist: "A", album: "B", plays: 1}}}),
               "albums found so far: 1 · most played: B by A (1 play)");
  assert.equal(soFar({}), "");
});

test("a first visit with every album checked and none from the year ends", () => {
  assert.equal(firstVisitEnd({stage: "idle", albums: {checked: 40, total: 40, hits: 0}}), "none");
  assert.match(endMessage("none", 2026, {scrobbles: 900})[1], /900 plays .* none came out in 2026/);
});

test("a first visit whose chart stopped rebuilding, or that ran out of time, is stalled", () => {
  assert.equal(firstVisitEnd({stage: "idle", albums: {checked: 10, total: 40, hits: 0}}), "stalled");
  assert.equal(firstVisitEnd(dating(10, 40), true), "stalled");
  assert.equal(endMessage("stalled", 2026)[0], "still checking release years");
  assert.equal(endMessage("stalled", 2026)[1],
               "this one's taking longer than usual. it's still going, and this page will catch up on its own.");
});

test("no waiting copy tells people to leave (AOTY-79)", () => {
  const lines = queueLines(5, "https://kamp.fm/toys/aoty/user/alice", 600);
  const waiting = [lines.caller, lines.link, lines.wait, ...endMessage("stalled", 2026)];
  for (const text of waiting) assert.doesNotMatch(text, /close the tab|come back|while you're away|leave/i, text);
});

test("a first visit still on its way keeps waiting, including a reopen at 0 hits", () => {
  assert.equal(firstVisitEnd(reading(3, 47)), null);
  assert.equal(firstVisitEnd({stage: "building"}), null);
  assert.equal(firstVisitEnd(dating(0, 640)), null);
  assert.equal(firstVisitEnd({stage: "idle", albums: {checked: null, total: null, hits: null}}), null);
});

// ---- the queue (AOTY-26) ----------------------------------------------------------------

const queued = (position, wait_s) => ({stage: "queued", queue: wait_s ? {position, wait_s} : {position}});

test("the place in line only goes down", () => {
  const q = makeQueue();
  assert.equal(q(queued(37), 0).position, 37);
  assert.equal(q(queued(40), 1000).position, 37);  // approximate positions can wobble upward
  assert.equal(q(queued(12), 2000).position, 12);
  assert.equal(q({stage: "queued"}, 3000).position, 12);  // a poll without a position keeps it
});

test("no position until the status has one", () => {
  const q = makeQueue();
  assert.deepEqual(q({stage: "queued"}, 0), {position: null, live: ""});
  assert.equal(q(reading(1, 4), 0).position, null);
});

test("position changes are announced at most once a minute", () => {
  const q = makeQueue();
  assert.equal(q(queued(37), 0).live, "you're caller #37 in line");
  assert.equal(q(queued(30), 30_000).live, "you're caller #37 in line");  // too soon: unchanged
  assert.equal(q(queued(29), 60_000).live, "you're caller #29 in line");
  assert.equal(q(queued(29), 200_000).live, "you're caller #29 in line");
});

test("the request line's words", () => {
  const lines = queueLines(1234, "https://kamp.fm/toys/aoty/user/AliCe", 0);
  assert.equal(lines.caller, "you're caller #1,234. the dj is spinning other people's years first.");
  assert.equal(lines.link, "this page is yours: kamp.fm/toys/aoty/user/AliCe. "
      + "stay put: it starts the moment you're up.");
  // app.js splits the line on the shown address to make it its own element: it appears once.
  assert.equal(lines.link.split("kamp.fm/toys/aoty/user/AliCe").length, 2);
  assert.equal(lines.wait, "");
  assert.equal(queueLines(3, "x", 700).wait, "about 12 minutes");
});

test("waits round up and say nothing without an estimate", () => {
  assert.equal(waitText(undefined), "");
  assert.equal(waitText(0), "");
  assert.equal(waitText(30), "about a minute");
  assert.equal(waitText(61), "about 2 minutes");
});

test("the tab title shows the place in line, then the reading progress", () => {
  const base = "alice's albums of the year 2026 · a kamp toy";
  assert.equal(tabTitle(base, 12, null), `(#12) ${base}`);
  assert.equal(tabTitle(base, null, 64), `(64%) ${base}`);
  assert.equal(tabTitle(base, null, 0), `(0%) ${base}`);
  assert.equal(tabTitle(base, null, null), base);
});

test("the tab title formats the place in line as the request line does", () => {
  const base = "alice's albums of the year 2026 · a kamp toy";
  assert.equal(tabTitle(base, 1234, null), `(#1,234) ${base}`);
});

// AOTY-160: the request line, the banner and the tab title show one number on every poll. The live region
// still changes at most once a minute (the old banner showed it, so the banner lagged the other two).
test("request line, banner and tab title show the same caller number on every poll", () => {
  const {callerBanner} = require("../src/firstvisit.js");
  const q = makeQueue();
  const number = text => text.match(/#([\d,]+)/)[1];
  let lagged = false;
  for (const [p, at] of [[37, 0], [30, 30_000], [29, 60_000], [1234, 61_000]]) {
    const place = q(queued(p), at);
    const shown = [callerBanner(place.position), queueLines(place.position, "x", 0).caller,
                   tabTitle("t", place.position, null)].map(number);
    assert.equal(new Set(shown).size, 1, `poll at ${at} ms: ${shown}`);
    if (number(place.live) !== shown[0]) lagged = true;  // the old banner: the once-a-minute text
  }
  assert.ok(lagged, "positive control: the live region's text lags the shown number");
  assert.equal(callerBanner(1234), "you're caller #1,234 in line");
});

test("progress reports a forward-only percent while reading", () => {
  const p = makeProgress();
  assert.equal(p({stage: "queued"}).percent, null);
  assert.equal(p(reading(16, 47)).percent, 34);
  assert.equal(p(reading(2, 40)).percent, 34);  // a retry recounting its weeks doesn't go back
  assert.equal(p({stage: "building"}).percent, null);
});

test("capacity refusals have their own words, and anything else is null", () => {
  assert.equal(refusal(503, {error: "paused"})[0], "we're at capacity right now");
  assert.equal(refusal(503, {error: "busy"})[0], "lots of charts are being made right now");
  assert.equal(refusal(429, {error: "too_many_new"})[0], "that's a lot of new names from here");
  assert.equal(refusal(429, {message: "Too Many Requests"})[0], "lots of people are making charts right now");
  assert.equal(refusal(503, {error: "lastfm_unavailable"})[0], "last.fm isn't answering right now");  // AOTY-81
  assert.equal(refusal(503, {error: "unavailable"}), null);
  assert.equal(refusal(500, null), null);
  for (const [status, error] of [[503, "paused"], [503, "busy"], [503, "lastfm_unavailable"], [429, "too_many_new"],
                                 [429, null]]) {
    const [title, text] = refusal(status, {error});
    assert.equal(title, title.toLowerCase());
    assert.equal(text, text.toLowerCase());
  }
});

test("history refusals say why, and how long a limit lasts (AOTY-163)", () => {
  assert.deepEqual(refusal(503, {error: "history_paused"}),
                   ["older years are taking a break right now", "this year's chart still works."]);
  assert.deepEqual(refusal(429, {error: "history_limit", retry_after: 2800}),
                   ["that's a lot of years for one hour", "try again in about 47 min."]);
  assert.equal(refusal(429, {error: "history_limit", retry_after: 61})[1], "try again in about 2 min.");
  assert.equal(refusal(429, {error: "history_limit", retry_after: 1})[1], "try again in about 1 min.");
  // No usable wait: the hour is the most it can be.
  assert.equal(refusal(429, {error: "history_limit"})[1], "try again in about 60 min.");
});

test("the wall tries each cover's art then its fallbacks, and leaves out covers with no art", () => {
  const wall = [
    {artist: "A", album: "One", art: "https://x/1.jpg", fallbacks: ["https://x/1b.jpg", "https://caa/1"]},
    {artist: "B", album: "Two", art: "", fallbacks: []},  // no cover: never a name tile on the wall
    {artist: "C", album: "Three", art: "https://x/3.jpg"},  // no fallbacks field
    null, "junk", {artist: "D", art: 7},
  ];
  assert.deepEqual(wallSources(wall), [
    ["https://x/1.jpg", "https://x/1b.jpg", "https://caa/1"],
    ["https://x/3.jpg"],
  ]);
});

test("the wall fetches each URL once", () => {
  const wall = [
    {art: "https://x/1.jpg", fallbacks: ["https://x/1.jpg", "https://caa/1"]},  // repeats itself
    {art: "https://x/1.jpg", fallbacks: []},  // the same album twice
    {art: "https://x/2.jpg", fallbacks: ["https://caa/1", "https://caa/2"]},  // a shared fallback
  ];
  assert.deepEqual(wallSources(wall), [["https://x/1.jpg", "https://caa/1"], ["https://x/2.jpg", "https://caa/2"]]);
  assert.deepEqual(wallSources(undefined), []);
});

test("the in-line poll goes by place: normal near the front, slower in a short line, slowest in a crowd", () => {
  const q = position => ({stage: "queued", queue: {position}});
  const mid = () => 0.5;
  assert.equal(queuedPollMs(q(1), mid), null);  // caller #1: the sync is seconds away
  assert.equal(queuedPollMs(q(2), mid), null);
  assert.equal(queuedPollMs(q(3), mid), 9000);
  assert.equal(queuedPollMs(q(10), mid), 9000);
  assert.equal(queuedPollMs(q(11), mid), 22500);
  assert.equal(queuedPollMs(q(500), () => 1), 25000);
  // Queued with no place (counters unreadable), or not queued at all: the normal back-off.
  assert.equal(queuedPollMs({stage: "queued"}, mid), null);
  assert.equal(queuedPollMs({stage: "reading", queue: {position: 40}}, mid), null);
  assert.equal(queuedPollMs(null, mid), null);
});

test("the wall gets one row for a handful of covers, then up to four", () => {
  assert.equal(wallRows(0), 1);
  assert.equal(wallRows(8), 1);
  assert.equal(wallRows(9), 1);
  assert.equal(wallRows(16), 2);
  assert.equal(wallRows(31), 3);
  assert.equal(wallRows(60), 4);
  assert.equal(wallRows(500), 4);
  assert.equal(wallRows("junk"), 1);
});

test("each row drifts at its own pace, neighbours opposite ways", () => {
  const rows = [0, 1, 2, 3].map(drift);
  assert.deepEqual(rows.map(r => r.reverse), [false, true, false, true]);
  assert.equal(new Set(rows.map(r => r.seconds)).size, 4);  // no two rows in step
  assert.ok(rows.every(r => r.seconds >= 40 && r.seconds <= 90));  // slow
  assert.deepEqual(drift(4), {seconds: rows[0].seconds, reverse: false});
});

test("a past year's none end names that year and doesn't ask for this year's records (AOTY-118)", () => {
  const [title, text] = endMessage("none", 2015, {scrobbles: 40}, true);
  assert.equal(title, "no 2015 albums here yet");
  assert.ok(text.includes("none came out in 2015") && !text.includes("this year's records"));
  assert.ok(endMessage("none", 2026, {scrobbles: 40})[1].includes("this year's records"));
});

// ---- keep checking (AOTY-133) ----

const checking = {pending_top: 3};
const T0 = 1_000_000;
const fv = require("../src/firstvisit.js");

test("a chart still being checked keeps the page watching quietly from idle, the dating cap and the timeout", () => {
  for (const reason of ["idle", "dating_cap", "timeout"]) {
    assert.deepEqual(fv.checkingNext({reason, chart: checking, since: null, now: T0}), {ms: 30000, since: T0, slow: false});
  }
});

test("nothing left to check, or no chart, stops", () => {
  for (const chart of [null, {pending_top: 0}, {}]) {  // {}: a chart from before pending_top
    assert.equal(fv.checkingNext({reason: "idle", chart, since: null, now: T0}), null);
  }
});

test("after 30 minutes checking slows to every 5 minutes instead of stopping (AOTY-142)", () => {
  const next = fv.checkingNext({reason: "idle", chart: checking, since: T0, now: T0 + fv.CHECKING_FOR_MS - 1});
  assert.deepEqual(next, {ms: fv.CHECKING_POLL_MS, since: T0, slow: false});
  assert.deepEqual(fv.checkingNext({reason: "idle", chart: checking, since: T0, now: T0 + fv.CHECKING_FOR_MS}),
                   {ms: fv.CHECKING_SLOW_MS, since: T0, slow: true});
  assert.equal(fv.checkingNext({reason: "idle", chart: {pending_top: 0}, since: T0, now: T0 + 1e9}), null);
  assert.equal(fv.checkingNext({reason: "idle", chart: checking, since: T0, now: T0 + 20000, forMs: 20000}).slow, true);
});

test("a failure is quiet only once checking has started", () => {
  assert.equal(fv.checkingNext({reason: "failure", chart: checking, since: null, now: T0}), null);
  assert.deepEqual(fv.checkingNext({reason: "failure", chart: checking, since: T0, now: T0 + 5}), {ms: 30000, since: T0, slow: false});
  assert.equal(fv.checkingNext({reason: "failure", chart: {pending_top: 0}, since: T0, now: T0 + 5}), null);
});

test("an unknown reason never keeps polling", () => {
  assert.equal(fv.checkingNext({reason: "not_found", chart: checking, since: T0, now: T0}), null);
});

test("a sync moving again starts the checking clock over; idle and dating keep it", () => {
  for (const stage of ["queued", "reading", "building", "error"]) assert.equal(fv.checkingReset(stage, T0), null);
  for (const stage of ["idle", "dating"]) assert.equal(fv.checkingReset(stage, T0), T0);
});

// ---- the offer after 30 minutes (AOTY-142) ----

test("the offer is the nearest finished year, same window first, never the page's own year", () => {
  const complete = [{year: 2015, all: false}, {year: 2019, all: false}, {year: 2019, all: true},
                    {year: 2021, all: true}, {year: 2023, all: false}];
  assert.deepEqual(fv.nudgeOffer({complete, year: 2020, all: false}), {kind: "year", year: 2019, all: false});
  assert.deepEqual(fv.nudgeOffer({complete, year: 2020, all: true}), {kind: "year", year: 2021, all: true});
  assert.deepEqual(fv.nudgeOffer({complete, year: 2019, all: true}), {kind: "year", year: 2021, all: true});
  assert.deepEqual(fv.nudgeOffer({complete: [{year: 2019, all: false}, {year: 2021, all: false}], year: 2020, all: false}),
                   {kind: "year", year: 2021, all: false});  // a tie goes to the newer
  // Only the other window finished: linked anyway.
  assert.deepEqual(fv.nudgeOffer({complete: [{year: 2018, all: true}], year: 2020, all: false}),
                   {kind: "year", year: 2018, all: true});
});

test("with no finished year, the groups prompt if it's on show, else nothing", () => {
  assert.deepEqual(fv.nudgeOffer({complete: [{year: 2020, all: true}], year: 2020, all: false, groupsPrompt: true}),
                   {kind: "groups"});
  assert.equal(fv.nudgeOffer({complete: [], year: 2020, all: false}), null);
  assert.equal(fv.nudgeOffer({complete: undefined, year: 2020, all: false}), null);
});

// ---- a chart that's only late (AOTY-143) ----

test("a finished sync with no chart yet is a late chart, not a failed one", () => {
  const now = 1_800_000_000_000;
  const done = {stage: "idle", albums: {checked: null, total: null}, finished_at: now / 1000 - 600};
  assert.equal(fv.firstVisitEnd(done, false, now), "late");
  assert.deepEqual(fv.endMessage("late", 2012, done), ["making your chart",
    "it's taking longer than usual. it's still going, and this page will catch up on its own."]);
  // Past the chart request's lifetime it's no longer coming: no end, so the page's gaveUp says so.
  assert.equal(fv.firstVisitEnd({...done, finished_at: now / 1000 - 6 * 3600 - 1}, false, now), null);
  // No finished sync at all: not late either.
  assert.equal(fv.firstVisitEnd({...done, finished_at: null}, false, now), null);
});

test("a watch that times out while the chart is still being built is late, not stalled", () => {
  const building = {stage: "building", albums: {total: null}, finished_at: 1};
  assert.equal(fv.firstVisitEnd(building, true), "late");
  assert.equal(fv.firstVisitEnd({stage: "dating", albums: {total: 10, checked: 4}}, true), "stalled");
});

// ---- a since-release window's own totals (AOTY-146) ----

test("a since-release window ends on its own chart's totals, never its slowest year's", () => {
  // The shapes api_core.window_status sends: years {done, total}, summed scrobbles, no so_far.
  const now = 1_800_000_000_000;
  const win = (albums) => ({stage: "idle", years: {done: 3, total: 3}, scrobbles: 23, albums,
                            finished_at: now / 1000 - 600, chart_built_at: now / 1000 - 300});
  // No window totals yet (a row built before AOTY-146, or a build older than a year's sync): late.
  assert.equal(fv.firstVisitEnd(win({checked: null, total: null, hits: null}), false, now), "late");
  // Every album in the window checked, none dated X: a true "none", reading the whole window's plays.
  const none = win({checked: 4, total: 4, hits: 0});
  assert.equal(fv.firstVisitEnd(none, false, now), "none");
  assert.match(fv.endMessage("none", 2024, none, true)[1], /we read 23 plays .* none came out in 2024\.$/);
  // Something dated X: no end, the chart paints.
  assert.equal(fv.firstVisitEnd(win({checked: 4, total: 4, hits: 1}), false, now), null);
  // Still checking the window's albums: stalled, which keeps watching.
  assert.equal(fv.firstVisitEnd(win({checked: 2, total: 4, hits: 0}), false, now), "stalled");
  // No so_far on a window: the panel's so-far line is empty.
  assert.equal(fv.soFar(none), "");
});

// ---- covers on their way (AOTY-152) ----

const BUILT = "2026-12-20T12:00:00Z";
const builtMs = Date.parse(BUILT);

test("a chart written before its covers keeps the page polling every 3 s", () => {
  const chart = {covers_pending: true, generated_at: BUILT};
  assert.equal(fv.coversPollMs({chart, now: builtMs + 1000}), 3000);
  assert.equal(fv.COVERS_POLL_MS, 3000);
  assert.equal(fv.coversPollMs({chart, now: builtMs + fv.COVERS_WAIT_MS - 1}), 3000);
});

test("covers polling stops 3 minutes after the chart was built, so a stuck flag costs nothing later", () => {
  const chart = {covers_pending: true, generated_at: BUILT};
  assert.equal(fv.COVERS_WAIT_MS, 180000);
  assert.equal(fv.coversPollMs({chart, now: builtMs + fv.COVERS_WAIT_MS}), null);
  assert.equal(fv.coversPollMs({chart, now: builtMs + 86400000}), null);  // a later visit to a dead build's chart
});

test("no flag, no chart, or no readable build time means no covers polling", () => {
  for (const chart of [null, {generated_at: BUILT}, {covers_pending: false, generated_at: BUILT},
                       {covers_pending: true}, {covers_pending: true, generated_at: "soon"}]) {
    assert.equal(fv.coversPollMs({chart, now: builtMs + 1000}), null);
  }
});

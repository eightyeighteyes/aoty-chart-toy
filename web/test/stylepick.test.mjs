// The theme and background pickers' shared controller (web/src/stylepick.js, AOTY-128).
// Each rule here is one app.js had twice before (saveTheme/saveBackground and friends).
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const {createStylePicker} = require("../src/stylepick.js");

function memStorage({blocked = false} = {}) {
  const m = new Map();
  const guard = () => { if (blocked) throw new Error("SecurityError"); };
  return {
    getItem: k => (guard(), m.has(k) ? m.get(k) : null),
    setItem: (k, v) => (guard(), m.set(k, v)),
    removeItem: k => (guard(), m.delete(k)),
    map: m,
  };
}

// A picker of one kind, with every callback recorded, timers by hand and an api that answers on cue.
function make(kind, {answers = [], blocked = false} = {}) {
  const log = [], posts = [], timers = [];
  const storage = memStorage({blocked});
  const picker = createStylePicker({
    fallback: kind === "theme" ? "poster" : "none",
    storageKey: t => `aoty-${kind}:${t.kind}:${t.id}`,
    savePath: t => `${t.kind}s/${t.id}/${kind}`,
    body: id => ({[kind]: id}),
    apiCall: async (method, path, body) => {
      posts.push({method, path, body});
      return answers.shift() || {status: 200, body: {}};
    },
    saveMs: () => 800,
    onRollback: saved => log.push(["rollback", saved]),
    onSaved: id => log.push(["saved", id]),
    say: (text, opts) => log.push(["say", text, opts || null]),
    track: id => log.push(["track", id]),
    onSignedOut: () => log.push(["signed out"]),
    errors: {signed_out: "sign in again", not_owner: "not yours"},
    failText: "couldn't save",
    savedText: "saved. everyone sees it now.",
    storage,
    setTimeout: (f, ms) => (timers.push({f, ms}), timers.length),
    clearTimeout: id => { if (id) timers[id - 1].f = null; },
  });
  const fire = async () => {
    const pending = timers.filter(t => t.f);
    for (const t of pending) { const f = t.f; t.f = null; await f(); }
  };
  return {picker, log, posts, timers, storage, fire};
}

const alice = {kind: "user", id: "alice"};
const crew = {kind: "group", id: "crew"};

for (const kind of ["theme", "background"]) {
  test(`${kind}: a pick saves saveMs later, once, for the last pick of a run`, async () => {
    const {picker, posts, timers, fire, log} = make(kind);
    picker.setTarget(alice);
    picker.pick("a");
    picker.pick("b");
    assert.equal(timers.at(-1).ms, 800);
    assert.deepEqual(log[0], ["say", "", null]);  // a pick clears the rail
    await fire();
    assert.deepEqual(posts, [{method: "POST", path: `users/alice/${kind}`, body: {[kind]: "b"}}]);
    assert.equal(picker.saved, "b");
    assert.deepEqual(log.slice(-3), [["say", "saved. everyone sees it now.", {fade: true}], ["track", "b"], ["saved", "b"]]);
  });

  test(`${kind}: after a save the pick stays, so a stale status can't undo it`, async () => {
    const {picker, fire} = make(kind);
    picker.setTarget(alice);
    picker.setSaved("old");
    picker.pick("new");
    await fire();
    assert.equal(picker.picked, "new");
    assert.equal(picker.fromStatus("old"), null);  // a chart.json from before the restyle
    assert.equal(picker.saved, "new");
  });

  test(`${kind}: a status while a pick waits is ignored; otherwise it's stored and remembered`, () => {
    const {picker, storage} = make(kind);
    assert.equal(picker.fromStatus("x"), null);  // no page
    picker.setTarget(alice);
    assert.equal(picker.fromStatus("x"), "x");
    assert.equal(storage.map.get(`aoty-${kind}:user:alice`), "x");
    assert.equal(picker.fromStatus("x"), null);  // unchanged
    picker.pick("y");
    assert.equal(picker.fromStatus("z"), null);
    assert.equal(picker.saved, "x");
  });

  test(`${kind}: a failed save rolls back to the stored value with the error word's text`, async () => {
    const {picker, fire, log} = make(kind, {answers: [{status: 403, body: {error: "not_owner"}},
                                                      {status: 500, body: {error: "boom"}}]});
    picker.setTarget(alice);
    picker.setSaved("kept");
    picker.pick("nope");
    await fire();
    assert.equal(picker.picked, null);
    assert.deepEqual(log.slice(-2), [["rollback", "kept"], ["say", "not yours", null]]);
    picker.pick("again");
    await fire();
    assert.deepEqual(log.at(-1), ["say", "couldn't save", null]);  // an unknown word
  });

  test(`${kind}: signed out says so and signs the page out`, async () => {
    const {picker, fire, log} = make(kind, {answers: [{status: 401, body: {error: "signed_out"}}]});
    picker.setTarget(alice);
    picker.pick("x");
    await fire();
    assert.deepEqual(log.slice(-2), [["say", "sign in again", null], ["signed out"]]);
  });

  test(`${kind}: a save whose page moved on, or whose pick changed, does nothing`, async () => {
    const {picker, posts, log} = make(kind, {answers: [{status: 200, body: {}}]});
    picker.setTarget(alice);
    picker.pick("x");
    const pending = picker.save("x");  // the timer's save, mid-flight
    picker.setTarget({kind: "user", id: "bob"});  // another user's page meanwhile
    assert.equal(await pending, "stale");
    assert.equal(posts.length, 1);
    assert.equal(log.filter(l => l[0] === "saved" || l[0] === "rollback").length, 0);
    picker.pick("y");
    assert.equal(await picker.save("x"), "stale");  // checked before the await too
    assert.equal(posts.length, 1);
  });

  test(`${kind}: alice's save landing after the owner moved to bob's page and picked the same is not bob's`, async () => {
    const {picker, log} = make(kind);
    picker.setTarget(alice);
    picker.pick("x");
    const pending = picker.save("x");  // alice's, mid-flight
    picker.setTarget({kind: "user", id: "bob"});
    picker.pick("x");  // the same id, on bob's page: only the target says it moved
    assert.equal(await pending, "stale");
    assert.equal(picker.saved, null);
    assert.equal(log.filter(l => l[0] === "saved").length, 0);
  });

  test(`${kind}: a group renamed while the timer runs saves to the new slug, remembered there`, async () => {
    const {picker, posts, fire, storage} = make(kind);
    picker.setTarget(crew);
    picker.setSaved("s");
    picker.remember(crew, "s");
    picker.pick("p");
    picker.followRename("crew-2");
    assert.deepEqual(picker.target, {kind: "group", id: "crew-2"});
    assert.equal(storage.map.has(`aoty-${kind}:group:crew`), false);
    assert.equal(storage.map.get(`aoty-${kind}:group:crew-2`), "s");
    await fire();
    assert.equal(posts[0].path, `groups/crew-2/${kind}`);
    assert.equal(storage.map.get(`aoty-${kind}:group:crew-2`), "p");
  });

  test(`${kind}: a new page forgets the pick; the same page keeps it`, () => {
    const {picker} = make(kind);
    assert.equal(picker.setTarget(alice), true);
    picker.pick("x");
    assert.equal(picker.setTarget({kind: "user", id: "alice"}), false);
    assert.equal(picker.picked, "x");
    assert.equal(picker.setTarget(crew), true);
    assert.equal(picker.picked, null);
  });

  test(`${kind}: the fallback is remembered as nothing, and blocked storage throws nothing`, () => {
    const {picker, storage} = make(kind);
    const fallback = kind === "theme" ? "poster" : "none";
    picker.remember(alice, "x");
    picker.remember(alice, fallback);
    assert.equal(storage.map.size, 0);
    const blocked = make(kind, {blocked: true}).picker;
    blocked.remember(alice, "x");
    assert.equal(blocked.recall(alice), null);
  });

  test(`${kind}: reset forgets the page and stops a waiting save`, async () => {
    const {picker, posts, fire} = make(kind);
    picker.setTarget(alice);
    picker.pick("x");
    picker.reset(kind === "theme" ? "poster" : null);
    await fire();
    assert.equal(posts.length, 0);
    assert.equal(picker.target, null);
    assert.equal(picker.saved, kind === "theme" ? "poster" : null);
  });
}

test("background: a rename with nothing stored yet remembers nothing on the new slug", () => {
  const {picker, storage} = make("background");
  picker.setTarget(crew);  // saved is null until a chart or status says (AOTY-96)
  picker.followRename("crew-2");
  assert.equal(storage.map.size, 0);
});

test("a user's rename call is a no-op: only groups have slugs", () => {
  const {picker} = make("theme");
  picker.setTarget(alice);
  picker.followRename("x");
  assert.deepEqual(picker.target, alice);
});

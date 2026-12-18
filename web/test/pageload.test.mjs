// The page's chart loader (web/src/pageload.js, AOTY-118). Run with: node --test web/test/
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const {createLoader} = require("../src/pageload.js");

// A fetch whose answers arrive when the test says so, in any order.
function controlledFetch() {
  const pending = new Map();
  return {
    fetchChart: (route) => new Promise((resolve) => pending.set(route.year, resolve)),
    answer: (year) => pending.get(year)({year, albums: [`#1 of ${year}`]}),
  };
}

async function race(guard) {
  const painted = [];
  const f = controlledFetch();
  const loader = createLoader({fetchChart: f.fetchChart, onChart: (chart) => painted.push(chart.year), guard});
  const first = loader.load({year: 2020});   // the visitor asks for 2020...
  const second = loader.load({year: 2019});  // ...then 2019 before 2020's chart arrives
  f.answer(2019);
  f.answer(2020);                            // 2020's slow answer lands last
  return {painted, results: await Promise.all([first, second])};
}

test("a slow answer for an earlier year never paints over the current one", async () => {
  const {painted, results} = await race(true);
  assert.deepEqual(painted, [2019]);
  assert.deepEqual(results[0], {stale: true});
});

test("the positive control: without the generation check, the stale year paints last", async () => {
  const {painted} = await race(false);
  assert.deepEqual(painted, [2019, 2020]);  // what the guard prevents: 2020 over the 2019 page
});

test("isCurrent tells a poll's answer whether its page is still the one on screen", async () => {
  const loader = createLoader({fetchChart: async () => null, onChart: () => {}});
  await loader.load({year: 2020});
  const gen = loader.generation;
  assert.ok(loader.isCurrent(gen));
  await loader.load({year: 2019});
  assert.ok(!loader.isCurrent(gen));
});

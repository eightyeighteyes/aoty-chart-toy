// Sparks' model and its scene (web/src/sparks.js, AOTY-100). Run with:
// node --test web/test/*.test.mjs
// The model's tests are kamp's sparksModel.test.ts, without the gust, pointer and art-pane ones
// (those parts stayed behind), and with the burst as a request, not a track change. The scene's are
// new: the paces, the first palette, prewarm, light pages, Safari's blur. Drawing is checked by hand.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";
import {fake2d, fake2dCanvas, fakeOffscreen, fakePage} from "./fakegl.mjs";

const require = createRequire(import.meta.url);
const sp = require("../src/sparks.js");
const bg = require("../src/backgrounds.js");
const {SparkField, stillFrame, KIND_AMBIENT, KIND_BURST, KIND_POP, POOL_SIZE, RESERVED_SLOTS, SHIMMER_HZ,
       SIZE_BUCKETS, BURST_COUNT, MAX_GENERATIONS} = sp;

const seeded = sp.seededRng;
const DT = 1 / 30;
const run = (f, seconds, dt = DT) => { for (let t = 0; t < seconds; t += dt) f.tick(dt); };
const countKind = (f, kind) => {
  let n = 0;
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] === kind) n++;
  return n;
};
const live = f => {
  let n = 0;
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) n++;
  return n;
};
const ASPECT = 1.6;

test("the module loads in node and in a page alike, and registers itself", () => {
  assert.equal(typeof sp.mount, "function");
  assert.equal(globalThis.aotySparks, sp);
  assert.equal(bg.registered("sparks"), sp);
});

// ---- steady state (sparksModel.test.ts) ---------------------------------------------------------

test("the ambient count settles near its target and never empties the pane", () => {
  const f = new SparkField(seeded(1));
  f.setBounds(ASPECT);
  run(f, 20);
  const target = f.targetCount();
  let min = Infinity, max = 0;
  for (let s = 0; s < 60; s++) {
    run(f, 1);
    const n = countKind(f, KIND_AMBIENT);
    min = Math.min(min, n);
    max = Math.max(max, n);
  }
  assert.ok(min >= target * 0.7, `min ${min} vs target ${target}`);
  assert.ok(max <= target * 1.3, `max ${max} vs target ${target}`);
});

// Bokeh's density bar, for sparks: over an hour, never fewer than half the target on screen, on a
// desktop, a phone and a tablet.
for (const [name, w, h] of [["a desktop", 1600, 1000], ["a phone, portrait", 390, 844], ["a tablet, portrait", 1024, 1366]]) {
  test(`the fire is never blank on ${name}`, () => {
    const f = new SparkField(seeded(w));
    f.setBounds(w / h);
    run(f, 10, 0.1);
    const target = f.targetCount();
    assert.ok(target >= sp.MIN_TARGET);
    let min = Infinity;
    for (let s = 0; s < 3600; s++) {
      run(f, 1, 0.1);
      min = Math.min(min, countKind(f, KIND_AMBIENT));
    }
    assert.ok(min >= target * 0.5, `min ${min} vs target ${target}`);
  });
}

test("ambient sparks never take the reserved slots, so a burst still gets its sparks", () => {
  const f = new SparkField(seeded(5), {density: 10_000});
  f.setBounds(ASPECT);
  run(f, 20);
  assert.ok(countKind(f, KIND_AMBIENT) <= POOL_SIZE - RESERVED_SLOTS);
  f.requestBurst();
  run(f, 1);
  assert.ok(countKind(f, KIND_BURST) >= Math.min(BURST_COUNT, RESERVED_SLOTS));
});

test("a narrow pane keeps the floor and spawns at no more than twice the steady rate", () => {
  const f = new SparkField(seeded(3));
  f.setBounds(0.1);
  const target = f.targetCount();
  assert.equal(target, sp.MIN_TARGET);
  let spawned = 0, prev = live(f);
  for (let s = 0; s < 600; s++) {
    f.tick(DT);
    const n = live(f);
    if (n > prev) spawned += n - prev;
    prev = n;
  }
  assert.ok(spawned <= (2 * target * 20) / f.meanLife() + 5, `spawned ${spawned}`);
});

// ---- motion -------------------------------------------------------------------------------------

test("a placed spark rises and fades in, and the fade lands exactly on 1", () => {
  const f = new SparkField(seeded(6), {density: 0});
  f.setBounds(ASPECT);
  const i = f.place(0.8, 0.9);
  const y0 = f.y[i];
  assert.equal(f.alpha(i), 0);
  run(f, 1.2);
  assert.ok(f.y[i] < y0, "rises (y-down)");
  assert.equal(f.fadeIn(i), 1);
});

test("shimmer stays slow: no spark pulses faster than 0.8 Hz", () => {
  assert.ok(SHIMMER_HZ[1] <= 0.8);
  const f = new SparkField(seeded(7));
  f.setBounds(ASPECT);
  run(f, 10);
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.ok(f.shimmerHz[i] <= SHIMMER_HZ[1]);
});

test("a long frame gap is clamped, so nothing jumps", () => {
  const f = new SparkField(seeded(8), {density: 0});
  f.setBounds(ASPECT);
  const i = f.place(0.8, 0.9);
  const y0 = f.y[i];
  f.tick(5);
  assert.ok(y0 - f.y[i] < 0.05, `moved ${y0 - f.y[i]}`);
});

test("sparks outside the pane are retired", () => {
  const f = new SparkField(seeded(9), {density: 0});
  f.setBounds(ASPECT);
  const i = f.place(0.8, 0.02);
  run(f, 3);
  assert.equal(f.kind[i], 0);
});

// ---- the burst ----------------------------------------------------------------------------------

test("a burst rises from the bottom in the generation it was asked in", () => {
  const f = new SparkField(seeded(20), {density: 0});
  f.setBounds(ASPECT);
  const gen = f.setPalette(true);
  f.requestBurst();
  run(f, 1);
  const n = countKind(f, KIND_BURST);
  assert.ok(n >= BURST_COUNT * 0.9, `burst ${n}`);
  for (let i = 0; i < POOL_SIZE; i++) {
    if (f.kind[i] !== KIND_BURST) continue;
    assert.equal(f.gen[i], gen);
    assert.ok(f.spawnY[i] >= 0.95, "from the bottom of the pane");
  }
});

test("a palette alone bursts nothing; resume drops a queued burst; a second request isn't a second burst", () => {
  const f = new SparkField(seeded(22), {density: 0});
  f.setBounds(ASPECT);
  f.setPalette(true);
  run(f, 2);
  assert.equal(countKind(f, KIND_BURST), 0);
  f.requestBurst();
  f.resume();
  run(f, 2);
  assert.equal(countKind(f, KIND_BURST), 0);
  f.requestBurst();
  run(f, 0.2);
  f.requestBurst();
  run(f, 2);
  assert.ok(countKind(f, KIND_BURST) <= BURST_COUNT + 12);
});

// ---- palette generations ------------------------------------------------------------------------

test("while stopped, a new palette rebinds every spark (the still frame lands on it)", () => {
  const f = new SparkField(seeded(30));
  f.setBounds(ASPECT);
  run(f, 5);
  const gen = f.setPalette(false);
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.equal(f.gen[i], gen);
  assert.equal(f.oldestGeneration(), gen);
});

test("rapid palettes keep at most MAX_GENERATIONS sheets alive", () => {
  const f = new SparkField(seeded(31));
  f.setBounds(ASPECT);
  for (let k = 0; k < 10; k++) {
    run(f, 0.3);
    f.setPalette(true);
  }
  run(f, DT);
  const oldest = f.oldestGeneration();
  assert.ok(f.generation - oldest < MAX_GENERATIONS);
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.ok(f.gen[i] >= oldest);
});

// ---- the rare pop -------------------------------------------------------------------------------

test("the pop comes when due, with no cursor to wait out, one at a time", () => {
  const f = new SparkField(seeded(40), {density: 0});
  f.setBounds(ASPECT);
  const due = f.nextPopAt;
  assert.ok(due >= 45 && due <= 240, `gap ${due}`);
  run(f, due - 1);
  assert.equal(countKind(f, KIND_POP), 0);
  run(f, 2);
  assert.equal(countKind(f, KIND_POP), 1);
  f.forcePop();
  assert.equal(countKind(f, KIND_POP), 1);
});

test("the pop rises well above where ambient sparks die", () => {
  const f = new SparkField(seeded(41), {density: 0});
  f.setBounds(ASPECT);
  f.forcePop();
  let pop = -1;
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] === KIND_POP) pop = i;
  assert.ok(pop >= 0);
  let top = f.y[pop];
  for (let t = 0; t < 12 && f.kind[pop] === KIND_POP; t += DT) {
    f.tick(DT);
    top = Math.min(top, f.y[pop]);
  }
  assert.ok(f.spawnY[pop] - top > 0.6, `travelled ${f.spawnY[pop] - top}`);
  assert.ok(f.maxAmbientRise() < 0.6 * (f.spawnY[pop] - top) + 0.3);
});

// ---- the still frame ----------------------------------------------------------------------------

test("the still frame is deterministic, inside the pane, and spread across it", () => {
  assert.deepEqual(stillFrame(ASPECT), stillFrame(ASPECT));
  const frame = stillFrame(ASPECT);
  assert.ok(frame.length >= 20);
  for (const s of frame) {
    const nx = s.x / ASPECT;
    assert.ok(nx >= 0 && nx <= 1 && s.y >= 0 && s.y <= 1);
    assert.ok(s.alpha > 0 && s.alpha <= 1);
    assert.ok(s.size >= 0 && s.size < SIZE_BUCKETS);
  }
  const xs = frame.map(s => s.x / ASPECT);
  assert.ok(Math.min(...xs) < 0.25 && Math.max(...xs) > 0.75);
  assert.ok(xs.some(x => x > 0.35 && x < 0.65), "the centre carries sparks too");
});

// ---- the sprites --------------------------------------------------------------------------------

const PAL = [{r: 220, g: 80, b: 60}, {r: 60, g: 90, b: 200}, {r: 230, g: 190, b: 70}, {r: 80, g: 160, b: 90},
             {r: 150, g: 70, b: 170}];

function withOffscreen(opts, fn) {
  const saved = Object.getOwnPropertyDescriptor(globalThis, "OffscreenCanvas");
  globalThis.OffscreenCanvas = fakeOffscreen(opts);
  try { return fn(); } finally {
    if (saved) Object.defineProperty(globalThis, "OffscreenCanvas", saved);
    else delete globalThis.OffscreenCanvas;
  }
}

test("a sheet is a sprite per colour and size; the halo blurs by filter, else by a computed gradient", () => {
  const radii = sp.SIZE_RADIUS.map(r => r * 500);
  withOffscreen({}, () => {
    const sheet = sp.bakeSheet(PAL, radii, 3, false);
    assert.equal(sheet.sprites.length, PAL.length);
    assert.ok(sheet.sprites.every(row => row.length === sp.SIZE_BUCKETS));
    const halo = sheet.sprites[0][0].ctx.ops[0];
    assert.equal(halo.op, "fill");
    assert.equal(halo.filter, "blur(3px)");
    // Never clipped: the half side holds the halo and three sigma.
    radii.forEach((r, b) => assert.ok(sheet.half[b] >= r * 2.5 + 9));
  });
  withOffscreen({withFilter: false}, () => {
    // The biggest bucket: its halo is wider than the blur, so its centre keeps the full alpha.
    const ctx = sp.bakeSheet(PAL, radii, 3, false).sprites[0][sp.SIZE_BUCKETS - 1].ctx;
    const halo = ctx.gradients[0];
    assert.equal(halo.kind, "radial");
    assert.ok(halo.stops.length > 4, "a blurred edge, not a flat disc");
    const alpha = st => Number(st[1].match(/,([\d.]+)\)$/)[1]);
    assert.ok(alpha(halo.stops[0]) > 0.3 && alpha(halo.stops.at(-1)) < 0.01);
  });
});

test("the core is warm white on dark pages and the spark's own colour on light ones", () => {
  withOffscreen({}, () => {
    const dark = sp.bakeSheet(PAL, [2], 1, false).sprites[0][0].ctx.gradients[0].stops[0][1];
    const light = sp.bakeSheet(PAL, [2], 1, true).sprites[0][0].ctx.gradients[0].stops[0][1];
    assert.ok(dark.startsWith("rgba(255,238,210,"), dark);
    assert.ok(light.startsWith("rgba(220,80,60,"), light);
  });
});

// ---- the scene on a stand-in context ------------------------------------------------------------

// The scene a mount just made, caught through the spec it was built from, with a seeded rng.
let lastScene = null;
const realScene = sp.SPEC.scene;
sp.SPEC.scene = opts => (lastScene = realScene({rng: seeded(99), ...opts}));

function mounted(opts, fn) {
  const page = fakePage().install();
  try {
    const ctx = fake2d(), canvas = fake2dCanvas(ctx, 390, 844);
    const api = sp.mount(canvas, {bg: "#0d0c12", accent: "#ff6b4a", ...opts});
    try { return fn({api, ctx, canvas, page, scene: lastScene}); } finally { api.destroy(); }
  } finally {
    page.restore();
  }
}
const lastFrame = ctx => {
  const i = ctx.ops.findLastIndex(o => o.op === "fillRect" && o.composite === "source-over" && o.alpha === 1
                                       && typeof o.fillStyle === "string" && o.fillStyle.startsWith("rgb("));
  return ctx.ops.slice(i + 1);
};
const sparkDraws = ctx => lastFrame(ctx).filter(o => o.op === "drawImage");
const frames = (page, n) => { for (let i = 0; i < n; i++) page.step(34); };
// Whether any burst spark shows during n frames (a burst lives 2-3.5 s, so look on every frame).
const burstsDuring = (page, scene, n) => {
  let seen = false;
  for (let i = 0; i < n; i++) {
    page.step(34);
    if (countKind(scene.field, KIND_BURST) > 0) seen = true;
  }
  return seen;
};
const WINDOW_FRAMES = Math.ceil(sp.BURST_PACE_S / 0.034);

test("a frame is --bg, the ember, then sparks in 'lighter' on a dark page, at kamp's 0.5 scale", () => mounted({}, ({ctx, canvas}) => {
  assert.deepEqual([canvas.width, canvas.height], [195, 422]);  // 390 x 844 x dpr 1 x 0.5
  const frame = lastFrame(ctx);
  assert.equal(frame[0].op, "fillRect", "the ember");
  assert.equal(frame[0].composite, "source-over");
  const draws = sparkDraws(ctx);
  assert.ok(draws.length >= 20, `prewarmed: ${draws.length} sparks on the first frame`);
  assert.ok(draws.every(d => d.composite === "lighter"));
  assert.ok(draws.every(d => d.alpha > 0 && d.alpha <= 1));
}));

test("light pages: sparks multiply, the ember stays source-over; a scheme flip re-bakes", () => mounted({}, ({api, ctx, page, scene}) => {
  page.step(16);
  const before = scene.bakes;
  api.setColors({bg: "#ffffff"});
  frames(page, 2);
  assert.ok(scene.bakes > before, "re-baked for the light page");
  const frame = lastFrame(ctx);
  assert.equal(frame[0].composite, "source-over");
  assert.ok(sparkDraws(ctx).every(d => d.composite === "multiply"));
  const core = sparkDraws(ctx)[0].img.ctx.gradients.at(-1).stops[0][1];
  assert.ok(!core.startsWith("rgba(255,238,210,"), core);
}));

test("prewarm is deterministic with a seed, and absent under reduced motion", () => {
  const xs = () => mounted({}, ({scene}) => Array.from(scene.field.x).slice(0, 40));
  assert.deepEqual(xs(), xs());
  mounted({reducedMotion: true}, ({scene}) => {
    assert.equal(scene.field.elapsed, 0);
  });
});

test("the first palette lands on every spark with no burst, whenever it arrives", () => mounted({}, ({api, page, scene}) => {
  frames(page, 30);  // live frames first, as a chart's #1 arrives after its CORS load
  api.setPalette(PAL);
  const f = scene.field;
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.equal(f.gen[i], f.generation);
  frames(page, 30);
  assert.equal(countKind(f, KIND_BURST), 0);
}));

test("later palettes burst at most once per BURST_PACE_S; one inside the window bursts when it ends", () => mounted({}, ({api, page, scene}) => {
  page.step(16);
  frames(page, 2);
  api.setPalette(PAL);  // the first: no burst, and it starts the window
  assert.equal(burstsDuring(page, scene, WINDOW_FRAMES + 15), false);
  api.setPalette(PAL.slice().reverse());
  frames(page, 30);
  const f = scene.field;
  assert.ok(countKind(f, KIND_BURST) > 0, "a palette after the window bursts at once");
  frames(page, 120);  // ~4 s: the burst has died out
  assert.equal(countKind(f, KIND_BURST), 0);
  api.setPalette(PAL);  // inside the window (~5 s in): waits
  frames(page, 10);
  assert.equal(countKind(f, KIND_BURST), 0);
  assert.ok(burstsDuring(page, scene, WINDOW_FRAMES), "the waiting burst fires when its window ends, with no new palette");
}));

test("a burst never fires late: a hidden tab drops a waiting one", () => mounted({}, ({api, page, scene}) => {
  page.step(16);
  frames(page, 2);
  api.setPalette(PAL);
  frames(page, WINDOW_FRAMES + 15);
  api.setPalette(PAL.slice().reverse());  // bursts
  assert.ok(burstsDuring(page, scene, 30));
  frames(page, 120);  // the burst has died out
  api.setPalette(PAL);  // waits for the window
  page.setHidden(true);
  page.setHidden(false);
  assert.equal(burstsDuring(page, scene, WINDOW_FRAMES + 30), false);
}));

test("a palette every 400 ms for 10 s: a generation at most every GEN_PACE_S, bounded bakes", () => mounted({}, ({api, page, scene}) => {
  page.step(16);
  frames(page, 2);
  const f = scene.field, gen0 = f.generation, bakes0 = scene.bakes;
  for (let k = 0; k < 25; k++) {
    const pal = PAL.map((c, i) => ({r: (c.r + 7 * k + i) % 256, g: c.g, b: c.b}));
    api.setPalette(pal);
    frames(page, 12);  // ~400 ms
    assert.ok(scene.sheets.size <= MAX_GENERATIONS, `${scene.sheets.size} sheets`);
  }
  const gens = f.generation - gen0;
  assert.ok(gens <= Math.ceil(10 / sp.GEN_PACE_S) + 3, `${gens} generations`);  // + the first and bursts
  assert.ok(scene.bakes - bakes0 <= gens, `${scene.bakes - bakes0} bakes`);
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.ok(f.gen[i] >= f.oldestGeneration());
}));

test("stopped, a palette lands at once and repaints the still", () => mounted({}, ({api, ctx, page, scene}) => {
  page.step(16);
  api.setPalette(PAL);
  page.setHidden(true);
  const n = ctx.ops.length;
  api.setPalette(PAL.slice().reverse());
  assert.equal(scene.waiting, null);
  assert.ok(ctx.ops.length > n, "a still was drawn");
}));

test("reduced motion: kamp's still composition, in the blend of the page, and a palette lands in it", () => {
  mounted({reducedMotion: true}, ({api, ctx}) => {
    const draws = sparkDraws(ctx);
    assert.ok(draws.length >= 20 && draws.length <= 48, `${draws.length}`);
    assert.ok(draws.every(d => d.composite === "lighter"));
    api.setPalette(PAL);
    const halo = sparkDraws(ctx)[0].img.ctx.ops[0];
    assert.ok(halo.fillStyle.startsWith("rgba("));
    api.setColors({bg: "#ffffff"});
    assert.ok(sparkDraws(ctx).every(d => d.composite === "multiply"));
  });
});

test("setStrength scales every spark and the ember; 0 leaves only --bg", () => mounted({}, ({api, ctx, page}) => {
  page.setHidden(true);  // stopped: each change repaints a still, the same frozen field
  api.setStrength(1);
  const full = sparkDraws(ctx).map(d => d.alpha);
  api.setStrength(0.6);
  const calm = sparkDraws(ctx).map(d => d.alpha);
  assert.ok(calm.length > 0 && calm.length <= full.length);
  api.setStrength(0);
  assert.deepEqual(lastFrame(ctx), []);
}));

test("pop() brings the rare spark; dispose drops the sheets; pop() with no scene is safe", () => {
  mounted({}, ({page, scene}) => {
    sp.pop();
    page.step(16);
    assert.equal(countKind(scene.field, KIND_POP), 1);
  });
  assert.equal(lastScene.sheets.size, 0);
  assert.doesNotThrow(() => sp.pop());
});

test("without a 2D context, mount gives up quietly", () => {
  assert.equal(sp.mount({getContext: () => null, addEventListener() {}}), null);
  assert.equal(sp.mount({getContext: () => { throw new Error("blocked"); }}), null);
});

// Wintermute's model and its scene (web/src/wintermute.js, AOTY-101). Run with:
// node --test web/test/*.test.mjs
// The model's tests are kamp's wintermuteModel.test.ts, without the swirl, pointer and art-pane
// ones (those parts stayed behind), and with the gust as a request, not a track change. The
// scene's are new: the paces, the first palette's wave, prewarm, light pages, Safari's blurs.
// Drawing is checked by hand.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import test from "node:test";
import {fake2d, fake2dCanvas, fakeOffscreen, fakePage} from "./fakegl.mjs";

const require = createRequire(import.meta.url);
const wm = require("../src/wintermute.js");
const bg = require("../src/backgrounds.js");
const {SnowField, stillFrame, KIND_CLOSE, KIND_DEAD, KIND_FLAKE, LAYER_NEAR, MAX_GENERATIONS, NEAR_MAX, POOL_SIZE,
       RESERVED_SLOTS, CLOSE_GAP_FLOOR_S, CLOSE_GAP_MAX_S, seededRng} = wm;

const DT = 1 / 30;
const ASPECT = 1.6;

function field(seed = 1, aspect = ASPECT) {
  const f = new SnowField(seededRng(seed));
  f.setBounds(aspect);
  f.prewarm();
  return f;
}
function run(f, seconds, each) {
  for (let t = 0; t < seconds; t += DT) {
    f.tick(DT);
    if (each) each();
  }
}
function count(pred) {
  let n = 0;
  for (let i = 0; i < POOL_SIZE; i++) if (pred(i)) n++;
  return n;
}
const flakes = f => count(i => f.kind[i] === KIND_FLAKE);
const visible = (f, aspect = ASPECT) => count(i => f.kind[i] === KIND_FLAKE && f.x[i] >= 0 && f.x[i] <= aspect
                                                && f.y[i] >= 0 && f.y[i] <= 1);
function gust(f) {
  f.setPalette(true);
  f.requestGust();
}

test("the module loads in node and in a page alike, and registers itself", () => {
  assert.equal(typeof wm.mount, "function");
  assert.equal(globalThis.aotyWintermute, wm);
  assert.equal(bg.registered("wintermute"), wm);
});

// ---- the floor (wintermuteModel.test.ts) --------------------------------------------------------

test("prewarm fills the pane to its target, spread from top to bottom", () => {
  const f = field();
  assert.equal(flakes(f), f.targetCount());
  const thirds = [0, 0, 0];
  for (let i = 0; i < POOL_SIZE; i++) {
    if (f.kind[i] === KIND_FLAKE) thirds[Math.min(2, Math.max(0, Math.floor(f.y[i] * 3)))]++;
  }
  for (const n of thirds) assert.ok(n > f.targetCount() / 5, `thirds ${thirds}`);
});

test("the count holds at its target and the pane never thins out", () => {
  const f = field(2);
  const target = f.targetCount();
  let min = Infinity;
  run(f, 90, () => { min = Math.min(min, visible(f)); });
  assert.equal(flakes(f), target);
  assert.ok(min >= target * 0.8, `min visible ${min} of ${target}`);
});

// Bokeh's density bar, for snow: never blank, through gusts, on a desktop, a phone and a tablet.
// kamp's own bar is 35% on screen; a gust across a narrow phone pane measured 50% at its lowest.
for (const [name, w, h] of [["a desktop", 1600, 1000], ["a phone, portrait", 390, 844], ["a tablet, portrait", 1024, 1366]]) {
  test(`the snowfall is never blank on ${name}`, () => {
    const f = field(w, w / h);
    const target = f.targetCount();
    assert.ok(target >= wm.MIN_TARGET);
    let min = Infinity;
    for (let s = 0; s < 600; s++) {
      if (s % 30 === 0) gust(f);
      for (let k = 0; k < 10; k++) f.tick(0.1);
      min = Math.min(min, visible(f, w / h));
    }
    assert.ok(min >= target * 0.4, `min ${min} vs target ${target}`);
  });
}

test("a raised target fills in gradually, with a fade-in, not in one frame", () => {
  const f = field(4, 0.6);
  const before = flakes(f);
  f.setBounds(ASPECT);
  const target = f.targetCount();
  f.tick(DT);
  assert.ok(flakes(f) - before <= 3, `jumped ${before} -> ${flakes(f)}`);
  run(f, 8);
  assert.equal(flakes(f), target);
  const i = f.place(0.5, 0.5, 0);
  assert.equal(f.alpha(i), 0, "something born in the pane starts transparent");
});

test("a lowered target thins out only as flakes leave the pane", () => {
  const f = field(5);
  f.setBounds(0.6);  // a narrower pane: flakes beyond its new edge are gone; none on it go
  const onPane = [];
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] === KIND_FLAKE && f.x[i] < 0.6 - 0.01) onPane.push(i);
  f.tick(DT);
  for (const i of onPane) assert.equal(f.kind[i], KIND_FLAKE, `flake ${i} on the pane was retired`);
  assert.ok(flakes(f) > f.targetCount(), "the rest thin out as they leave, not at once");
  run(f, 60);
  assert.equal(flakes(f), f.targetCount());
});

test("the near layer is capped, so large blurred flakes stay few", () => {
  const f = new SnowField(seededRng(6), {density: 400});
  f.setBounds(ASPECT);
  f.prewarm();
  run(f, 30);
  assert.ok(count(i => f.kind[i] === KIND_FLAKE && f.layer[i] === LAYER_NEAR) <= NEAR_MAX);
});

test("flakes in one layer fall at different speeds, so they never travel in clumps", () => {
  const f = field(7);
  const speeds = [];
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] === KIND_FLAKE && f.layer[i] === 0) speeds.push(f.fall[i]);
  assert.ok(Math.max(...speeds) / Math.min(...speeds) > 1.3);
});

test("flakes never take the reserved slots, so the close flake always has room", () => {
  const f = new SnowField(seededRng(8), {density: 10_000});
  f.setBounds(ASPECT);
  f.prewarm();
  run(f, 2);
  assert.ok(flakes(f) <= POOL_SIZE - RESERVED_SLOTS);
  f.forceClose();
  assert.ok(f.closeIndex >= 0);
});

test("a long frame gap is clamped, so nothing jumps", () => {
  const f = field(9);
  const i = f.place(0.5, 0.5, 2);
  const y0 = f.y[i];
  f.tick(5);
  assert.ok(f.y[i] - y0 < 0.05, `moved ${f.y[i] - y0}`);
});

// ---- the gust -----------------------------------------------------------------------------------

test("a gust blows when asked for, and a palette alone doesn't gust", () => {
  const f = field(10);
  f.setPalette(true);
  run(f, 3);
  assert.equal(f.windX(), 0);
  f.requestGust();
  run(f, 1.5);
  assert.ok(Math.abs(f.windX()) > 0.1, `wind ${f.windX()}`);
});

test("the wind never jumps: rapid gusts and a resume mid-gust all ease", () => {
  const f = field(15);
  let prev = f.windX(), maxStep = 0;
  const watch = () => {
    maxStep = Math.max(maxStep, Math.abs(f.windX() - prev));
    prev = f.windX();
  };
  for (let k = 0; k < 6; k++) {
    gust(f);
    run(f, 0.4, watch);
  }
  f.resume();
  run(f, 6, watch);
  assert.ok(maxStep < 0.03, `step ${maxStep}`);
  assert.ok(f.windX() === 0, "settles back to the calm drift");  // -0 or 0
});

test("the gust blows in from one side and refills that side as it empties", () => {
  const f = field(16);
  gust(f);
  run(f, 0.5);
  const sign = Math.sign(f.windX());
  assert.notEqual(sign, 0);
  const upwind = i => f.kind[i] === KIND_FLAKE && f.y[i] > 0 && f.y[i] < 1
    && (sign > 0 ? f.x[i] > 0 && f.x[i] < ASPECT * 0.25 : f.x[i] > ASPECT * 0.75 && f.x[i] < ASPECT);
  const before = count(upwind);
  let min = Infinity;
  run(f, 4, () => { min = Math.min(min, count(upwind)); });
  assert.ok(min >= before * 0.5, `upwind strip fell from ${before} to ${min}`);
  assert.ok((sign > 0 ? f.inflow.left : f.inflow.right) > 0);
  assert.equal(sign > 0 ? f.inflow.right : f.inflow.left, 0);
});

test("the new colours come in on the gust, from the upwind side", () => {
  const f = field(17);
  gust(f);
  const gen = f.generation;
  run(f, 0.5);
  const sign = Math.sign(f.windX());
  run(f, 2);
  let n = 0, sumX = 0;
  for (let i = 0; i < POOL_SIZE; i++) {
    if (f.kind[i] === KIND_FLAKE && f.gen[i] === gen && f.x[i] >= 0 && f.x[i] <= ASPECT) {
      n++;
      sumX += f.x[i];
    }
  }
  assert.ok(n > 5, `only ${n} new-colour flakes`);
  const meanX = sumX / n / ASPECT;
  assert.ok(sign > 0 ? meanX < 0.5 : meanX > 0.5, `mean x ${meanX}`);
});

// ---- palette generations ------------------------------------------------------------------------

test("while stopped, a new palette rebinds every flake at once", () => {
  const f = field(18);
  const gen = f.setPalette(false);
  for (let i = 0; i < POOL_SIZE; i++) {
    if (f.kind[i] === KIND_DEAD) continue;
    assert.equal(f.gen[i], gen);
    assert.equal(f.dip(i), 1);
  }
});

// Counts flakes recoloured while visible (not at a dip's bottom, not just reborn off screen).
function snapWatch(f) {
  const gens = Uint32Array.from(f.gen), kinds = Uint8Array.from(f.kind);
  const w = {snaps: 0, dips: 0, each: () => {
    for (let i = 0; i < POOL_SIZE; i++) {
      if (f.kind[i] === kinds[i] && f.gen[i] !== gens[i] && !f.respawnedThisTick(i)) {
        if (f.dip(i) > 0.05) w.snaps++;
        else w.dips++;
      }
    }
    gens.set(f.gen);
    kinds.set(f.kind);
  }};
  return w;
}

test("rapid palettes recolour old flakes only at the bottom of a dip, never a snap", () => {
  const f = field(19);
  const w = snapWatch(f);
  for (let k = 0; k < 8; k++) {
    f.setPalette(true);
    run(f, 0.25, w.each);
  }
  run(f, 5, w.each);
  assert.equal(w.snaps, 0);
  assert.ok(w.dips > 0, "the cap forced some recolours");
  assert.ok(f.oldestGenerationInUse() > f.generation - MAX_GENERATIONS);
});

test("all: every flake dips to the new palette in a wave, never a snap", () => {
  const f = field(20);
  const w = snapWatch(f);
  const gen = f.setPalette(true, true);
  run(f, 3, w.each);
  assert.equal(w.snaps, 0);
  assert.ok(w.dips > f.targetCount() * 0.5, `${w.dips} dipped`);
  for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== KIND_DEAD) assert.equal(f.gen[i], gen);
});

// ---- the close flake ----------------------------------------------------------------------------

test("the close flake is rare: its gap respects the floor and the cap", () => {
  for (let seed = 1; seed <= 200; seed++) {
    const f = new SnowField(seededRng(seed));
    assert.ok(f.nextCloseAt >= CLOSE_GAP_FLOOR_S && f.nextCloseAt <= CLOSE_GAP_MAX_S);
  }
});

test("the close flake comes when due, with no cursor to wait out, one at a time", () => {
  const f = field(27);
  const due = f.nextCloseAt;
  run(f, due - 1);
  assert.equal(f.closeIndex, -1);
  run(f, 2);
  assert.ok(f.closeIndex >= 0);
  assert.equal(f.kind[f.closeIndex], KIND_CLOSE);
  const i = f.closeIndex;
  f.forceClose();
  assert.equal(f.closeIndex, i);
  assert.equal(count(k => f.kind[k] === KIND_CLOSE), 1);
});

test("the close flake comes into focus on screen", () => {
  for (let seed = 1; seed <= 60; seed++) {
    const f = field(seed);
    f.forceClose();
    const i = f.closeIndex;
    let peak = false;
    for (let t = 0; t < 30 && f.kind[i] === KIND_CLOSE; t += DT) {
      f.tick(DT);
      if (f.focus(i) !== 1) continue;
      peak = true;
      const r = f.closeRadius(i);
      assert.ok(f.x[i] - r > 0 && f.x[i] + r < ASPECT && f.y[i] - r > 0 && f.y[i] + r < 1, `seed ${seed}`);
    }
    assert.ok(peak, `seed ${seed}: focus reached exactly 1`);
  }
});

test("focus starts and ends at exactly zero, and the flake falls out of view", () => {
  const f = field(29);
  f.forceClose();
  const i = f.closeIndex;
  assert.equal(f.focus(i), 0);
  let last = 0, maxStep = 0;
  for (let t = 0; t < 40 && f.kind[i] === KIND_CLOSE; t += DT) {
    f.tick(DT);
    if (f.kind[i] !== KIND_CLOSE) break;
    maxStep = Math.max(maxStep, Math.abs(f.focus(i) - last));
    last = f.focus(i);
  }
  assert.notEqual(f.kind[i], KIND_CLOSE, "it left");
  assert.equal(last, 0);
  assert.ok(maxStep < 0.05, `focus stepped ${maxStep}`);
  assert.equal(f.closeIndex, -1);
});

// ---- the still frame ----------------------------------------------------------------------------

test("the still frame is deterministic, inside the pane, and spread across it", () => {
  assert.deepEqual(stillFrame(ASPECT), stillFrame(ASPECT));
  const s = stillFrame(ASPECT);
  assert.ok(s.length > 20);
  for (const p of s) assert.ok(p.x >= 0 && p.x <= ASPECT && p.y >= 0 && p.y <= 1);
  assert.ok(s.some(p => p.x / ASPECT > 0.4 && p.x / ASPECT < 0.6 && p.y > 0.3 && p.y < 0.7));
  assert.ok(s.filter(p => p.layer === LAYER_NEAR).length <= 6);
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

test("snow tints toward white on dark pages and toward black on light ones", () => {
  assert.deepEqual(wm.snowTint({r: 200, g: 100, b: 0}, false), {r: 225, g: 170, b: 115});
  assert.deepEqual(wm.snowTint({r: 200, g: 100, b: 0}, true), {r: 150, g: 75, b: 0});
});

test("a flake sheet is a sprite per colour and layer; blurred by filter, else a computed gradient", () => {
  const radii = wm.LAYER_RADIUS.map(r => r * 500), blurs = [0.5, 1.25, 3];
  withOffscreen({}, () => {
    const sheet = wm.bakeFlakeSheet(PAL, radii, blurs, false);
    assert.equal(sheet.sprites.length, PAL.length);
    assert.ok(sheet.sprites.every(row => row.length === wm.LAYERS));
    assert.equal(sheet.sprites[0][2].ctx.ops[0].filter, "blur(3px)");
    radii.forEach((r, l) => assert.ok(sheet.half[l] >= r + 3 * blurs[l]));
  });
  withOffscreen({withFilter: false}, () => {
    const ctx = wm.bakeFlakeSheet(PAL, radii, blurs, false).sprites[0][2].ctx;
    assert.equal(ctx.ops[0].filter, undefined);
    assert.ok(ctx.gradients[0].stops.length > 3, "a blurred edge, not the three raw stops");
  });
});

test("Safari's crystal: no filter set anywhere, the soft level resampled smoothly and a gradient disc", () => {
  withOffscreen({withFilter: false}, () => {
    const masks = wm.bakeCrystalMasks();
    const soft = masks.soft.ctx;
    assert.ok(soft.ops.every(o => o.filter === undefined));
    const up = soft.ops.find(o => o.op === "drawImage");
    assert.equal(up.w, wm.CRYSTAL_SIDE);
    assert.equal(up.img.width, wm.RESAMPLE_SIDES.at(-1));
    assert.equal(up.smoothing, true);
    assert.equal(up.quality, "high");
    for (let img = up.img; img.ctx && img.ctx.ops.length; ) {
      const down = img.ctx.ops.find(o => o.op === "drawImage");
      assert.equal(down.smoothing, true);
      assert.equal(down.quality, "high");
      if (!down.img.ctx || down.img === masks.sharp) break;
      img = down.img;
    }
    assert.equal(soft.gradients[0].kind, "radial");
  });
  withOffscreen({}, () => {
    const soft = wm.bakeCrystalMasks().soft.ctx;
    assert.equal(soft.ops.find(o => o.op === "drawImage").filter, "blur(9px)");
  });
});

// ---- the scene on a stand-in context ------------------------------------------------------------

let lastScene = null;
const realScene = wm.SPEC.scene;
wm.SPEC.scene = opts => (lastScene = realScene({rng: seededRng(99), ...opts}));

function mounted(opts, fn) {
  const page = fakePage().install();
  try {
    const ctx = fake2d(), canvas = fake2dCanvas(ctx, 390, 844);
    const api = wm.mount(canvas, {bg: "#0d0c12", accent: "#ff6b4a", ...opts});
    try { return fn({api, ctx, canvas, page, scene: lastScene}); } finally { api.destroy(); }
  } finally {
    page.restore();
  }
}
const lastFrame = ctx => {
  const i = ctx.ops.findLastIndex(o => o.op === "fillRect" && o.alpha === 1 && typeof o.fillStyle === "string"
                                       && o.fillStyle.startsWith("rgb("));
  return ctx.ops.slice(i + 1);
};
const draws = ctx => lastFrame(ctx).filter(o => o.op === "drawImage");
const frames = (page, n) => { for (let i = 0; i < n; i++) page.step(34); };
const WINDOW_FRAMES = Math.ceil(wm.GUST_PACE_S / 0.034);
const gustsDuring = (page, scene, n) => {
  let seen = false;
  for (let i = 0; i < n; i++) {
    page.step(34);
    if (Math.abs(scene.field.windX()) > 0.01) seen = true;
  }
  return seen;
};

test("a frame is --bg, the haze, then the prewarmed snow at kamp's 0.5 scale, far to near", () => mounted({}, ({ctx, canvas, scene}) => {
  assert.deepEqual([canvas.width, canvas.height], [195, 422]);
  const frame = lastFrame(ctx);
  assert.equal(frame[0].op, "fillRect", "the haze");
  const d = draws(ctx);
  assert.equal(d.length, scene.field.targetCount());
  assert.ok(d.every(o => o.composite === "source-over"));
}));

test("light pages: flakes, crystal and haze tint toward black; a flip re-tints but never re-bakes the masks", () => mounted({}, ({api, ctx, page, scene}) => {
  scene.pop();
  frames(page, 60);
  assert.equal(scene.maskBakes, 1);
  const bakes = scene.bakes;
  api.setColors({bg: "#ffffff"});
  frames(page, 2);
  assert.ok(scene.bakes > bakes, "the sheets re-baked");
  assert.equal(scene.maskBakes, 1, "the masks are baked once");
  const haze = ctx.gradients.filter(g => g.kind === "linear").at(-1).stops[0][1];
  assert.ok(haze.startsWith("rgba(191,"), haze);  // the accent #ff6b4a, 25% toward black
  const close = draws(ctx).at(-1).img.ctx.ops.find(o => o.op === "fillRect").fillStyle;
  assert.equal(close, "rgb(191,80,56)");
  assert.ok(draws(ctx).every(o => o.composite === "source-over"));
}));

test("prewarm once, never under reduced motion, never again on a resize", () => {
  mounted({}, ({canvas, page, scene}) => {
    const n = flakes(scene.field);
    assert.equal(n, scene.field.targetCount());
    frames(page, 30);
    canvas.clientWidth = 800;
    globalThis.dispatchEvent?.(new Event("resize"));
    frames(page, 2);
    assert.ok(flakes(scene.field) <= scene.field.targetCount());
  });
  mounted({reducedMotion: true}, ({scene}) => assert.equal(flakes(scene.field), 0));
});

test("the first palette lands before live frames, and dips the whole field in one wave after", () => {
  mounted({}, ({api, scene}) => {
    api.setPalette(PAL);  // right after mount: no live frame yet
    const f = scene.field;
    for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.equal(f.gen[i], f.generation);
  });
  mounted({}, ({api, page, scene}) => {
    frames(page, 30);
    const f = scene.field, before = Uint32Array.from(f.gen);
    api.setPalette(PAL);
    for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.equal(f.gen[i], before[i], "no snap");
    assert.equal(gustsDuring(page, scene, 90), false, "the first palette never gusts");
    for (let i = 0; i < POOL_SIZE; i++) if (f.kind[i] !== 0) assert.equal(f.gen[i], f.generation, `flake ${i}`);
  });
});

test("later palettes gust at most once per GUST_PACE_S; one inside the window gusts when it ends", () => mounted({}, ({api, page, scene}) => {
  frames(page, 3);
  api.setPalette(PAL);  // the first: no gust, and it starts both windows
  assert.equal(gustsDuring(page, scene, WINDOW_FRAMES + 15), false);
  api.setPalette(PAL.slice().reverse());
  assert.ok(gustsDuring(page, scene, 30), "a palette after the window gusts at once");
  frames(page, 120);  // the gust has eased out
  assert.equal(scene.field.windX(), 0);
  api.setPalette(PAL);  // inside the window: waits
  frames(page, 10);
  assert.equal(scene.field.windX(), 0);
  assert.ok(gustsDuring(page, scene, WINDOW_FRAMES), "the waiting gust fires when its window ends");
}));

test("a hidden tab drops a waiting gust but keeps the waiting palette", () => mounted({}, ({api, page, scene}) => {
  frames(page, 3);
  api.setPalette(PAL);
  frames(page, 30);
  const gen = scene.field.generation;
  api.setPalette(PAL.slice().reverse());  // inside both windows: waits
  assert.ok(scene.waiting);
  page.setHidden(true);
  page.setHidden(false);
  assert.ok(scene.waiting, "kept");
  assert.equal(gustsDuring(page, scene, WINDOW_FRAMES + 30), false);
  assert.ok(scene.field.generation > gen, "the palette still reached the field");
}));

test("a palette every 400 ms for 60 s: a generation at most every GEN_PACE_S, sheets bounded", () => mounted({}, ({api, page, scene}) => {
  frames(page, 3);
  const f = scene.field, gen0 = f.generation, bakes0 = scene.bakes;
  let maxSheets = 0;
  for (let k = 0; k < 150; k++) {
    api.setPalette(PAL.map((c, i) => ({r: (c.r + 7 * k + i) % 256, g: c.g, b: c.b})));
    frames(page, 12);
    maxSheets = Math.max(maxSheets, scene.sheets.size);
  }
  const gens = f.generation - gen0;
  assert.ok(gens <= Math.ceil(60 / wm.GEN_PACE_S) + 2, `${gens} generations`);
  assert.ok(scene.bakes - bakes0 <= gens, `${scene.bakes - bakes0} bakes`);
  assert.ok(maxSheets <= MAX_GENERATIONS + 1, `${maxSheets} sheets`);
  assert.ok(scene.crystals.size <= MAX_GENERATIONS + 1);
}));

test("a still frame (a hidden tab's theme repaint) advances nothing", () => mounted({}, ({api, page, scene}) => {
  frames(page, 3);
  page.setHidden(true);
  const t = scene.field.elapsed;
  api.setColors({bg: "#ffffff", accent: "#4c55b8"});
  api.setStrength(0.6);
  api.setPalette(PAL);
  assert.equal(scene.field.elapsed, t);
}));

test("reduced motion: the still composition, cached per aspect, and a palette lands in it", () => {
  mounted({reducedMotion: true}, ({api, ctx}) => {
    const d = draws(ctx);
    assert.equal(d.length, 90);
    api.setPalette(PAL);
    const again = draws(ctx);
    assert.deepEqual(again.map(o => [o.x, o.y]), d.map(o => [o.x, o.y]), "the same composition");
    assert.notEqual(again[0].img, d[0].img, "in the new colours");
  });
});

test("the close flake: soft at full alpha, sharp over it at the focus, so it never dips", () => mounted({}, ({page, scene}) => {
  const f = scene.field;
  scene.pop();
  const i = f.closeIndex;
  scene.pop();
  assert.equal(f.closeIndex, i, "pop with one alive does nothing");
  for (let k = 0; k < 300 && f.kind[i] === KIND_CLOSE; k++) {
    page.step(34);
    const ctx = page; void ctx;
  }
  mounted({}, ({ctx, page: p, scene: s}) => {
    s.pop();
    const c = s.field.closeIndex;
    let checked = 0;
    for (let k = 0; k < 300 && s.field.kind[c] === KIND_CLOSE; k++) {
      p.step(34);
      const d = draws(ctx).filter(o => o.img.width === wm.CRYSTAL_SIDE);
      if (!d.length) continue;
      const a = s.field.alpha(c), focus = s.field.focus(c);
      assert.ok(Math.abs(d[0].alpha - Math.min(1, a)) < 1e-9, "soft at full strength");
      if (focus > 0) {
        assert.equal(d.length, 2);
        assert.ok(Math.abs(d[1].alpha - Math.min(1, a * focus)) < 1e-9);
        checked++;
      }
    }
    assert.ok(checked > 10);
  });
}));

test("setStrength scales every flake and the haze; 0 leaves only --bg", () => mounted({}, ({api, ctx, page}) => {
  page.setHidden(true);
  api.setStrength(1);
  const full = draws(ctx).map(o => o.alpha);
  api.setStrength(0.6);
  const calm = draws(ctx).map(o => o.alpha);
  assert.equal(calm.length, full.length);
  full.forEach((a, i) => assert.ok(Math.abs(calm[i] - a * 0.6) < 1e-9 || a * 0.6 >= 1));
  api.setStrength(0);
  assert.deepEqual(lastFrame(ctx), []);
}));

test("dispose drops the sheets and crystals; pop() with no scene is safe; no 2D context, no mount", () => {
  mounted({}, ({page, scene}) => {
    scene.pop();
    frames(page, 5);
    assert.ok(scene.crystals.size > 0);
  });
  assert.equal(lastScene.sheets.size, 0);
  assert.equal(lastScene.crystals.size, 0);
  assert.doesNotThrow(() => wm.pop());
  assert.equal(wm.mount({getContext: () => null, addEventListener() {}}), null);
});

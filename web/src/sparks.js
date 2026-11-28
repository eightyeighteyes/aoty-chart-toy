// "Sparks": campfire sparks in the covers' colours, rising, curling and winking out over a low ember
// glow (AOTY-100). SPDX-License-Identifier: GPL-3.0-or-later
//
// Ported from kamp (github.com/eightyeighteyes/kamp, commit f02bbca) by its author, as plain JS
// with no build step:
//   kamp_ui/src/shared/sparksModel.ts                                   every rule (the field)
//   kamp_ui/src/renderer/src/components/nowplaying/sparks/sparksEngine.ts   the renderer
//   kamp_ui/src/renderer/src/components/nowplaying/sparks/glowSprites.ts    the baked sprites
//   kamp_ui/src/shared/particleUtil.ts, rareSchedule.ts                 small helpers
// It runs on backgrounds.js runCanvas at kamp's tuning: 0.5 scale, dpr capped at 2, 30 fps (user
// decision, 2026-11-28; it judders at 15).
//
// What came across: the pooled field (struct of arrays, so a frame allocates nothing), the steady
// spawn rate, the slow fade in, shimmer and fade out, the ember glow along the bottom, the burst,
// the rare pop (no idle wait: there's no cursor), palette generations with a baked sprite sheet
// each, the reduced-motion still frame, and the prewarm, so a page opens on a lit fire. What didn't:
// the pointer's gust, the art pane and the title's quiet (there's no art pane or title band here),
// and kamp's dev hooks.
//
// What's new here:
//   * The burst was kamp's track change. Here it's a new palette after the first one (a wall burst,
//     a new #1), at most one per BURST_PACE_S; the first palette from the covers never bursts.
//   * A first visit sends a palette about every 400 ms. Each is a generation with its own sheet,
//     and only MAX_GENERATIONS live at once, so unpaced, live sparks would snap to new colours.
//     Palettes reach the field at most once per GEN_PACE_S; the newest waiting one lands when its
//     window ends.
//   * Light pages (AOTY-75, user decision 2026-11-28): 'lighter' does nothing over white, so there
//     sparks draw 'multiply', Bokeh's rule, and the warm-white core takes the spark's own colour.
//     The ember glow is source-over on both.
//   * Safari has no ctx.filter: there the halo's blur is computed (backgrounds.js blurredStops).
//
// The pure parts are tested by node (web/test/sparks.test.mjs), the scene on a stand-in 2D context.
(root => {
  "use strict";

  // web/src/backgrounds.js: loaded first in a page; required in node (its tests).
  const shared = root.aotyBg || (typeof require === "function" ? require("./backgrounds.js") : null);
  if (!shared) return;
  const {PaletteCrossfade, accentPalette, runCanvas, spriteCanvas, Pace, blurredStops, rgba, canFilter} = shared;

  const TAU = Math.PI * 2;
  const lerp = (a, b, t) => a + (b - a) * t;
  const smoothstep = t => {
    const x = Math.max(0, Math.min(1, t));
    return x * x * (3 - 2 * x);
  };
  const clampDt = (dt, max) => Math.min(Math.max(0, dt), max);
  // Seconds until a rare moment: a floor plus an exponential tail, capped (rareSchedule.ts).
  const poissonGap = (u, floor, mean, max) => Math.min(max, floor - mean * Math.log(Math.max(1e-6, u)));
  // Index into weights for a uniform sample u (particleUtil.ts).
  function pick(weights, u) {
    let acc = 0;
    for (let i = 0; i < weights.length; i++) {
      acc += weights[i];
      if (u < acc) return i;
    }
    return weights.length - 1;
  }
  // mulberry32: a deterministic RNG, for the still frame, which must not reshuffle.
  function seededRng(seed) {
    let a = seed;
    return () => {
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // ---- the field (sparksModel.ts) --------------------------------------------------------------
  // Units: pane heights, y down. x runs 0..aspect and y 0 (top)..1 (bottom), so a curl covers the
  // same pixels sideways in a wide pane as in a tall one.
  const KIND_DEAD = 0, KIND_AMBIENT = 1, KIND_BURST = 2, KIND_POP = 3;
  const POOL_SIZE = 260;
  const RESERVED_SLOTS = 24;  // held back from ambient spawning, so a full field can't swallow a burst
  const DENSITY = 80;         // ambient sparks per square pane height
  const MIN_TARGET = 16;
  const DT_MAX = 0.1;         // s; a longer frame is clamped, so nothing jumps
  // Sprite radius per size bucket, in pane heights (one sprite baked per bucket).
  const SIZE_RADIUS = [0.0035, 0.006, 0.009, 0.013];
  const SIZE_BUCKETS = SIZE_RADIUS.length;
  const AMBIENT_SIZES = [0.45, 0.3, 0.17, 0.08];
  const BURST_SIZES = [0.3, 0.35, 0.25, 0.1];
  const SLOT_WEIGHTS = [0.35, 0.25, 0.18, 0.12, 0.1];  // the dominant swatches carry the fire
  // Ambient motion: typical travel is about 0.4 pane heights before a spark winks out.
  const LIFE = [3.5, 6.5], RISE = [0.06, 0.12], RISE_SLOWDOWN = 0.3, SPAWN_Y = [0.7, 1.03];
  const CURL_HZ = [0.08, 0.2], CURL_AMP = [0.01, 0.035], DRIFT = 0.01, RETIRE_MARGIN = 0.05;
  // Steady spawning: the base rate is target / mean life, nudged by how far the count is off. Never
  // "spawn while below", which arrives in clumps and reads as flicker.
  const RATE_K = 0.5, RATE_MAX = 2;
  // Alpha: a slow fade in, a gentle shimmer, a long fade out. Never a per-frame random alpha.
  const FADE_IN_S = 0.8, FADE_OUT_FRAC = 0.45, SHIMMER_HZ = [0.25, 0.8], SHIMMER_DEPTH = 0.3;
  const BASE_ALPHA = [0.55, 0.95];
  // The burst: a log settles.
  const BURST_COUNT = 36, BURST_SPREAD_S = 0.6, BURST_LIFE = [2, 3.5], BURST_RISE = [0.18, 0.32];
  // The rare pop: one spark much higher than the rest, lingering before it winks out.
  const POP_GAP_FLOOR_S = 45, POP_GAP_MEAN_S = 90, POP_GAP_MAX_S = 240;
  const POP_TRAVEL = 0.75, POP_TAU = 1, POP_DRIFT = 0.012, POP_LIFE = [9, 12], POP_FADE_OUT_FRAC = 0.35;
  const MAX_GENERATIONS = 3;  // palette generations alive at once, each with its own sheet
  const STILL_COUNT = 48, STILL_SEED = 767;

  class SparkField {
    constructor(rng, opts = {}) {
      this.rng = rng;
      this.density = opts.density ?? DENSITY;
      const f64 = () => new Float64Array(POOL_SIZE);
      this.kind = new Uint8Array(POOL_SIZE);
      this.x = f64(); this.y = f64(); this.spawnX = f64(); this.spawnY = f64();
      this.age = f64(); this.life = f64(); this.rise = f64(); this.drift = f64();
      this.curlHz = f64(); this.curlAmp = f64(); this.curlPhase = f64();
      this.shimmerHz = f64(); this.shimmerPhase = f64(); this.baseAlpha = f64();
      this.size = new Uint8Array(POOL_SIZE);
      this.slot = new Uint8Array(POOL_SIZE);
      this.gen = new Uint32Array(POOL_SIZE);
      this.elapsed = 0;     // seconds the field has run: every schedule is on this clock
      this.generation = 0;  // the palette generation new sparks are born into
      this.aspect = 1;
      this.live = 0;
      this.freeHint = 0;
      this.spawnAcc = 0;
      this.floorGen = 0;
      this.burstQueue = 0;
      this.burstAcc = 0;
      this.burstGen = 0;
      this.popIndex = -1;
      this.nextPopAt = this.popGap();
    }

    setBounds(aspect) { this.aspect = Math.max(0.05, aspect); }

    // A new palette; returns its generation, which the scene bakes a sheet for. Stopped (or landing
    // a palette), every spark moves to it at once; running, new sparks take it and the old ones
    // wink out, which is the crossfade.
    setPalette(running) {
      this.generation++;
      this.floorGen = running ? Math.max(this.floorGen, this.generation - MAX_GENERATIONS + 1) : this.generation;
      for (let i = 0; i < POOL_SIZE; i++) {
        if (this.kind[i] !== KIND_DEAD && this.gen[i] < this.floorGen) this.gen[i] = this.generation;
      }
      if (this.burstQueue > 0 && this.burstGen < this.floorGen) this.burstGen = this.generation;
      return this.generation;
    }

    // A burst now, in the current generation (kamp's track change, minus its wait for a palette:
    // here the palette is the trigger). One at a time: a second request restarts the queue.
    requestBurst() {
      this.burstQueue = BURST_COUNT;
      this.burstAcc = 0;
      this.burstGen = this.generation;
    }

    // The loop started again: nothing ticked while stopped, so nothing queued may replay late.
    resume() {
      this.burstQueue = 0;
      this.burstAcc = 0;
    }

    forcePop() { if (!this.popAlive()) this.spawnPop(); }

    // The lowest generation any spark may still use; older sheets can go.
    oldestGeneration() { return this.floorGen; }

    targetCount() {
      if (this.density <= 0) return 0;
      const n = Math.round(this.density * this.aspect);
      return Math.min(POOL_SIZE - RESERVED_SLOTS, Math.max(MIN_TARGET, n));
    }
    meanLife() { return (LIFE[0] + LIFE[1]) / 2; }
    maxAmbientRise() { return RISE[1] * LIFE[1] * (1 - RISE_SLOWDOWN / 2); }
    fadeIn(i) { return smoothstep(this.age[i] / FADE_IN_S); }
    alpha(i) {
      if (this.kind[i] === KIND_DEAD) return 0;
      const age = this.age[i], t = age / this.life[i];
      const outFrac = this.kind[i] === KIND_POP ? POP_FADE_OUT_FRAC : FADE_OUT_FRAC;
      const s = Math.sin(TAU * this.shimmerHz[i] * age + this.shimmerPhase[i]);
      const shimmer = 1 - SHIMMER_DEPTH * 0.5 * (1 - s);
      return this.baseAlpha[i] * this.fadeIn(i) * smoothstep((1 - t) / outFrac) * shimmer;
    }

    tick(dtRaw) {
      const dt = clampDt(dtRaw, DT_MAX);
      if (dt <= 0) return;
      this.elapsed += dt;
      this.spawnAmbient(dt);
      this.spawnBurst(dt);
      if (!this.popAlive() && this.elapsed >= this.nextPopAt) this.spawnPop();
      this.integrate(dt);
    }

    integrate(dt) {
      const xMax = this.aspect + RETIRE_MARGIN;
      for (let i = 0; i < POOL_SIZE; i++) {
        const kind = this.kind[i];
        if (kind === KIND_DEAD) continue;
        const age = (this.age[i] += dt);
        if (age >= this.life[i]) {
          this.retire(i);
          continue;
        }
        const curl = this.curlAmp[i] * Math.sin(TAU * this.curlHz[i] * age + this.curlPhase[i]);
        const vy = kind === KIND_POP
          ? -(POP_TRAVEL / POP_TAU) * Math.exp(-age / POP_TAU) - POP_DRIFT
          : -this.rise[i] * (1 - (RISE_SLOWDOWN * age) / this.life[i]);
        const x = (this.x[i] += (curl + this.drift[i]) * dt);
        const y = (this.y[i] += vy * dt);
        if (y < -RETIRE_MARGIN || x < -RETIRE_MARGIN || x > xMax) this.retire(i);
      }
    }

    spawnAmbient(dt) {
      const target = this.targetCount();
      if (target <= 0) return;
      let ambient = 0;
      for (let i = 0; i < POOL_SIZE; i++) if (this.kind[i] === KIND_AMBIENT) ambient++;
      const base = target / this.meanLife();
      const rate = Math.min(RATE_MAX * base, Math.max(0, base * (1 + (RATE_K * (target - ambient)) / target)));
      this.spawnAcc += rate * dt;
      while (this.spawnAcc >= 1) {
        this.spawnAcc -= 1;
        if (POOL_SIZE - this.live <= RESERVED_SLOTS) {  // the reserve is the burst's and the pop's
          this.spawnAcc = 0;
          break;
        }
        const r = this.rng;
        this.spawn(KIND_AMBIENT, r() * this.aspect, lerp(SPAWN_Y[0], SPAWN_Y[1], Math.sqrt(r())),  // denser near the fire
                   AMBIENT_SIZES, this.generation);
      }
    }

    spawnBurst(dt) {
      if (this.burstQueue <= 0) return;
      this.burstAcc += (BURST_COUNT / BURST_SPREAD_S) * dt;
      while (this.burstAcc >= 1 && this.burstQueue > 0) {
        this.burstAcc -= 1;
        this.burstQueue--;
        const r = this.rng;
        const i = this.spawn(KIND_BURST, r() * this.aspect, lerp(0.97, 1.04, r()), BURST_SIZES, this.burstGen);
        if (i < 0) {
          this.burstQueue = 0;
          break;
        }
        this.life[i] = lerp(BURST_LIFE[0], BURST_LIFE[1], r());
        this.rise[i] = lerp(BURST_RISE[0], BURST_RISE[1], r());
      }
    }

    popAlive() { return this.popIndex >= 0 && this.kind[this.popIndex] === KIND_POP; }
    popGap() { return poissonGap(this.rng(), POP_GAP_FLOOR_S, POP_GAP_MEAN_S, POP_GAP_MAX_S); }
    spawnPop() {
      const r = this.rng;
      const i = this.spawn(KIND_POP, r() * this.aspect, 0.97, [0, 0, 0, 1], this.generation);
      if (i < 0) return;
      this.popIndex = i;
      this.life[i] = lerp(POP_LIFE[0], POP_LIFE[1], r());
      this.curlAmp[i] = lerp(0.02, 0.04, r());  // a wider, lazier wander while it lingers
      this.curlHz[i] = lerp(0.05, 0.1, r());
      this.baseAlpha[i] = 1;
      this.slot[i] = 0;
      this.nextPopAt = this.elapsed + this.life[i] + this.popGap();
    }

    // An ambient spark at a given spot (tests, and nothing else).
    place(x, y) { return this.spawn(KIND_AMBIENT, x, y, AMBIENT_SIZES, this.generation); }

    spawn(kind, x, y, sizes, gen) {
      const i = this.freeSlot();
      if (i < 0) return -1;
      const r = this.rng;
      this.kind[i] = kind;
      this.x[i] = this.spawnX[i] = x;
      this.y[i] = this.spawnY[i] = y;
      this.age[i] = 0;
      this.life[i] = lerp(LIFE[0], LIFE[1], r());
      this.rise[i] = lerp(RISE[0], RISE[1], r());
      this.drift[i] = lerp(-DRIFT, DRIFT, r());
      this.curlHz[i] = lerp(CURL_HZ[0], CURL_HZ[1], r());
      this.curlAmp[i] = lerp(CURL_AMP[0], CURL_AMP[1], r());
      this.curlPhase[i] = r() * TAU;
      this.shimmerHz[i] = lerp(SHIMMER_HZ[0], SHIMMER_HZ[1], r());
      this.shimmerPhase[i] = r() * TAU;
      this.baseAlpha[i] = lerp(BASE_ALPHA[0], BASE_ALPHA[1], r());
      this.size[i] = pick(sizes, r());
      this.slot[i] = pick(SLOT_WEIGHTS, r());
      this.gen[i] = gen;
      this.live++;
      return i;
    }
    freeSlot() {
      for (let k = 0; k < POOL_SIZE; k++) {
        const i = (this.freeHint + k) % POOL_SIZE;
        if (this.kind[i] === KIND_DEAD) {
          this.freeHint = (i + 1) % POOL_SIZE;
          return i;
        }
      }
      return -1;
    }
    retire(i) {
      this.kind[i] = KIND_DEAD;
      this.live--;
    }
  }

  // Reduced motion's still frame: a fixed composition, denser and larger near the fire, fading as
  // the sparks rise, across the whole pane (kamp laid it out around the art; there's none here).
  function stillFrame(aspect) {
    const r = seededRng(STILL_SEED), out = [];
    for (let k = 0; k < STILL_COUNT; k++) {
      const nx = r(), ny = 1 - 0.85 * Math.pow(r(), 1.4);  // most near the bottom
      const sizeU = r(), slotU = r(), alphaU = r();
      out.push({
        x: nx * aspect, y: ny,
        size: Math.min(SIZE_BUCKETS - 1, Math.floor(sizeU * SIZE_BUCKETS * (0.4 + 0.6 * ny))),
        slot: pick(SLOT_WEIGHTS, slotU),
        alpha: Math.min(1, (0.25 + 0.6 * ny) * lerp(0.75, 1, alphaU)),
      });
    }
    return out;
  }

  // ---- the sprites (glowSprites.ts) ------------------------------------------------------------
  // One drawImage per spark, of a sprite baked per palette slot and size bucket at backing
  // resolution, blur included (never a CSS filter, or a gradient per spark per frame).
  const CORE = {r: 255, g: 238, b: 210};  // the core leans warm white, so even a cool palette reads as fire
  const CORE_STOP = 0.3, HALO_SCALE = 2.5, HALO_ALPHA = 0.35;

  // A sheet: sprites[slot][size] and half (each sprite's half side, backing px). radii are the core
  // radius per bucket and blur the halo's sigma, both in backing px. On a light page the core takes
  // the spark's own colour (warm white multiplied over white is nothing).
  function bakeSheet(colors, radii, blur, light) {
    const pad = blur > 0 ? Math.ceil(3 * blur) : 0;
    const half = radii.map(r => Math.max(1, Math.ceil(r * HALO_SCALE) + pad));
    const sprites = colors.map(c => radii.map((r, b) => {
      const side = half[b] * 2;
      const {canvas, ctx} = spriteCanvas(side);
      if (!ctx) return canvas;
      const cx = half[b], radius = Math.max(0.5, r), haloR = radius * HALO_SCALE * 0.6;
      // Two passes: only the halo is blurred, and a crisp core goes over it. Blurring the whole
      // spark spreads a 3 px core so thin it all but vanishes.
      if (blur > 0 && canFilter(ctx)) {
        ctx.filter = `blur(${blur}px)`;
        ctx.fillStyle = rgba(c, HALO_ALPHA);
        ctx.beginPath();
        ctx.arc(cx, cx, haloR, 0, TAU);
        ctx.fill();
        ctx.filter = "none";
      } else {
        // Safari: the same blurred disc, computed (a flat disc's stops, blurred by sigma).
        const {R, stops} = blurredStops([{at: 0, c, a: HALO_ALPHA}, {at: 1, c, a: HALO_ALPHA}], haloR, blur);
        const g = ctx.createRadialGradient(cx, cx, 0, cx, cx, R);
        for (const s of stops) g.addColorStop(s.at, rgba(s.c, s.a));
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, side, side);
      }
      const g = ctx.createRadialGradient(cx, cx, 0, cx, cx, radius);
      g.addColorStop(0, rgba(light ? c : CORE, 1));
      g.addColorStop(CORE_STOP, rgba(c, 0.9));
      g.addColorStop(1, rgba(c, 0));
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cx, radius, 0, TAU);
      ctx.fill();
      return canvas;
    }));
    return {sprites, half};
  }

  // ---- the renderer's tunables (sparksEngine.ts) -----------------------------------------------
  const RES_SCALE = 0.5, MAX_DPR = 2, FPS = 30;
  const SPARK_BLUR_CSS = 6;      // the halo's blur, CSS px
  const REBAKE_TOLERANCE = 0.05; // re-bake when the backing pane height moves this much
  const CROSSFADE_MS = 1500;     // the ember's recolour; sparks recolour by turnover
  const EMBER_H = 0.22, EMBER_ALPHA = 0.16;
  const MIN_ALPHA = 0.01;
  const PREWARM_S = 6, PREWARM_DT = 1 / 30;  // a page opens on a lit fire, never an empty one
  const GEN_PACE_S = 2.5;   // a new generation at most this often: 3 alive cover a spark's 6.5 s life
  const BURST_PACE_S = 7;   // Chapel's and Bokeh's pace: a first visit's wall bursts never strobe

  // ---- the scene, on backgrounds.js runCanvas --------------------------------------------------
  let latest = null;  // the newest scene, for pop() (a by-hand check: a pop comes every 45-240 s)

  function scene({accent: initialAccent, reducedMotion = false, rng = Math.random} = {}) {
    let accent = initialAccent;
    let art = false;        // a palette from the covers has arrived
    let drawnLive = false;  // a live frame has drawn
    let warmed = false, strength = 1, elapsed = 0;
    const field = new SparkField(rng);
    const fallback = () => accentPalette(accent).colors;
    const ember = new PaletteCrossfade(fallback(), CROSSFADE_MS);
    const genPace = new Pace(GEN_PACE_S), burstPace = new Pace(BURST_PACE_S);
    let waiting = null;  // the newest palette held back by genPace
    const colorsByGen = new Map(), sheets = new Map();
    let bakedFor = 0, bakedScale = 0, bakedLight = null, paneH = 0, scale = 1, light = false;
    let still = null, stillAspect = 0;
    let bakes = 0;

    function bake(gen) {
      const colors = colorsByGen.get(gen);
      if (!colors || paneH <= 0) return;
      sheets.set(gen, bakeSheet(colors, SIZE_RADIUS.map(r => r * paneH * scale), SPARK_BLUR_CSS * scale, light));
      bakes++;
    }
    function bakeAll() {
      bakedFor = paneH * scale;
      bakedScale = scale;
      bakedLight = light;
      for (const gen of colorsByGen.keys()) bake(gen);
    }
    function prune() {
      const oldest = field.oldestGeneration();
      for (const gen of [...colorsByGen.keys()]) {
        if (gen < oldest) {
          colorsByGen.delete(gen);
          sheets.delete(gen);
        }
      }
    }
    // A palette into the field: a new generation and its sheet. land: every spark takes it at once.
    function apply(colors, land) {
      const gen = field.setPalette(!land);
      colorsByGen.set(gen, colors);
      prune();
      bake(gen);
      ember.set(colors, !land);
      waiting = null;
    }
    apply(fallback(), true);

    function burst() {
      if (waiting) apply(waiting, false);  // a burst rises in the newest colours
      field.requestBurst();
    }

    function tick(dt) {
      field.tick(dt);  // clamps dt itself
      ember.tick(clampDt(dt, DT_MAX) * 1000);
      if (genPace.due(elapsed) && waiting) apply(waiting, false);
      if (burstPace.due(elapsed)) burst();
    }

    function drawSprite(ctx, sheet, slot, size, px, py, alpha) {
      const k = alpha * strength;
      if (k < MIN_ALPHA) return;
      const sprite = sheet.sprites[slot % sheet.sprites.length]?.[size];
      if (!sprite) return;
      const half = sheet.half[size] / scale;  // CSS px
      ctx.globalAlpha = Math.min(1, k);
      ctx.drawImage(sprite, px - half, py - half, half * 2, half * 2);
    }

    // The ember glow: the dominant colour along the bottom, source-over on dark and light pages.
    function drawEmber(ctx, w, h) {
      const c = ember.current()[0];
      if (!c || strength <= 0) return;
      const g = ctx.createLinearGradient(0, h * (1 - EMBER_H), 0, h);
      g.addColorStop(0, rgba(c, 0));
      g.addColorStop(1, rgba(c, EMBER_ALPHA * strength));
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = 1;
      ctx.fillStyle = g;
      ctx.fillRect(0, h * (1 - EMBER_H), w, h * EMBER_H);
    }

    const s = {
      field,
      get bakes() { return bakes; },
      get sheets() { return sheets; },
      get waiting() { return waiting; },
      pop() { field.forcePop(); },
      onStart() {
        field.resume();
        burstPace.pending = false;  // a burst is "this just happened": it never fires late
      },
      draw(ctx, frame) {
        const {w, h} = frame;
        if (!(w > 0 && h > 0)) return;
        scale = frame.scale;
        light = !!frame.light;
        paneH = h;
        field.setBounds(w / h);
        if (light !== bakedLight || scale !== bakedScale || Math.abs(paneH * scale - bakedFor) > bakedFor * REBAKE_TOLERANCE) {
          bakeAll();
        }
        drawEmber(ctx, w, h);
        ctx.globalCompositeOperation = light ? "multiply" : "lighter";
        if (frame.atRest) {
          if (!still || stillAspect !== w / h) {
            still = stillFrame(w / h);
            stillAspect = w / h;
          }
          const sheet = sheets.get(field.generation);
          if (sheet) for (const p of still) drawSprite(ctx, sheet, p.slot, p.size, p.x * h, p.y * h, p.alpha);
          return;
        }
        if (!warmed && !reducedMotion) {
          warmed = true;
          for (let t = 0; t < PREWARM_S; t += PREWARM_DT) field.tick(PREWARM_DT);
        }
        elapsed = frame.elapsed;
        if (!frame.still) {
          drawnLive = true;
          tick(frame.dt);
        }
        for (let i = 0; i < POOL_SIZE; i++) {
          if (field.kind[i] === KIND_DEAD) continue;
          const sheet = sheets.get(field.gen[i]) || sheets.get(field.generation);
          if (sheet) drawSprite(ctx, sheet, field.slot[i], field.size[i], field.x[i] * h, field.y[i] * h, field.alpha(i));
        }
      },
      // A palette from the covers. The first lands (every spark takes it, no burst), whenever it
      // arrives: a chart's #1 comes from a CORS load after the first live frames. It starts both
      // windows. Later ones: stopped, they land at once; running, they reach the field at most once
      // per GEN_PACE_S, and burst at most once per BURST_PACE_S.
      setPalette(colors, running) {
        if (!art || !running) {
          const first = !art;
          art = true;
          apply(colors, true);
          if (first) {
            genPace.request(elapsed);
            burstPace.request(elapsed);
          }
          return;
        }
        waiting = colors;
        if (genPace.request(elapsed)) apply(colors, false);
        if (drawnLive && burstPace.request(elapsed)) burst();
      },
      // The page's accent changed (a theme): it's the palette until the covers' arrives. A new --bg
      // reaches draw as frame.light, which re-bakes on a scheme flip.
      setColors({accent: nextAccent}) {
        if (!nextAccent || nextAccent === accent) return;
        accent = nextAccent;
        if (!art) apply(fallback(), true);
      },
      setStrength(v) { strength = v; },
      dispose() {
        sheets.clear();
        colorsByGen.clear();
        waiting = null;
        if (latest === s) latest = null;
      },
    };
    latest = s;
    return s;
  }

  const SPEC = {fps: FPS, resScale: RES_SCALE, maxDpr: MAX_DPR, scene};
  // Run Sparks on canvas: backgrounds.js's engine contract (runCanvas).
  const mount = (canvas, opts = {}) => runCanvas(canvas, opts, SPEC);
  // The rare pop now, on the newest Sparks: aotySparks.pop() in the console, for the by-hand check.
  const pop = () => { if (latest) latest.pop(); };

  const api = {KIND_DEAD, KIND_AMBIENT, KIND_BURST, KIND_POP, POOL_SIZE, RESERVED_SLOTS, SIZE_RADIUS, SIZE_BUCKETS,
               SHIMMER_HZ, BURST_COUNT, MAX_GENERATIONS, MIN_TARGET, SparkField, stillFrame, seededRng, pick,
               poissonGap, bakeSheet, HALO_ALPHA, CORE, GEN_PACE_S, BURST_PACE_S, PREWARM_S, SPEC, mount, pop};
  root.aotySparks = api;
  shared.register("sparks", api);  // loaded on demand: the page's load("sparks") waits for this
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

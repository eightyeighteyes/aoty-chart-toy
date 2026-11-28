// "Wintermute": a subdued, multihued snowfall in the covers' colours (AOTY-101).
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Ported from kamp (github.com/eightyeighteyes/kamp, commit f02bbca) by its author, as plain JS
// with no build step:
//   kamp_ui/src/shared/wintermuteModel.ts                                     every rule (the field)
//   kamp_ui/src/renderer/src/components/nowplaying/wintermute/wintermuteEngine.ts  the renderer
//   kamp_ui/src/renderer/src/components/nowplaying/wintermute/flakeSprites.ts      flakes and crystal
//   kamp_ui/src/shared/recolorDips.ts      the staggered recolour, now backgrounds.js RecolorDips
// It runs on backgrounds.js runCanvas at kamp's tuning: 0.5 scale, dpr capped at 2, 30 fps (user
// decision, 2026-11-28).
//
// What came across: the pooled field (struct of arrays), three depth layers with their blur baked
// in, flakes that never die but are reborn on the inflow boundary (the top, and the upwind side
// while a gust blows), the gust, the staggered recolour dip, the faint haze from the top, the rare
// close crystal with its two focus levels (soft at full strength, sharp over it at the focus amount:
// never a crossfade, which dips to about 75% at its midpoint), the reduced-motion still frame, and
// the prewarm. What didn't: the cursor's swirl and drag, the art pane and the title's quiet, and
// kamp's dev hooks.
//
// What's new here:
//   * The gust was kamp's track change. Here it's a new palette after the first one, at most once
//     per GUST_PACE_S; one inside the window gusts when the window ends.
//   * Palettes reach the field at most once per GEN_PACE_S. A first visit sends one every ~400 ms;
//     a recolour wave takes up to 2.3 s, so with 3 generations alive a 4 s pace lets each wave end
//     before the next forces another.
//   * The first palette from the covers lands on every flake before the first live frame; after
//     live frames (a chart's #1 arrives by a CORS load) it's one staggered dip wave over the whole
//     field. Sparks lands it either way, but a flake has no life timer: fallback-coloured flakes
//     would linger until they fell off the pane.
//   * Light pages (AOTY-75, user decision 2026-11-28): kamp pulls each swatch 45% toward white,
//     snow that vanishes on white. There it's pulled 25% toward black instead, still drawn
//     source-over; the crystal too, and the haze.
//   * Safari has no ctx.filter: flakes blur by a computed gradient (backgrounds.js blurredStops),
//     and the crystal's soft focus is resampled (drawn down small and back up, smoothed).
//
// The pure parts are tested by node (web/test/wintermute.test.mjs), the scene on a stand-in 2D
// context.
(root => {
  "use strict";

  // web/src/backgrounds.js: loaded first in a page; required in node (its tests).
  const shared = root.aotyBg || (typeof require === "function" ? require("./backgrounds.js") : null);
  if (!shared) return;
  const {PaletteCrossfade, accentPalette, runCanvas, spriteCanvas, Pace, RecolorDips, blurredStops, rgba,
         canFilter} = shared;

  const TAU = Math.PI * 2;
  const lerp = (a, b, t) => a + (b - a) * t;
  const smoothstep = t => {
    const x = Math.max(0, Math.min(1, t));
    return x * x * (3 - 2 * x);
  };
  const clampDt = (dt, max) => Math.min(Math.max(0, dt), max);
  const poissonGap = (u, floor, mean, max) => Math.min(max, floor - mean * Math.log(Math.max(1e-6, u)));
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

  // ---- the field (wintermuteModel.ts) ------------------------------------------------------------
  // Units: pane heights, y down. x runs 0..aspect and y 0 (top)..1 (bottom).
  const KIND_DEAD = 0, KIND_FLAKE = 1, KIND_CLOSE = 2;
  const POOL_SIZE = 240;
  const RESERVED_SLOTS = 2;  // held back, so a full field never blocks the close flake
  const DENSITY = 95, MIN_TARGET = 24;
  const DT_MAX = 0.1;
  const FILL_S = 3;        // a raised target fills in over about this long, never in one frame
  const FADE_IN_S = 1.2;   // a flake born inside the pane fades in
  const EDGE = 0.03, EXIT = 0.06, EXIT_TOP = 0.5;
  // Depth layers, far to near: near flakes are larger, faster, more blurred, and few.
  const LAYER_FAR = 0, LAYER_MID = 1, LAYER_NEAR = 2, LAYERS = 3;
  const LAYER_RADIUS = [0.0032, 0.0062, 0.012];  // sprite core, pane heights
  const LAYER_WEIGHTS = [0.55, 0.33, 0.12];
  const NEAR_MAX = 18;
  const LAYER_FALL = [0.035, 0.06, 0.1], FALL_SPREAD = 0.2;
  const LAYER_SWAY = [0.006, 0.011, 0.018], SWAY_HZ = [0.06, 0.16];
  const DRIFT = 0.004;
  const LAYER_WIND = [0.6, 0.8, 1];  // parallax: near flakes feel the gust most
  const LAYER_ALPHA = [0.4, 0.55, 0.45], ALPHA_SPREAD = [0.7, 1];
  const SLOT_WEIGHTS = [0.32, 0.24, 0.18, 0.14, 0.12];
  // The gust: a soft sideways breath, then calm. The level ramps linearly and the wind is its
  // smoothstep, so it starts and ends with zero slope.
  const GUST_PEAK = 0.25, GUST_ATTACK_S = 0.8, GUST_HOLD_S = 0.8, GUST_RELEASE_S = 2;
  const MAX_GENERATIONS = 3;
  const SWAP_SPREAD_S = 1.5, SWAP_DIP_S = 0.8, SWAP_AT_DIP = 0.05;
  // The rare close flake: one large crystal drifting near the camera, in sharp focus for a moment.
  const CLOSE_GAP_FLOOR_S = 60, CLOSE_GAP_MEAN_S = 120, CLOSE_GAP_MAX_S = 300;
  const CLOSE_RADIUS = 0.05, CLOSE_START_SCALE = 0.45, CLOSE_FALL = 0.06;
  const CLOSE_SWAY = 0.01, CLOSE_SWAY_HZ = 0.07, CLOSE_SPIN = 0.12, CLOSE_ALPHA = 0.9, CLOSE_FADE_IN_S = 1.5;
  const FOCUS_START_S = 2, FOCUS_IN_S = 2.5, FOCUS_HOLD_S = 1.2, FOCUS_OUT_S = 2.5, CLOSE_MAX_LIFE_S = 60;
  const STILL_COUNT = 90, STILL_NEAR_MAX = 6, STILL_SEED = 768;

  class SnowField {
    constructor(rng, opts = {}) {
      this.rng = rng;
      this.density = opts.density ?? DENSITY;
      const f64 = () => new Float64Array(POOL_SIZE);
      this.kind = new Uint8Array(POOL_SIZE);
      this.layer = new Uint8Array(POOL_SIZE);
      this.x = f64(); this.y = f64(); this.age = f64(); this.fall = f64(); this.drift = f64();
      this.swayAmp = f64(); this.swayHz = f64(); this.swayPhase = f64(); this.baseAlpha = f64();
      this.slot = new Uint8Array(POOL_SIZE);
      this.spawnX = f64(); this.spawnY = f64();
      this.respawnTick = f64().fill(-1);
      this.recolor = new RecolorDips(POOL_SIZE, rng, {maxGenerations: MAX_GENERATIONS, spreadS: SWAP_SPREAD_S,
                                                      dipS: SWAP_DIP_S, swapAtDip: SWAP_AT_DIP});
      this.isLive = i => this.kind[i] !== KIND_DEAD;
      this.elapsed = 0;  // seconds the field has run: every schedule is on this clock
      this.closeIndex = -1;
      this.inflow = {top: 0, left: 0, right: 0};  // births on each boundary (tests)
      this.aspect = 1;
      this.flakes = 0;
      this.nearLive = 0;
      this.fillAcc = 0;
      this.freeHint = 0;
      this.ticks = 0;
      this.gustT = Infinity;  // time since the gust began
      this.gustLevel = 0;     // 0..1, linear; the wind is its smoothstep
      this.gustSign = 1;
      this.nextCloseAt = this.closeGap();
    }

    get gen() { return this.recolor.gen; }
    get generation() { return this.recolor.generation; }

    setBounds(aspect) { this.aspect = Math.max(0.05, aspect); }

    // Fill the pane to its target at once, spread top to bottom, already faded in.
    prewarm() {
      const target = this.targetCount();
      while (this.flakes < target) {
        const i = this.spawnFlake(this.rng() * this.aspect, this.rng(), this.pickLayer());
        if (i < 0) break;
        this.age[i] = FADE_IN_S;
      }
    }

    // A new palette; returns its generation. Stopped, every flake takes it at once. Running, new
    // flakes are born into it and flakes past the cap dip to it; all: every flake dips to it.
    setPalette(running, all = false) { return this.recolor.setPalette(running, this.elapsed, this.isLive, all); }

    // A gust now (kamp's track change, minus its wait for a palette: here the palette is the cause).
    // A gust still blowing keeps its direction: a reversal would jump the wind.
    requestGust() {
      if (this.gustLevel === 0) this.gustSign = this.rng() < 0.5 ? -1 : 1;
      this.gustT = 0;
    }

    // The loop started again. A gust frozen mid-blow eases out from where it was.
    resume() { this.gustT = Infinity; }

    forceClose() { if (!this.closeAlive()) this.spawnClose(); }

    targetCount() {
      if (this.density <= 0) return 0;
      return Math.min(POOL_SIZE - RESERVED_SLOTS, Math.max(MIN_TARGET, Math.round(this.density * this.aspect)));
    }
    windX() { return this.gustSign * GUST_PEAK * smoothstep(this.gustLevel); }
    oldestGenerationInUse() { return this.recolor.oldestInUse(this.isLive); }
    respawnedThisTick(i) { return this.respawnTick[i] === this.ticks; }
    dip(i) { return this.recolor.dip(i, this.elapsed); }
    alpha(i) {
      const kind = this.kind[i];
      if (kind === KIND_DEAD) return 0;
      if (kind === KIND_CLOSE) return CLOSE_ALPHA * smoothstep(this.age[i] / CLOSE_FADE_IN_S) * this.dip(i);
      return LAYER_ALPHA[this.layer[i]] * this.baseAlpha[i] * smoothstep(this.age[i] / FADE_IN_S) * this.dip(i);
    }
    // The close flake's focus: exactly 0, eased to exactly 1, held, eased back to 0.
    focus(i) {
      if (this.kind[i] !== KIND_CLOSE) return 0;
      const a = this.age[i] - FOCUS_START_S;
      if (a <= 0) return 0;
      if (a < FOCUS_IN_S) return smoothstep(a / FOCUS_IN_S);
      const out = a - FOCUS_IN_S - FOCUS_HOLD_S;
      if (out <= 0) return 1;
      return 1 - smoothstep(out / FOCUS_OUT_S);
    }
    // It grows as it drifts toward the camera.
    closeRadius(i) { return CLOSE_RADIUS * lerp(CLOSE_START_SCALE, 1, smoothstep(this.age[i] / (FOCUS_START_S + FOCUS_IN_S))); }
    angle(i) { return this.swayPhase[i] + CLOSE_SPIN * this.age[i]; }

    tick(dtRaw) {
      const dt = clampDt(dtRaw, DT_MAX);
      if (dt <= 0) return;
      this.elapsed += dt;
      this.ticks++;
      this.updateGust(dt);
      this.fill(dt);
      if (!this.closeAlive() && this.elapsed >= this.nextCloseAt && !this.spawnClose()) {
        this.nextCloseAt = this.elapsed + this.closeGap();
      }
      this.integrate(dt);
    }

    updateGust(dt) {
      this.gustT += dt;
      const target = this.gustT < GUST_ATTACK_S + GUST_HOLD_S ? 1 : 0;
      const step = target - this.gustLevel;
      this.gustLevel += Math.max(-dt / GUST_RELEASE_S, Math.min(dt / GUST_ATTACK_S, step));
      if (this.gustLevel < 0) this.gustLevel = 0;
    }

    fill(dt) {
      const target = this.targetCount();
      if (this.flakes >= target) {
        this.fillAcc = 0;
        return;
      }
      this.fillAcc += (target / FILL_S) * dt;
      while (this.fillAcc >= 1 && this.flakes < target) {
        this.fillAcc -= 1;
        if (this.spawnFlake(this.rng() * this.aspect, this.rng(), this.pickLayer()) < 0) break;
      }
    }

    integrate(dt) {
      const wind = this.windX(), target = this.targetCount();
      for (let i = 0; i < POOL_SIZE; i++) {
        const kind = this.kind[i];
        if (kind === KIND_DEAD) continue;
        const age = (this.age[i] += dt);
        this.recolor.step(i, this.elapsed);
        if (kind === KIND_CLOSE) {
          this.stepClose(i, age);
          continue;
        }
        const vx = this.swayAmp[i] * Math.sin(TAU * this.swayHz[i] * age + this.swayPhase[i]) + this.drift[i]
                 + wind * LAYER_WIND[this.layer[i]];
        const x = (this.x[i] += vx * dt);
        const y = (this.y[i] += this.fall[i] * dt);
        if (y > 1 + EXIT || y < -EXIT_TOP || x < -EXIT || x > this.aspect + EXIT) {
          if (this.flakes > target) this.retire(i);
          else this.respawn(i, wind);
        }
      }
    }

    pickLayer() {
      const l = pick(LAYER_WEIGHTS, this.rng());
      return l === LAYER_NEAR && this.nearLive >= NEAR_MAX ? LAYER_MID : l;
    }

    spawnFlake(x, y, layer) {
      if (this.flakes >= POOL_SIZE - RESERVED_SLOTS) return -1;
      const i = this.freeSlot();
      if (i < 0) return -1;
      this.kind[i] = KIND_FLAKE;
      this.layer[i] = layer;
      this.flakes++;
      if (layer === LAYER_NEAR) this.nearLive++;
      this.dress(i);
      this.x[i] = x;
      this.y[i] = y;
      this.age[i] = 0;
      return i;
    }

    // Re-randomize a flake's own motion and colour, keeping its layer.
    dress(i) {
      const r = this.rng, layer = this.layer[i];
      this.fall[i] = LAYER_FALL[layer] * lerp(1 - FALL_SPREAD, 1 + FALL_SPREAD, r());
      this.drift[i] = lerp(-DRIFT, DRIFT, r());
      this.swayAmp[i] = LAYER_SWAY[layer] * lerp(0.6, 1.2, r());
      this.swayHz[i] = lerp(SWAY_HZ[0], SWAY_HZ[1], r());
      this.swayPhase[i] = r() * TAU;
      this.baseAlpha[i] = lerp(ALPHA_SPREAD[0], ALPHA_SPREAD[1], r());
      this.slot[i] = pick(SLOT_WEIGHTS, r());
      this.recolor.assign(i);
    }

    // Rebirth on the inflow boundary: the top, or the upwind side in proportion to the wind's flux
    // through it. Already off screen, so no fade-in.
    respawn(i, wind) {
      this.dress(i);
      this.age[i] = FADE_IN_S;
      this.respawnTick[i] = this.ticks;
      const r = this.rng;
      const wx = Math.abs(wind * LAYER_WIND[this.layer[i]]);
      const side = wx / (wx + this.fall[i] * this.aspect);
      if (r() < side) {
        this.x[i] = wind > 0 ? -EDGE : this.aspect + EDGE;
        this.y[i] = r();
        if (wind > 0) this.inflow.left++;
        else this.inflow.right++;
      } else {
        this.x[i] = r() * this.aspect;
        this.y[i] = -EDGE;
        this.inflow.top++;
      }
    }

    // A flake at a given spot (tests, and nothing else).
    place(x, y, layer) { return this.spawnFlake(x, y, layer); }

    closeAlive() { return this.closeIndex >= 0 && this.kind[this.closeIndex] === KIND_CLOSE; }
    closeGap() { return poissonGap(this.rng(), CLOSE_GAP_FLOOR_S, CLOSE_GAP_MEAN_S, CLOSE_GAP_MAX_S); }
    closeSway(phase, age) {
      const w = TAU * CLOSE_SWAY_HZ;
      return (CLOSE_SWAY / w) * (Math.cos(phase) - Math.cos(w * age + phase));
    }
    // Choose where the close flake peaks in focus, anywhere on the pane (there's no art to avoid),
    // then run its path back to where it must start.
    spawnClose() {
      const r = this.rng, w = this.aspect;
      const mx = CLOSE_RADIUS + (2 * CLOSE_SWAY) / (TAU * CLOSE_SWAY_HZ) + 0.005;
      const my = CLOSE_RADIUS + (CLOSE_FALL * FOCUS_HOLD_S) / 2 + 0.005;
      if (w - mx <= mx || 1 - my <= my) return false;
      const peakX = lerp(mx, w - mx, r()), peakY = lerp(my, 1 - my, r());
      const i = this.freeSlot();
      if (i < 0) return false;
      const phase = r() * TAU, tPeak = FOCUS_START_S + FOCUS_IN_S + FOCUS_HOLD_S / 2;
      this.kind[i] = KIND_CLOSE;
      this.layer[i] = LAYER_NEAR;
      this.age[i] = 0;
      this.swayPhase[i] = phase;
      this.slot[i] = 0;
      this.recolor.assign(i);
      this.x[i] = this.spawnX[i] = peakX - this.closeSway(phase, tPeak);
      this.y[i] = this.spawnY[i] = peakY - CLOSE_FALL * tPeak;
      this.closeIndex = i;
      this.nextCloseAt = this.elapsed + (1 + CLOSE_RADIUS - this.spawnY[i]) / CLOSE_FALL + this.closeGap();
      return true;
    }
    // An exact path, so where it peaks is where it was aimed.
    stepClose(i, age) {
      this.x[i] = this.spawnX[i] + this.closeSway(this.swayPhase[i], age);
      this.y[i] = this.spawnY[i] + CLOSE_FALL * age;
      if (this.y[i] - this.closeRadius(i) > 1 || age > CLOSE_MAX_LIFE_S) {
        this.kind[i] = KIND_DEAD;
        this.closeIndex = -1;
      }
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
      if (this.layer[i] === LAYER_NEAR) this.nearLive--;
      this.kind[i] = KIND_DEAD;
      this.flakes--;
    }
  }

  // Reduced motion's still frame: a fixed composition in all three layers across the whole pane
  // (kamp laid it out around the art and the title; there are none here).
  function stillFrame(aspect) {
    const r = seededRng(STILL_SEED), out = [];
    let near = 0;
    for (let k = 0; k < STILL_COUNT; k++) {
      const nx = r(), ny = r();
      let layer = pick(LAYER_WEIGHTS, r());
      const slotU = r(), alphaU = r();
      if (layer === LAYER_NEAR && near >= STILL_NEAR_MAX) layer = LAYER_MID;
      if (layer === LAYER_NEAR) near++;
      out.push({x: nx * aspect, y: ny, layer, slot: pick(SLOT_WEIGHTS, slotU),
                alpha: LAYER_ALPHA[layer] * lerp(ALPHA_SPREAD[0], ALPHA_SPREAD[1], alphaU)});
    }
    return out;
  }

  // ---- the sprites (flakeSprites.ts) -----------------------------------------------------------
  // How far each swatch is pulled toward white on a dark page, so it reads as snow and not
  // confetti; toward black on a light one (AOTY-75), so it reads at all.
  const WHITE_MIX = 0.45, BLACK_MIX = 0.25;
  const CORE_STOP = 0.35;
  function snowTint(c, light) {
    if (light) return {r: Math.round(c.r * (1 - BLACK_MIX)), g: Math.round(c.g * (1 - BLACK_MIX)), b: Math.round(c.b * (1 - BLACK_MIX))};
    return {r: Math.round(c.r + (255 - c.r) * WHITE_MIX), g: Math.round(c.g + (255 - c.g) * WHITE_MIX),
            b: Math.round(c.b + (255 - c.b) * WHITE_MIX)};
  }

  // A sheet: sprites[slot][layer] and half (each sprite's half side, backing px). radii and blurs are
  // per layer, in backing px.
  function bakeFlakeSheet(colors, radii, blurs, light) {
    const half = radii.map((r, l) => Math.max(1, Math.ceil(r + (blurs[l] > 0 ? Math.ceil(3 * blurs[l]) : 0))));
    const sprites = colors.map(raw => {
      const c = snowTint(raw, light);
      return radii.map((r, l) => {
        const side = half[l] * 2;
        const {canvas, ctx} = spriteCanvas(side);
        if (!ctx) return canvas;
        const cx = half[l], radius = Math.max(0.75, r);
        const stops = [{at: 0, c, a: 1}, {at: CORE_STOP, c, a: 0.85}, {at: 1, c, a: 0}];
        let R = radius, out = stops;
        if (blurs[l] > 0 && canFilter(ctx)) ctx.filter = `blur(${blurs[l]}px)`;
        else ({R, stops: out} = blurredStops(stops, radius, blurs[l]));
        const g = ctx.createRadialGradient(cx, cx, 0, cx, cx, R);
        for (const s of out) g.addColorStop(s.at, rgba(s.c, s.a));
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, side, side);
        return canvas;
      });
    });
    return {sprites, half};
  }

  // The close flake: a six-armed crystal, baked once as a white mask in two focus levels at a fixed
  // high resolution, so its arms stay crisp when drawn down. A palette only tints the masks.
  const CRYSTAL_SIDE = 256;
  const ARM_W = CRYSTAL_SIDE * 0.022;
  const CRYSTAL_SOFT_BLUR = 9;  // px at CRYSTAL_SIDE
  const CRYSTAL_PAD = 0.1;      // of the side, so the soft level's blur isn't clipped
  // Safari's soft level: the sharp mask drawn down to RESAMPLE_SIDES in turn, then back up, each
  // step smoothed. Measured against the filter in headless Chrome (CLAUDE.md, "Wintermute").
  const RESAMPLE_SIDES = [64, 16];
  const WHITE = {r: 255, g: 255, b: 255};

  function drawCrystal(ctx, side) {
    const c = side / 2, arm = side * (0.5 - CRYSTAL_PAD);
    ctx.strokeStyle = "#fff";
    ctx.fillStyle = "#fff";
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.translate(c, c);
    for (let k = 0; k < 6; k++) {
      ctx.save();
      ctx.rotate((k * Math.PI) / 3);
      ctx.lineWidth = ARM_W;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(arm, 0);
      ctx.stroke();
      // Branches shorten toward the tip, at 60 degrees off the arm.
      ctx.lineWidth = ARM_W * 0.8;
      for (const [at, len] of [[0.32, 0.3], [0.55, 0.24], [0.76, 0.15]]) {
        const bx = arm * at, bl = arm * len;
        ctx.beginPath();
        ctx.moveTo(bx + bl * 0.5, -bl * 0.866);
        ctx.lineTo(bx, 0);
        ctx.lineTo(bx + bl * 0.5, bl * 0.866);
        ctx.stroke();
      }
      ctx.restore();
    }
    ctx.beginPath();
    for (let k = 0; k < 6; k++) {
      const a = (k * Math.PI) / 3 + Math.PI / 6, r = arm * 0.12;
      if (k === 0) ctx.moveTo(r * Math.cos(a), r * Math.sin(a));
      else ctx.lineTo(r * Math.cos(a), r * Math.sin(a));
    }
    ctx.closePath();
    ctx.fill();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
  }

  const smooth = ctx => {
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
  };
  // A blur without ctx.filter: down through RESAMPLE_SIDES and back up to side, smoothed each time.
  function resampleBlur(src, side) {
    let from = src, fromSide = side;
    for (const s of RESAMPLE_SIDES) {
      const {canvas, ctx} = spriteCanvas(s);
      if (!ctx) return {img: from, side: fromSide};
      smooth(ctx);
      ctx.drawImage(from, 0, 0, fromSide, fromSide, 0, 0, s, s);
      from = canvas;
      fromSide = s;
    }
    return {img: from, side: fromSide};
  }

  // The white masks, baked once per scene.
  function bakeCrystalMasks() {
    const sharp = spriteCanvas(CRYSTAL_SIDE);
    if (sharp.ctx) drawCrystal(sharp.ctx, CRYSTAL_SIDE);
    const soft = spriteCanvas(CRYSTAL_SIDE);
    const x = soft.ctx;
    if (x) {
      const mid = CRYSTAL_SIDE / 2, discR = CRYSTAL_SIDE * 0.3;
      if (canFilter(x)) {
        x.filter = `blur(${CRYSTAL_SOFT_BLUR}px)`;
        x.drawImage(sharp.canvas, 0, 0);
        x.filter = "none";
        // A faint disc under the blur, so the defocused flake reads as a soft round blob, the way a
        // defocused highlight does, rather than a smudged star.
        x.globalAlpha = 0.35;
        x.beginPath();
        x.arc(mid, mid, discR, 0, TAU);
        x.fillStyle = "#fff";
        x.filter = `blur(${CRYSTAL_SOFT_BLUR * 2}px)`;
        x.fill();
        x.filter = "none";
        x.globalAlpha = 1;
      } else {
        const small = resampleBlur(sharp.canvas, CRYSTAL_SIDE);
        smooth(x);
        if (small.img) x.drawImage(small.img, 0, 0, small.side, small.side, 0, 0, CRYSTAL_SIDE, CRYSTAL_SIDE);
        const {R, stops} = blurredStops([{at: 0, c: WHITE, a: 0.35}, {at: 1, c: WHITE, a: 0.35}], discR, CRYSTAL_SOFT_BLUR * 2);
        const g = x.createRadialGradient(mid, mid, 0, mid, mid, R);
        for (const s of stops) g.addColorStop(s.at, rgba(s.c, s.a));
        x.fillStyle = g;
        x.fillRect(0, 0, CRYSTAL_SIDE, CRYSTAL_SIDE);
      }
    }
    return {sharp: sharp.canvas, soft: soft.canvas};
  }

  // Both masks tinted with one swatch: two fills, no blur.
  function tintCrystal(masks, color, light) {
    const c = snowTint(color, light);
    const tint = mask => {
      const {canvas, ctx} = spriteCanvas(CRYSTAL_SIDE);
      if (!ctx) return mask;
      ctx.drawImage(mask, 0, 0);
      ctx.globalCompositeOperation = "source-in";
      ctx.fillStyle = `rgb(${c.r},${c.g},${c.b})`;
      ctx.fillRect(0, 0, CRYSTAL_SIDE, CRYSTAL_SIDE);
      return canvas;
    };
    return {sharp: tint(masks.sharp), soft: tint(masks.soft)};
  }

  // Half of the crystal sprite's drawn side for a flake of radius r (any unit).
  const crystalHalf = r => r / (1 - 2 * CRYSTAL_PAD);

  // ---- the renderer's tunables (wintermuteEngine.ts) -------------------------------------------
  const RES_SCALE = 0.5, MAX_DPR = 2, FPS = 30;
  const LAYER_BLUR_CSS = [1, 2.5, 6];  // depth of field per layer, far to near
  const REBAKE_TOLERANCE = 0.05;
  const CROSSFADE_MS = 1500;  // the haze's recolour; flakes recolour by dips and turnover
  const HAZE_H = 0.35, HAZE_ALPHA = 0.07;
  const MIN_ALPHA = 0.01;
  const GEN_PACE_S = 4;   // a new generation at most this often (see the header)
  const GUST_PACE_S = 7;  // Sparks' burst pace: a first visit's wall bursts never keep it gusting

  // ---- the scene, on backgrounds.js runCanvas --------------------------------------------------
  let latest = null;  // the newest scene, for pop() (a by-hand check: a crystal comes every 60-300 s)

  function scene({accent: initialAccent, reducedMotion = false, rng = Math.random} = {}) {
    let accent = initialAccent;
    let art = false, drawnLive = false, warmed = false, strength = 1, elapsed = 0;
    const field = new SnowField(rng);
    const fallback = () => accentPalette(accent).colors;
    const haze = new PaletteCrossfade(fallback(), CROSSFADE_MS);
    const genPace = new Pace(GEN_PACE_S), gustPace = new Pace(GUST_PACE_S);
    let waiting = null;  // the newest palette held back by genPace
    const colorsByGen = new Map(), sheets = new Map(), crystals = new Map();
    let masks = null;
    let bakedFor = 0, bakedScale = 0, bakedLight = null, paneH = 0, scale = 1, light = false;
    let still = null, stillAspect = 0;
    let bakes = 0, maskBakes = 0;

    function bake(gen) {
      const colors = colorsByGen.get(gen);
      if (!colors || paneH <= 0) return;
      sheets.set(gen, bakeFlakeSheet(colors, LAYER_RADIUS.map(r => r * paneH * scale),
                                     LAYER_BLUR_CSS.map(b => b * scale), light));
      bakes++;
    }
    function bakeAll() {
      bakedFor = paneH * scale;
      bakedScale = scale;
      bakedLight = light;
      crystals.clear();  // re-tinted on next use; the masks stay
      for (const gen of colorsByGen.keys()) bake(gen);
    }
    function prune() {
      const oldest = field.oldestGenerationInUse();
      for (const gen of [...colorsByGen.keys()]) {
        if (gen < oldest) {
          colorsByGen.delete(gen);
          sheets.delete(gen);
          crystals.delete(gen);
        }
      }
    }
    // A palette into the field. mode: "land" (every flake now), "dip" (kamp's running rule) or
    // "all" (every flake dips to it).
    function apply(colors, mode) {
      const gen = field.setPalette(mode !== "land", mode === "all");
      colorsByGen.set(gen, colors);
      prune();
      bake(gen);
      haze.set(colors, mode !== "land");
      waiting = null;
    }
    apply(fallback(), "land");

    // The new colours come in on the gust, from upwind, when genPace's window allows; otherwise
    // they follow within GEN_PACE_S. A gust never adds a generation past the pace.
    function gust() {
      if (waiting && genPace.request(elapsed)) apply(waiting, "dip");
      field.requestGust();
    }

    function tick(dt) {
      field.tick(dt);  // clamps dt itself
      haze.tick(clampDt(dt, DT_MAX) * 1000);
      if (genPace.due(elapsed) && waiting) apply(waiting, "dip");
      if (gustPace.due(elapsed)) gust();
      prune();  // dips move flakes off old generations
    }

    function crystalFor(gen) {
      const cached = crystals.get(gen);
      if (cached) return cached;
      const colors = colorsByGen.get(gen) || colorsByGen.get(field.generation);
      if (!colors || !colors.length) return null;
      if (!masks) {
        masks = bakeCrystalMasks();
        maskBakes++;
      }
      const pair = tintCrystal(masks, colors[0], light);
      crystals.set(gen, pair);
      return pair;
    }

    function drawSprite(ctx, sheet, slot, layer, px, py, alpha) {
      const k = alpha * strength;
      if (k < MIN_ALPHA) return;
      const sprite = sheet.sprites[slot % sheet.sprites.length]?.[layer];
      if (!sprite) return;
      const half = sheet.half[layer] / scale;
      ctx.globalAlpha = Math.min(1, k);
      ctx.drawImage(sprite, px - half, py - half, half * 2, half * 2);
    }

    // The haze from the top, in the palette's first colour (deeper on a light page).
    function drawHaze(ctx, w, h) {
      const raw = haze.current()[0];
      if (!raw || strength <= 0) return;
      const c = light ? snowTint(raw, true) : raw;
      const g = ctx.createLinearGradient(0, 0, 0, h * HAZE_H);
      g.addColorStop(0, rgba(c, HAZE_ALPHA * strength));
      g.addColorStop(1, rgba(c, 0));
      ctx.globalAlpha = 1;
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h * HAZE_H);
    }

    // Soft at full strength underneath, sharp over it at the focus amount: the total never dips the
    // way an m / 1-m crossfade does.
    function drawClose(ctx, i, h) {
      const crystal = crystalFor(field.gen[i]);
      if (!crystal) return;
      const alpha = field.alpha(i) * strength;
      if (alpha < MIN_ALPHA) return;
      const half = crystalHalf(field.closeRadius(i) * h), focus = field.focus(i);
      ctx.save();
      ctx.translate(field.x[i] * h, field.y[i] * h);
      ctx.rotate(field.angle(i));
      ctx.globalAlpha = Math.min(1, alpha);
      ctx.drawImage(crystal.soft, -half, -half, half * 2, half * 2);
      if (focus > 0) {
        ctx.globalAlpha = Math.min(1, alpha * focus);
        ctx.drawImage(crystal.sharp, -half, -half, half * 2, half * 2);
      }
      ctx.restore();
    }

    const s = {
      field,
      get bakes() { return bakes; },
      get maskBakes() { return maskBakes; },
      get sheets() { return sheets; },
      get crystals() { return crystals; },
      get waiting() { return waiting; },
      pop() { field.forceClose(); },
      onStart() {
        field.resume();
        gustPace.pending = false;  // a gust is "this just happened": it never fires late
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
        ctx.globalCompositeOperation = "source-over";
        drawHaze(ctx, w, h);
        if (frame.atRest) {
          if (!still || stillAspect !== w / h) {
            still = stillFrame(w / h);
            stillAspect = w / h;
          }
          const sheet = sheets.get(field.generation);
          if (!sheet) return;
          for (let layer = 0; layer < LAYERS; layer++) {
            for (const p of still) if (p.layer === layer) drawSprite(ctx, sheet, p.slot, layer, p.x * h, p.y * h, p.alpha);
          }
          return;
        }
        if (!warmed && !reducedMotion) {
          warmed = true;
          field.prewarm();
        }
        elapsed = frame.elapsed;
        if (!frame.still) {
          drawnLive = true;
          tick(frame.dt);
        }
        // Far to near, so nearer flakes pass in front.
        for (let layer = 0; layer < LAYERS; layer++) {
          for (let i = 0; i < POOL_SIZE; i++) {
            if (field.kind[i] !== KIND_FLAKE || field.layer[i] !== layer) continue;
            const sheet = sheets.get(field.gen[i]) || sheets.get(field.generation);
            if (sheet) drawSprite(ctx, sheet, field.slot[i], layer, field.x[i] * h, field.y[i] * h, field.alpha(i));
          }
        }
        const c = field.closeIndex;
        if (c >= 0 && field.kind[c] === KIND_CLOSE) drawClose(ctx, c, h);
      },
      // A palette from the covers. The first lands on every flake if no live frame has drawn yet,
      // else dips the whole field in one wave; it never gusts, and starts both windows. Later ones:
      // stopped, they land; running, they reach the field at most once per GEN_PACE_S and gust at
      // most once per GUST_PACE_S.
      setPalette(colors, running) {
        if (!art || !running) {
          const first = !art;
          art = true;
          apply(colors, running && drawnLive ? "all" : "land");
          if (first) {
            genPace.request(elapsed);
            gustPace.request(elapsed);
          }
          return;
        }
        waiting = colors;
        if (genPace.request(elapsed)) apply(colors, "dip");
        if (drawnLive && gustPace.request(elapsed)) gust();
      },
      // The page's accent changed (a theme): it's the palette until the covers' arrives. A new --bg
      // reaches draw as frame.light, which re-bakes and re-tints on a scheme flip.
      setColors({accent: nextAccent}) {
        if (!nextAccent || nextAccent === accent) return;
        accent = nextAccent;
        if (!art) apply(fallback(), "land");
      },
      setStrength(v) { strength = v; },
      dispose() {
        sheets.clear();
        crystals.clear();
        colorsByGen.clear();
        masks = null;
        waiting = null;
        if (latest === s) latest = null;
      },
    };
    latest = s;
    return s;
  }

  const SPEC = {fps: FPS, resScale: RES_SCALE, maxDpr: MAX_DPR, scene};
  // Run Wintermute on canvas: backgrounds.js's engine contract (runCanvas).
  const mount = (canvas, opts = {}) => runCanvas(canvas, opts, SPEC);
  // The close crystal now, on the newest Wintermute: aotyWintermute.pop() in the console.
  const pop = () => { if (latest) latest.pop(); };

  const api = {KIND_DEAD, KIND_FLAKE, KIND_CLOSE, POOL_SIZE, RESERVED_SLOTS, LAYER_FAR, LAYER_MID, LAYER_NEAR, LAYERS,
               LAYER_RADIUS, NEAR_MAX, MAX_GENERATIONS, MIN_TARGET, CLOSE_GAP_FLOOR_S, CLOSE_GAP_MAX_S, SnowField,
               stillFrame, seededRng, snowTint, WHITE_MIX, BLACK_MIX, bakeFlakeSheet, bakeCrystalMasks, tintCrystal,
               crystalHalf, CRYSTAL_SIDE, RESAMPLE_SIDES, GEN_PACE_S, GUST_PACE_S, SPEC, mount, pop};
  root.aotyWintermute = api;
  shared.register("wintermute", api);  // loaded on demand: the page's load("wintermute") waits for this
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

// The default link preview image (AOTY-90): web/src/og-default.png, 1200x630.
//
//   node tools/make_og_default.mjs        # after `npm ci --prefix lambdas/card`
//
// Shown by the shell's generic tags (the intro, and bots kamp-site's list misses) and by a chart's
// og.html when there's no drawn card and no https #1 cover (lambdas/chart/og.py). Manual only, never
// in CI: @napi-rs/canvas's output varies by version and platform, so the PNG is committed and this
// is re-run only when the image is meant to change. Then update lambdas/common/config.py OG_DEFAULT
// (the content hash in its name; a test fails until it matches) and publish.
//
// The Brand Guardian's layout (2026-11-30): a text column on the left, a record bleeding off the
// right. kamp's mark and "a kamp toy" sit where the share card has them, the size of a maker's mark,
// so kamp stays an endorsement. The big record is in the poster's colours only (no kamp rim or
// label), so it never reads as an enlarged kamp mark. No URL, no Last.fm marks, no "AOTY", no
// "Wrapped", no third name.

import {writeFileSync} from "node:fs";
import {createRequire} from "node:module";
import {fileURLToPath} from "node:url";

const require = createRequire(import.meta.url);
const REPO = fileURLToPath(new URL("..", import.meta.url));
const canvas = require(`${REPO}lambdas/card/node_modules/@napi-rs/canvas`);
const sc = require(`${REPO}web/src/sharecard.js`);
const cd = require(`${REPO}web/src/carddraw.js`);

const FONTS = [
  ["BricolageGrotesque-800.ttf", "Bricolage Grotesque"],
  ["Inter-500.ttf", "Inter"], ["Inter-600.ttf", "Inter"],
  ["DMSans-500.ttf", "DM Sans"],
];
for (const [file, family] of FONTS) canvas.GlobalFonts.registerFromPath(`${REPO}lambdas/card/fonts/${file}`, family);

const W = 1200, H = 630, YEAR = 2026;
const C = {bg: "#0d0c12", ink: "#f4f1ea", muted: "#9c97a8", coral: "#ff6b4a", gold: "#ffc24b", kamp: "#7c86e1",
           disc: "#16141b", groove: "#24212b"};
const COL_X = 80, COL_W = 620;
const REC = {x: 1010, y: 315, r: 260, label: 100};

const cv = canvas.createCanvas(W, H);
const ctx = cv.getContext("2d");

// Background, and a soft coral glow behind the record.
ctx.fillStyle = C.bg;
ctx.fillRect(0, 0, W, H);
const glow = ctx.createRadialGradient(REC.x, REC.y, 0, REC.x, REC.y, 420);
glow.addColorStop(0, "rgba(255, 107, 74, 0.14)");
glow.addColorStop(1, "rgba(255, 107, 74, 0)");
ctx.fillStyle = glow;
ctx.fillRect(0, 0, W, H);

// The record: disc, grooves, a coral-to-gold label with the year, the spindle.
function circle(r, fill, stroke, lineWidth) {
  ctx.beginPath();
  ctx.arc(REC.x, REC.y, r, 0, 2 * Math.PI);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lineWidth; ctx.stroke(); }
}
circle(REC.r, C.disc);
for (let r = 112; r <= 248; r += 14) circle(r, null, C.groove, 2);
const label = ctx.createLinearGradient(REC.x - REC.label, REC.y - REC.label, REC.x + REC.label, REC.y + REC.label);
label.addColorStop(0, C.coral);
label.addColorStop(1, C.gold);
circle(REC.label, label);
ctx.font = "800 52px 'Bricolage Grotesque'";
ctx.fillStyle = C.bg;
ctx.textAlign = "center";
ctx.textBaseline = "middle";
ctx.fillText(String(YEAR), REC.x, REC.y - 40);  // clear of the spindle
circle(6, C.bg);

// The endorsement: kamp's mark at 40 px and "a kamp toy", as on the share card.
cd.drawOp(ctx, {op: "mark", x: COL_X, y: 56, size: 40, circles: sc.MARK});
ctx.textAlign = "left";
ctx.textBaseline = "middle";
ctx.font = "500 28px 'DM Sans'";
ctx.fillStyle = C.kamp;
ctx.fillText("a kamp toy", COL_X + 40 + 14, 56 + 20);

ctx.textBaseline = "alphabetic";
// The eyebrow.
ctx.font = "600 30px Inter";
ctx.fillStyle = C.muted;
ctx.fillText(`albums of the year ${YEAR}`, COL_X, 205);

// The headline: 80 px unless its widest line won't fit the column.
// The year is in the eyebrow above, so the headline needn't repeat it (AOTY-113).
const LINES = ["your year", "in records"];
let size = 80;
ctx.font = `800 ${size}px 'Bricolage Grotesque'`;
if (Math.max(...LINES.map(l => ctx.measureText(l).width)) > COL_W - 20) size = 72;
ctx.font = `800 ${size}px 'Bricolage Grotesque'`;
ctx.fillStyle = C.ink;
ctx.fillText(LINES[0], COL_X, 300);
const w2 = ctx.measureText(LINES[1]).width;
const year = ctx.createLinearGradient(COL_X, 0, COL_X + w2, 0);
year.addColorStop(0, C.coral);
year.addColorStop(1, C.gold);
ctx.fillStyle = year;
ctx.fillText(LINES[1], COL_X, 385);

// The sub, wrapped to the column.
ctx.font = "500 30px Inter";
ctx.fillStyle = C.muted;
// Broken by hand where the sentence breathes (user, AOTY-113), not wrapped. Each line must fit the
// column: never let one run under the record.
const sub = ["the albums you adored this year", "in a chart that updates every time you visit."];
for (const line of sub) {
  const w = ctx.measureText(line).width;
  if (w > COL_W) throw new Error(`"${line}" is ${Math.ceil(w)} px, wider than the ${COL_W} px column`);
}
sub.forEach((line, i) => ctx.fillText(line, COL_X, 455 + i * 42));

const out = `${REPO}web/src/og-default.png`;
writeFileSync(out, cv.toBuffer("image/png"));
console.log(`wrote ${out}`);

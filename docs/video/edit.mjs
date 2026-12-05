// Edits the recording: a title card per scene, a caption over its action, dead time cut, all joined.
// Reads out/raw.mp4 + out/timeline.json (from record.mjs); writes quire-tour.mp4 and ../img/tour-poster.png.
// Usage: node edit.mjs   (FFMPEG=/path/to/ffmpeg, CRF=28 to trade size for quality)
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync, rmSync, statSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const OUT = process.env.OUT ?? join(here, "out");
const FFMPEG = process.env.FFMPEG ?? "ffmpeg";
const CRF = process.env.CRF ?? "26";
const W = 1440, H = 900, FPS = 30, CARD = 1.8;
const RAW = join(OUT, "raw.mp4");
const TMP = join(OUT, "parts");
const fonts = join(here, "..", "..", "web", "node_modules");
const timeline = JSON.parse(readFileSync(join(OUT, "timeline.json"), "utf8")).filter((s) => !s.skip);

rmSync(TMP, { recursive: true, force: true });
mkdirSync(TMP, { recursive: true });
const ff = (...args) => execFileSync(FFMPEG, ["-hide_banner", "-loglevel", "error", "-y", ...args], { stdio: "inherit" });

// ---- pictures: cards, captions, poster -------------------------------------------------------------
const font = (pkg, file) => pathToFileURL(join(fonts, pkg, "files", file)).href;
const css = `
@font-face { font-family: Serif; src: url(${font("@fontsource/instrument-serif", "instrument-serif-latin-400-normal.woff2")}); }
@font-face { font-family: SerifI; src: url(${font("@fontsource/instrument-serif", "instrument-serif-latin-400-italic.woff2")}); }
@font-face { font-family: Inter; src: url(${font("@fontsource-variable/inter", "inter-latin-wght-normal.woff2")}); font-weight: 100 900; }
@font-face { font-family: Mono; src: url(${font("@fontsource-variable/jetbrains-mono", "jetbrains-mono-latin-wght-normal.woff2")}); font-weight: 100 900; }
:root { --bg: #f7f4ee; --ink: #1d1b18; --muted: #6f685d; --rule: #e4ded3; --accent: #c4552b; }
* { margin: 0; box-sizing: border-box; }
html, body { width: ${W}px; height: ${H}px; }
body { font-family: Inter; color: var(--ink); }
.card { position: relative; width: 100%; height: 100%; background: var(--bg); padding: 0 140px; display: flex; flex-direction: column; justify-content: center; }
.card::before { content: ""; position: absolute; inset: 36px; border: 1px solid var(--rule); border-radius: 18px; }
.mark { position: absolute; left: 76px; top: 64px; font: 40px SerifI; }
.count { position: absolute; right: 80px; top: 76px; font: 500 18px Mono; color: var(--muted); letter-spacing: .04em; }
.num { font: 600 22px Mono; color: var(--accent); letter-spacing: .08em; margin-bottom: 18px; }
h1 { font: 132px/1 Serif; letter-spacing: -.01em; }
p { margin-top: 30px; font-size: 32px; line-height: 1.4; color: var(--muted); max-width: 1050px; }
.bar { position: absolute; left: 76px; right: 76px; bottom: 70px; height: 4px; background: var(--rule); border-radius: 2px; }
.bar i { position: absolute; left: 0; top: 0; bottom: 0; background: var(--accent); border-radius: 2px; }
code { font: 500 28px Mono; background: #ece6db; padding: 4px 12px; border-radius: 8px; color: var(--ink); }
.pill { position: absolute; left: 22px; bottom: 22px; display: flex; align-items: center; gap: 12px; padding: 12px 22px 12px 16px;
  background: rgba(29, 27, 24, .9); color: #fff; border-radius: 999px; font: 600 21px Inter; box-shadow: 0 6px 24px rgba(0,0,0,.18); }
.pill b { font: 600 15px Mono; color: #f0a37f; background: rgba(255,255,255,.1); padding: 3px 9px; border-radius: 999px; }
`;
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: W, height: H } });
async function picture(body, path, transparent = false) {
  // From a file, so the page may load the fonts and the frame from file:// URLs.
  const html = join(TMP, "picture.html");
  writeFileSync(html, `<!doctype html><meta charset="utf-8"><style>${css}</style>${body}`);
  await page.goto(pathToFileURL(html).href);
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path, omitBackground: transparent });
}
const total = timeline.length;
const pad = (i) => String(i + 1).padStart(2, "0");
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
for (const [i, scene] of timeline.entries()) {
  await picture(
    `<div class="card"><div class="mark">Quire</div><div class="count">${pad(i)} / ${total}</div>
     <div class="num">${pad(i)}</div><h1>${esc(scene.title)}</h1><p>${esc(scene.line)}</p>
     <div class="bar"><i style="width:${((i + 1) / total) * 100}%"></i></div></div>`,
    join(TMP, `card-${i}.png`),
  );
  await picture(`<div class="pill"><b>${pad(i)}</b>${esc(scene.title)}</div>`, join(TMP, `pill-${i}.png`), true);
}
await picture(
  `<div class="card"><div class="mark" style="opacity:0">Quire</div>
   <h1 style="font:190px/1 SerifI">Quire</h1>
   <p style="font-size:40px;color:var(--ink)">A notebook where Claude is a cell.</p>
   <p>A tour of every feature, in ${total} short scenes.</p></div>`,
  join(TMP, "intro.png"),
);
await picture(
  `<div class="card"><div class="mark">Quire</div><h1 style="font-size:110px">Try it</h1>
   <p><code>pip install quireai</code> &nbsp;then&nbsp; <code>quire .</code></p>
   <p>Jupyter-compatible, local, and Claude runs through your own <code>claude</code> login.</p>
   <p style="font:500 24px Mono;margin-top:44px">github.com/jwuthri-cloud/QuireAi</p></div>`,
  join(TMP, "outro.png"),
);

// ---- video parts ------------------------------------------------------------------------------------
const enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", String(FPS)];
function still(png, seconds, out) {
  const fade = `fade=t=in:st=0:d=0.3:color=0xf7f4ee,fade=t=out:st=${seconds - 0.3}:d=0.3:color=0xf7f4ee`;
  ff("-loop", "1", "-t", String(seconds), "-i", png, "-vf", `scale=${W}:${H},${fade}`, ...enc, out);
}
// The scene's time minus its cuts, as [from, to] pieces.
function pieces(scene) {
  const out = [];
  let from = scene.start;
  for (const [a, b] of scene.cuts) {
    if (b === null) continue;
    if (a > from) out.push([from, a]);
    from = Math.max(from, b);
  }
  if (scene.end > from) out.push([from, scene.end]);
  return out.filter(([a, b]) => b - a > 0.05);
}
const parts = [];
still(join(TMP, "intro.png"), 3, join(TMP, "intro.mp4"));
parts.push(join(TMP, "intro.mp4"));
for (const [i, scene] of timeline.entries()) {
  still(join(TMP, `card-${i}.png`), CARD, join(TMP, `card-${i}.mp4`));
  const list = pieces(scene);
  // One input per piece: -ss before -i seeks instead of decoding the recording from its start.
  const inputs = list.flatMap(([a, b]) => ["-ss", a.toFixed(3), "-t", (b - a).toFixed(3), "-i", RAW]);
  const trims = list.map((_, k) => `[${k}:v]setpts=PTS-STARTPTS,fps=${FPS}[p${k}]`);
  const joined = list.map((_, k) => `[p${k}]`).join("") + `concat=n=${list.length}:v=1:a=0[v]`;
  const pill = `[${list.length}:v]format=rgba,fade=t=in:st=0.2:d=0.4:alpha=1[c]`;
  const graph = [...trims, joined, pill, `[v][c]overlay=0:0:shortest=1,fade=t=in:st=0:d=0.25:color=0xf7f4ee[o]`].join(";");
  ff(...inputs, "-loop", "1", "-i", join(TMP, `pill-${i}.png`), "-filter_complex", graph, "-map", "[o]", ...enc, join(TMP, `scene-${i}.mp4`));
  parts.push(join(TMP, `card-${i}.mp4`), join(TMP, `scene-${i}.mp4`));
  scene.length = list.reduce((sum, [a, b]) => sum + b - a, 0);
}
still(join(TMP, "outro.png"), 4, join(TMP, "outro.mp4"));
parts.push(join(TMP, "outro.mp4"));

writeFileSync(join(TMP, "list.txt"), parts.map((p) => `file '${p}'`).join("\n"));
const mp4 = join(here, "quire-tour.mp4");
ff("-f", "concat", "-safe", "0", "-i", join(TMP, "list.txt"), "-c:v", "libx264", "-preset", "slow", "-crf", CRF, "-tune", "stillimage",
  "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", mp4);

// The scene list with timestamps, for the README and the report.
let t = 3;
const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const chapters = timeline.map((scene, i) => {
  const line = `${mmss(t)}  ${pad(i)} ${scene.title}`;
  t += CARD + scene.length;
  return line;
});
chapters.push(`${mmss(t)}  Try it`);
writeFileSync(join(OUT, "chapters.txt"), chapters.join("\n") + "\n");
console.log(chapters.join("\n"));
console.log(`${mp4}: ${(statSync(mp4).size / 1e6).toFixed(1)} MB, ${mmss(t + 4)}`);

// ---- poster: a frame of the tour under the title ------------------------------------------------------
const frameAt = Number(process.env.POSTER_AT ?? 0) || (timeline.find((s) => s.poster)?.poster ?? timeline[0].end - 0.5);
const frame = join(TMP, "frame.png");
ff("-ss", String(frameAt), "-i", RAW, "-frames:v", "1", frame);
await picture(
  `<div style="position:relative;width:100%;height:100%;background:var(--bg);overflow:hidden">
     <img src="${pathToFileURL(frame).href}" style="position:absolute;left:740px;top:120px;width:1040px;border-radius:16px;
       border:1px solid var(--rule);box-shadow:0 30px 80px rgba(60,40,20,.18),0 4px 14px rgba(60,40,20,.08)">
     <div style="position:absolute;left:96px;top:0;bottom:0;width:560px;display:flex;flex-direction:column;justify-content:center">
       <div style="font:600 20px Mono;color:var(--accent);letter-spacing:.1em">A TOUR IN ${total} SCENES</div>
       <h1 style="font:104px/1 SerifI;margin-top:18px;white-space:nowrap">Quire <span style="font-family:Serif;color:var(--accent)">—</span> tour</h1>
       <p style="font-size:32px;color:var(--ink);margin-top:30px">A notebook where Claude is a cell.</p>
       <p style="font-size:26px;margin-top:12px">Every feature in ${mmss(t + 4)}.</p>
       <div style="margin-top:44px;display:flex;align-items:center;gap:18px;font:600 24px Inter">
         <span style="width:78px;height:78px;border-radius:50%;background:var(--accent);display:grid;place-items:center;box-shadow:0 10px 30px rgba(196,85,43,.35)">
           <svg width="30" height="30" viewBox="0 0 24 24"><path d="M7 4v16l13-8z" fill="#fff"/></svg></span>
         Watch the tour</div>
     </div></div>`,
  join(TMP, "poster-full.png"),
);
await browser.close();
const poster = join(here, "..", "img", "tour-poster.png");
ff("-i", join(TMP, "poster-full.png"), "-vf", "scale=1280:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=192[p];[b][p]paletteuse=dither=sierra2_4a", poster);
console.log(`${poster}: ${Math.round(statSync(poster).size / 1024)} KB`);

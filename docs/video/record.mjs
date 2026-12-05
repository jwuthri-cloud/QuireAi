// Records the Quire tour: drives the app with Playwright, captures the page with Chromium's screencast,
// and writes out/raw.mp4 plus out/timeline.json (each scene's start and end, and the dead time to cut).
// edit.mjs turns them into quire-tour.mp4.
// Usage: DEMO=<demo folder> node record.mjs "<login link printed by quire>"   (SCENES=files,cells: only some)
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync, rmSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const OUT = process.env.OUT ?? join(here, "out");
const FFMPEG = process.env.FFMPEG ?? "ffmpeg";
const link = process.argv[2];
if (!link) throw new Error('usage: node record.mjs "<login link>"');
const only = process.env.SCENES?.split(",");
const FRAMES = join(OUT, "frames");

rmSync(FRAMES, { recursive: true, force: true });
mkdirSync(FRAMES, { recursive: true });
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: "light", acceptDownloads: true });
await ctx.addInitScript(cursorScript);
const page = await ctx.newPage();
const t0 = Date.now();
const now = () => (Date.now() - t0) / 1000;

// Playwright's own recordVideo encodes far slower than real time at this size; the screencast sends a JPEG
// each time the page changes, with its time, and ffmpeg makes the video from them at the end.
const frames = [];
const cdp = await ctx.newCDPSession(page);
cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
  const file = join(FRAMES, `${String(frames.length).padStart(6, "0")}.jpg`);
  writeFileSync(file, Buffer.from(data, "base64"));
  frames.push({ file, t: metadata.timestamp * 1000 - t0 });
  cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
});
await cdp.send("Page.startScreencast", { format: "jpeg", quality: 92, maxWidth: 1440, maxHeight: 900 });

// ---- helpers ---------------------------------------------------------------------------------------
const pause = (ms) => page.waitForTimeout(ms);
let mouse = { x: 720, y: 450 };
async function moveTo(x, y, steps = 22) {
  await page.mouse.move(x, y, { steps });
  mouse = { x, y };
}
async function moveOver(target) {
  const loc = typeof target === "string" ? page.locator(target).first() : target;
  await loc.scrollIntoViewIfNeeded();
  const box = await loc.boundingBox();
  if (!box) throw new Error(`no box for ${target}`);
  await moveTo(box.x + box.width / 2, box.y + box.height / 2);
  return loc;
}
async function click(target, wait = 500) {
  log("click", String(target));
  await moveOver(target);
  await pause(150);
  await page.mouse.down();
  await page.mouse.up();
  await pause(wait);
}
const role = (r, name, exact = false) => page.getByRole(r, { name, exact }).first();
const button = (name, exact) => role("button", name, exact);
async function type(text, delay = 45) {
  log("type", text);
  await page.keyboard.type(text, { delay });
}
// Code lines are typed one by one; a new line goes in as text so an open completion list can't take it.
async function typeCode(lines) {
  for (const [i, line] of lines.entries()) {
    if (i > 0) await page.keyboard.insertText("\n");
    await type(line, 35);
  }
  await pause(300);
}
const log = (...a) => process.env.VERBOSE && console.log(`  ${now().toFixed(1)}s`, ...a);
// Closing a tab keeps its kernel; fewer pages on the page keep Chromium quick.
async function closeTab(name) {
  await page.getByRole("button", { name: `Close ${name}` }).click().catch(() => {});
  await pause(300);
}
const key = (k) => (log("key", k), page.keyboard.press(k));
const cells = () => page.locator("[data-cell]:visible");
async function scrollMain(dy, steps = 12) {
  await moveTo(640, 500, 8);
  for (let i = 0; i < steps; i++) {
    await page.mouse.wheel(0, dy / steps);
    await pause(40);
  }
}
// Waits for every Claude turn to finish; Allow answers the permission cards that come up meanwhile.
async function waitForClaude({ allow = true, timeout = 1_200_000 } = {}) {
  const end = Date.now() + timeout;
  await pause(1500);
  while (Date.now() < end) {
    const card = page.getByRole("group", { name: "Claude asks for your permission" });
    if (allow && (await card.count()) > 0) return "permission";
    // While a turn runs, the panel's Send button is a Stop button.
    if ((await page.getByRole("button", { name: "Stop Claude" }).count()) === 0) return "done";
    await pause(500);
  }
  throw new Error("Claude took too long");
}

const timeline = [];
let current = null;
function cutFrom() {
  current.cuts.push([now(), null]);
}
function cutTo() {
  current.cuts.at(-1)[1] = now();
}
// A wait that the edit cuts out, keeping `keep` seconds of it so the viewer sees that work happens.
async function trimmed(fn, keep = 1.2) {
  await pause(keep * 1000);
  cutFrom();
  const result = await fn();
  cutTo();
  return result;
}

// ---- scenes -----------------------------------------------------------------------------------------
// Each scene: id, the title card's title and line, and the action.
const scenes = [
  {
    id: "files",
    title: "Files and tabs",
    line: "Browse the folder. Each notebook opens in a tab with its own kernel.",
    async run() {
      await click(button("03-markdown.ipynb"), 1500);
      await click(button("menu.txt"), 1300);
      await click(role("tab", "tour.ipynb"), 1000);
      await closeTab("menu.txt");
      await closeTab("03-markdown.ipynb");
    },
  },
  {
    id: "cells",
    title: "Cells and keys",
    line: "Jupyter's keys: Shift+Enter runs, b adds, m makes text. Each run shows how long it took and when.",
    async run() {
      await click(cells().nth(1), 300);
      await key("Escape");
      await pause(400);
      await key("Shift+Enter");
      await trimmed(() => cells().nth(1).locator("table").waitFor({ timeout: 60_000 }), 0.8);
      await pause(1500);
      await key("Shift+Enter"); // the last cell: Shift+Enter adds a new one below
      await pause(1800);
      await key("Escape");
      await key("Enter");
      await pause(300);
      await typeCode(['sales["revenue"] = sales["qty"] * sales["price"]', 'sales.groupby("item")["revenue"].sum().round(2)']);
      await key("Shift+Enter");
      await pause(900);
      await moveOver(cells().nth(3).locator(".run-info")); // how long the run took, and when
      await pause(1800);
      await key("Escape");
      await pause(400);
      await key("m");
      await pause(500);
      await key("Enter");
      await pause(400);
      await type("## Ask Claude about it");
      await key("Meta+Enter");
      await pause(300);
      await key("Escape");
      await pause(1000);
    },
  },
  {
    id: "claude-cell",
    title: "Claude in a cell",
    line: "Press c, ask, Shift+Enter. Claude reads cells, outputs and live variables, then acts.",
    async run() {
      await click(button("Auto", true), 600);
      await key("c");
      await pause(900);
      await type("Plot daily revenue per item from ");
      await type("$", 120);
      await pause(1300); // the list of variables
      await type("sales as a line chart, one line per item");
      await pause(700);
      await key("Meta+Enter");
      await pause(300);
      await key("Escape");
      await trimmed(() => waitForClaude({ allow: false }), 2.5);
      await pause(1500);
      const plot = cells().filter({ has: page.locator("img") }).last();
      await plot.locator("img").first().evaluate((el) => el.scrollIntoView({ behavior: "smooth", block: "center" }));
      await pause(1500);
      current.poster = now(); // the chart Claude made: edit.mjs puts this frame under the poster's title
      await pause(1000);
      await click(button("Keep all"), 1200);
      await button("Show the context sent to Claude").evaluate((el) => el.scrollIntoView({ behavior: "smooth", block: "center" }));
      await pause(900);
      await click(button("Show the context sent to Claude"), 2800);
    },
  },
  {
    id: "modes",
    title: "Permission modes",
    line: "Read, Ask or Auto. In Ask, Claude proposes: you allow runs, keep or undo each edit.",
    async run() {
      await click(button("Ask", true), 700);
      await key("Meta+k");
      await pause(400);
      await type("Below ");
      await type("@", 120);
      await pause(1300); // the list of cells
      await type("4 add a cell with each item's share of revenue, in percent");
      await pause(600);
      await key("Enter");
      let state = await trimmed(() => waitForClaude(), 2);
      while (state === "permission") {
        const card = page.getByRole("group", { name: "Claude asks for your permission" }).first();
        await moveOver(card);
        await pause(1800);
        await click(card.getByRole("button", { name: "Allow" }), 600);
        state = await trimmed(() => waitForClaude(), 1.5);
      }
      const keep = page.getByRole("button", { name: /^Keep( all)?$/ });
      if ((await keep.count()) > 0) {
        await moveOver(keep.first());
        await pause(1500);
        await click(keep.first(), 1500);
      }
    },
  },
  {
    id: "attach",
    title: "Attachments and the panel",
    line: "Ask in the side panel (⌘K) and attach images or text files.",
    async run() {
      const chooser = page.waitForEvent("filechooser");
      await click(button("Attach images or text files"), 200);
      await (await chooser).setFiles(join(DEMO(), "menu.txt"));
      await pause(1000);
      await click(page.getByRole("textbox").and(page.locator(".composer *")).first(), 200).catch(() => key("Meta+k"));
      await type("Which items on this menu never show up in $sales? One line.");
      await pause(500);
      await key("Enter");
      await trimmed(() => waitForClaude({ allow: false }), 2);
      await pause(3000);
    },
  },
  {
    id: "chats",
    title: "Chats and the system prompt",
    line: "Many chats per notebook. Read or change the instructions Claude works under.",
    async run() {
      await click(page.locator(".chat-menu button, button[title^='Chats about this notebook']").first(), 1800);
      await click(page.getByText("System prompt", { exact: false }).first(), 2500);
      await scrollMain(0, 1);
      await key("Escape");
      await pause(600);
    },
  },
  {
    id: "arms",
    title: "Arms",
    line: "“Try 2 approaches…”: each arm is its own Claude with its own cells. Keep the best one.",
    async run() {
      await click(button("06-arms.ipynb"), 1200);
      const block = page.locator(".arms, [aria-label^='Arms:']").first();
      await block.scrollIntoViewIfNeeded();
      await pause(1500);
      const tabs = page.getByRole("tablist", { name: "Arms" }).getByRole("tab");
      await click(tabs.nth(1), 2200);
      await click(tabs.nth(0), 1500);
      await moveOver(button("Keep this arm"));
      await pause(1500);
      await closeTab("06-arms.ipynb");
    },
  },
  {
    id: "outputs",
    title: "Outputs",
    line: "Tables, plots, HTML, LaTeX and interactive Plotly, as in Jupyter.",
    async run() {
      await click(button("02-outputs.ipynb"), 1000);
      for (let i = 0; i < 6; i++) {
        await scrollMain(600, 16);
        await pause(900);
      }
      await closeTab("02-outputs.ipynb");
    },
  },
  {
    id: "rich",
    title: "Rich output",
    line: "Results, print, logging and tracebacks drawn by rich, in the theme's colours.",
    async run() {
      await click(button("09-rich-output.ipynb"), 1000);
      for (let i = 0; i < 4; i++) {
        await scrollMain(550, 16);
        await pause(900);
      }
      await closeTab("09-rich-output.ipynb");
    },
  },
  {
    id: "widgets",
    title: "Widgets",
    line: "ipywidgets, interact and tqdm progress bars work, live from the kernel.",
    async run() {
      await click(button("04-widgets.ipynb"), 1000);
      const cell = cells().nth(7);
      await cell.scrollIntoViewIfNeeded();
      await click(cell, 200);
      await key("Escape");
      await key("Shift+Enter");
      const slider = cell.locator(".widget-slider, .slider, [role=slider], input[type=range]").first();
      await trimmed(() => slider.waitFor({ timeout: 60_000 }), 0.8);
      await pause(800);
      const box = await (await moveOver(slider)).boundingBox();
      await page.mouse.down();
      await moveTo(box.x + box.width * 0.9, box.y + box.height / 2, 30);
      await page.mouse.up();
      await pause(1800);
      await closeTab("04-widgets.ipynb");
    },
  },
  {
    id: "outline",
    title: "Outline and folding",
    line: "The headings as a tree. Fold a section away; Claude still reads it.",
    async run() {
      await click(button("07-long-notebook.ipynb"), 1000);
      await click(role("tab", "Outline", true), 900);
      await click(page.locator("nav, aside").getByText("2. Explore").first(), 1200);
      await click(page.locator("nav, aside").getByText("3. Plot").first(), 1200);
      await click(page.locator("nav, aside").getByText("1. Make the data").first(), 1000);
      await click(button("Fold section"), 1500);
      await click(button(/Unfold section|Fold section/), 1000);
    },
  },
  {
    id: "find",
    title: "Find and replace",
    line: "⌘F over every cell's source: case, whole word, regex, replace one or all.",
    async run() {
      await key("Meta+f");
      await pause(400);
      await type("STORES", 90);
      await pause(900);
      await key("Enter");
      await pause(900);
      await key("Enter");
      await pause(1200);
      await key("Escape");
      await pause(400);
      await closeTab("07-long-notebook.ipynb");
      await click(role("tab", "Files", true), 400);
    },
  },
  {
    id: "variables",
    title: "Variables",
    line: "The kernel's variables. A DataFrame is a grid: sort, filter, summarise a column.",
    async run() {
      await click(role("tab", "tour.ipynb"), 800);
      await key("Meta+Shift+i");
      await pause(1200);
      await click(page.getByRole("list", { name: "Variables of the kernel" }).getByText("sales", { exact: true }), 1500);
      await click(button("Sort by revenue, ascending"), 900);
      await click(button(/Sorted by revenue, ascending/), 1200);
      await click(button("Summary of item"), 2200);
      await click(button("Close the summary"), 300);
      await click(page.getByLabel("Search all columns"), 200);
      await type("latte", 90);
      await pause(1800);
    },
  },
  {
    id: "debugger",
    title: "Debugger",
    line: "Set a breakpoint, Debug cell, then step: the stack and variables in the drawer.",
    async run() {
      const cell = cells().nth(2);
      await cell.scrollIntoViewIfNeeded();
      await click(cell.getByText("totals = df.groupby").first(), 400); // the editor mounts on the selected cell
      await click(cell.locator(".cm-line").nth(2), 300);
      await key("F9");
      await pause(900);
      await key("Alt+Shift+Enter");
      await pause(3500); // paused on the breakpoint: the stack and the frame's variables
      await key("F10");
      await pause(2500);
      await key("F8");
      await pause(1800);
    },
  },
  {
    id: "terminal",
    title: "Terminal",
    line: "⌘J: your shell, in the notebook's folder, next to the notebook.",
    async run() {
      await key("Escape");
      await key("Meta+j");
      await pause(1200);
      await trimmed(async () => {
        // A plain zsh with a short prompt, not the login shell's own prompt and path.
        await page.keyboard.insertText('exec env -i HOME="$HOME" PATH="$PATH" TERM="$TERM" zsh -f');
        await key("Enter");
        await pause(1200);
        await page.keyboard.insertText("PS1='%1~ %# '; clear");
        await key("Enter");
        await pause(1000);
      }, 0.3);
      await type("git log --oneline", 70);
      await key("Enter");
      await pause(1500);
      await type("ls *.ipynb", 70);
      await key("Enter");
      await pause(2000);
    },
  },
  {
    id: "git",
    title: "Git",
    line: "Changes cell by cell, stage, and an agent writes the commit message.",
    async run() {
      await key("Meta+j");
      await key("Meta+Shift+g");
      await pause(1200);
      await click(page.getByRole("navigation", { name: "Git" }).getByRole("button", { name: "tour.ipynb", exact: true }), 2500);
      await scrollMain(700); // the changes, cell by cell, in a dialog
      await pause(2000);
      await key("Escape");
      await pause(700);
      await click(button("Stage tour.ipynb"), 1000);
      await click(button("Write the commit message"), 300);
      await trimmed(
        () => page.waitForFunction(() => document.querySelector('[aria-label="Commit message"]')?.value?.length > 10, null, { timeout: 1_200_000 }),
        1.5,
      );
      await pause(2500);
      await click(page.getByRole("button", { name: /^Commit( \d+ files?)?$/ }), 2000);
    },
  },
  {
    id: "export",
    title: "Export",
    line: "Save the notebook as a Python script, a standalone HTML file, or PDF.",
    async run() {
      await click(button("Export"), 1500);
      await moveOver(page.getByText("HTML file").first());
      await pause(800);
      const download = page.waitForEvent("download", { timeout: 15_000 }).catch(() => null);
      await click(page.getByText(/Python script/).first(), 1500);
      await download;
    },
  },
  {
    id: "themes",
    title: "Themes",
    line: "Twelve themes, two of Quire's own and ten from code editors.",
    async run() {
      await click(button(/^Theme:/), 700);
      for (const name of ["Dracula", "Nord", "Monokai", "Solarized Light", "Paper"]) {
        if (!(await page.getByRole("menu").isVisible())) await click(button(/^Theme:/), 500);
        await click(page.getByRole("menuitemradio", { name }), 1300);
      }
      await key("Escape");
    },
  },
  {
    id: "layout",
    title: "Layout and the command palette",
    line: "Drag any edge to resize. ⌘⇧P finds every command by name.",
    async run() {
      const edge = page.getByRole("separator", { name: /Claude panel/ }).first();
      const box = await (await moveOver(edge)).boundingBox();
      await page.mouse.down();
      await moveTo(box.x - 160, box.y + box.height / 2, 30);
      await moveTo(box.x + 60, box.y + box.height / 2, 30);
      await page.mouse.up();
      await pause(800);
      await key("Meta+Shift+p");
      await pause(600);
      await type("outline", 90);
      await pause(1300);
      await key("Enter");
      await pause(1500);
    },
  },
];

function DEMO() {
  if (!process.env.DEMO) throw new Error("set DEMO to the demo folder"); return process.env.DEMO;
}

// ---- run --------------------------------------------------------------------------------------------
await page.goto(link.includes("path=") ? link : `${link}&path=tour.ipynb`);
await page.locator("[data-cell]").first().waitFor({ timeout: 60_000 });
await pause(1500);
for (const scene of scenes) {
  if (only && !only.includes(scene.id)) continue;
  current = { id: scene.id, title: scene.title, line: scene.line, start: now(), cuts: [] };
  console.log(`▶ ${scene.id}`);
  try {
    await scene.run();
  } catch (error) {
    console.error(`  ✗ ${scene.id}: ${error.message.split("\n")[0]}`);
    current.error = error.message.split("\n")[0];
    await page.screenshot({ path: join(OUT, `fail-${scene.id}.png`) });
  }
  current.end = now();
  if (process.env.VERBOSE) await page.screenshot({ path: join(OUT, `end-${scene.id}.png`) });
  timeline.push(current);
}
await pause(500);
const end = Date.now() - t0;
await cdp.send("Page.stopScreencast");
await ctx.close();
await browser.close();
// Each frame lasts until the next one; the first is shown from the start.
const list = frames.map((frame, i) => {
  const until = i + 1 < frames.length ? frames[i + 1].t : end;
  const from = i === 0 ? 0 : frame.t;
  return `file '${frame.file}'\nduration ${Math.max(0.001, (until - from) / 1000).toFixed(3)}`;
});
list.push(`file '${frames.at(-1).file}'`);
writeFileSync(join(OUT, "frames.txt"), list.join("\n") + "\n");
// A gap of more than 5 s between frames is Chromium stalled, or a wait: keep 1 s of it.
for (let i = 0; i + 1 < frames.length; i++) {
  const [a, b] = [frames[i].t / 1000 + 1, frames[i + 1].t / 1000 - 0.3];
  if (b - a < 3.7) continue;
  const scene = timeline.find((s) => s.start <= a && a < s.end);
  if (scene && !scene.cuts.some(([x, y]) => x <= a && a <= (y ?? x))) scene.cuts.push([a, Math.min(b, scene.end)]);
}
for (const scene of timeline) scene.cuts.sort((x, y) => x[0] - y[0]);
execFileSync(FFMPEG, ["-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", join(OUT, "frames.txt"),
  "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", join(OUT, "raw.mp4")], { stdio: "inherit" });
writeFileSync(join(OUT, "timeline.json"), JSON.stringify(timeline, null, 2));
console.log(`wrote ${join(OUT, "raw.mp4")} (${frames.length} frames) and timeline.json`);

// A visible cursor (headless Chromium draws none) and a ring on each click.
function cursorScript() {
  addEventListener("DOMContentLoaded", () => {
    const c = document.createElement("div");
    c.style.cssText = "position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;transform:translate(-50px,-50px)";
    c.innerHTML =
      '<svg width="24" height="24" viewBox="0 0 24 24"><path d="M3 2 L3 19 L7.5 15 L10.5 22 L13.5 20.8 L10.6 14 L17 14 Z" fill="#111" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
    addEventListener("mousemove", (e) => (c.style.transform = `translate(${e.clientX - 3}px,${e.clientY - 2}px)`), true);
    addEventListener(
      "mousedown",
      (e) => {
        const r = document.createElement("div");
        r.style.cssText = `position:fixed;left:${e.clientX - 14}px;top:${e.clientY - 14}px;width:28px;height:28px;border-radius:50%;border:2px solid #d9733f;z-index:2147483646;pointer-events:none;transition:transform .45s ease-out,opacity .45s ease-out`;
        document.documentElement.appendChild(r);
        requestAnimationFrame(() => {
          r.style.transform = "scale(1.8)";
          r.style.opacity = "0";
        });
        setTimeout(() => r.remove(), 500);
      },
      true,
    );
  });
}

# The tour video

`quire-tour.mp4` walks through every part of Quire, one short scene per feature. `../img/tour-poster.png`
is its poster. Both are made by the scripts here, so they can be made again after the UI changes.

| File | Does |
|---|---|
| `make-demo.sh` | makes the folder the tour runs in: a copy of `examples/`, plus `tour.ipynb` and `menu.txt`, as its own Git repository (so the Git scene commits there, not here) |
| `record.mjs` | drives Quire in Chromium with Playwright, real Claude turns included, and writes `out/raw.mp4` and `out/timeline.json` |
| `edit.mjs` | adds a title card per scene and a caption over its action, cuts the waits, and writes `quire-tour.mp4` and the poster |

## Record it again

You need Node, `uv`, `ffmpeg`, a built web app (`cd web && npm install && npm run build`), and the
`claude` CLI logged in. Use a port no other Quire uses.

```bash
cd docs/video && npm install && npx playwright install chromium
./make-demo.sh /tmp/quire-demo
(cd ../../server && uv run quire /tmp/quire-demo --port 8822 --no-browser)   # prints the login link
```

In another terminal, with that link:

```bash
cd docs/video
DEMO=/tmp/quire-demo node record.mjs "http://127.0.0.1:8822/api/login?token=..."
node edit.mjs
```

Then stop the server. A recording takes about 10 minutes when the machine is in use (longer when macOS
throttles an unattended background run: frozen stretches are cut automatically); the edit about a minute.
Set `FFMPEG=/path/to/ffmpeg` for either script when `ffmpeg` is not on the `PATH`.

- Start from a fresh demo folder and a freshly started server each time: the scenes expect the notebook as
  `make-demo.sh` leaves it, and a kernel that is not running yet.
- `SCENES=files,cells node record.mjs ...` records only those scenes (to try a change); `VERBOSE=1` logs each
  step and saves a screenshot at the end of each scene in `out/`. A scene that fails leaves `out/fail-<id>.png`
  and the recording goes on.
- `CRF=28 node edit.mjs` makes a smaller file. The poster shows the chart Claude draws in the Claude scene;
  `POSTER_AT=<seconds in raw.mp4>` picks another frame.
- Claude's answers differ from one recording to the next, so check the result before you commit it.
- `out/` and `node_modules/` are not committed.

## Change a scene

Each scene in `record.mjs` has an `id`, the `title` and `line` of its card, and a `run` that drives the
page. The helpers move a visible cursor to what they click (`click`, `moveOver`), type at a human pace
(`type`, `typeCode`), and wrap a wait in `trimmed(...)` so the edit cuts it. Find elements by role and
accessible name, as the app's own tests do. The chapter list with timestamps is printed by `edit.mjs`
and saved as `out/chapters.txt`.

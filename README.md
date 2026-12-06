# Quire

**An AI-native IDE for Jupyter notebooks.** Quire opens plain `.ipynb` files on real Jupyter kernels,
locally. Claude, Codex or opencode read your cells, outputs and live variables, then edit cells and run
code within the permission mode you choose, or try several approaches side by side. Around them is a full
workbench: a step debugger, a variables explorer, Git with diffs, a terminal, rich outputs and widgets,
find and replace, and export.

**Website:** [jwuthri-cloud.github.io/QuireAi](https://jwuthri-cloud.github.io/QuireAi/)

![Claude added a cell that plots growth against light for each species, ran it and explained the result in the side panel](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/hero.png)

[![Watch the tour](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/tour-poster.png)](https://youtu.be/3oCNsXi3OiE)

**▶ [Watch the tour on YouTube](https://youtu.be/3oCNsXi3OiE)** · [download the MP4](https://github.com/jwuthri-cloud/QuireAi/blob/main/docs/video/quire-tour.mp4)

| | |
|---|---|
| **Jupyter-compatible** | Real Jupyter kernels, plain `.ipynb` files. Open any notebook you already have. |
| **Claude in the notebook** | A question for Claude is a cell. The side panel shares the same chats. |
| **You stay in control** | Read, Ask or Auto mode. Every edit Claude makes can be kept or undone. |
| **Inspectable context** | Each answer shows exactly what was sent to Claude, by section, with token counts. |
| **No API key** | Claude runs through your local `claude` CLI and its login. Codex and opencode work the same way. |
| **A full workbench** | Tabs, files, Git with an agent-written commit message, variables grid, debugger, terminal, export. |
| **Local only** | Serves on `127.0.0.1` behind a one-time login link. |

## Contents

- [Install](#install) · [Requirements](#requirements) · [How Claude is reached](#how-claude-is-reached)
  · [The notebook's Python](#the-notebooks-python)
- [Tour](#tour): [files and tabs](#files-and-tabs) · [cells](#cells) · [Claude](#claude-in-a-cell-and-in-the-panel)
  · [modes](#permission-modes) · [mentions](#mentions-and-attachments) · [chats](#chats-and-the-system-prompt)
  · [arms](#arms-several-approaches-side-by-side) · [outputs](#outputs) · [rich output](#rich-output)
  · [widgets](#widgets) · [outline](#outline-and-sections) · [Git](#git) · [find](#find-and-replace)
  · [variables](#variables) · [debugger](#debugger) · [terminal](#terminal) · [export](#export)
  · [palette, themes, layout](#command-palette-themes-and-layout)
- [Keys](#keys) · [Security model](#security-model) · [Limits](#limits) · [Project layout](#project-layout)
  · [Develop](#develop) · [Release to PyPI](#release-to-pypi)

## Install

From PyPI. The package is `quireai`; the command is `quire`.

```bash
uvx --from quireai quire my-notebook.ipynb     # run without installing
```

```bash
pip install quireai && quire .                 # or install it
```

From source:

```bash
git clone https://github.com/jwuthri-cloud/QuireAi.git && cd QuireAi
(cd web && npm install && npm run build)
cd server && uv sync && uv run quire ../examples/01-basics.ipynb
```

Quire prints a login link and opens it in your browser:

```
Quire is serving .../QuireAi/examples

  http://127.0.0.1:8765/api/login?token=...&path=01-basics.ipynb

Ctrl+C stops it.
```

`quire [folder or notebook]` serves that folder (default: the current one) and opens the notebook if you
name one.

| Flag | Default | Meaning |
|---|---|---|
| `--port` | `8765` | port to serve on |
| `--model` | your Claude Code default | Claude model for new chats |
| `--no-browser` | off | print the link, don't open it |
| `--dev` | off | serve the API only, for the Vite dev server |

`quire strip` is a different command: the Git clean filter that removes outputs from notebooks (see
[Git](#git)).

Quire saves by itself a second after each change (`Cmd+S` saves at once). If another program changes the
file on disk, Quire stops saving and asks which version to keep.

**On another machine.** Start Quire there with `--no-browser --port N`, forward the same port, and open
the printed link locally. The port must be the same on both sides.

```bash
ssh -N -L N:127.0.0.1:N host
```

The [example notebooks](https://github.com/jwuthri-cloud/QuireAi/blob/main/examples/README.md) show
every feature below, with their outputs saved. [`course/`](https://github.com/jwuthri-cloud/QuireAi/blob/main/course/README.md)
is a 15-notebook course, from Python basics to language models.

## Requirements

| Tool | Version | Why |
|---|---|---|
| Python | ≥ 3.13 | runs the server and the kernels |
| [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude`) | signed in | runs Claude (`claude`, then `/login`) |
| [uv](https://docs.astral.sh/uv/) | recent | from source only: Python environment and packages |
| Node.js | ≥ 22 | from source only: builds the web app |
| [Codex](https://github.com/openai/codex) / [opencode](https://opencode.ai) | optional | other agents for a chat |

The built-in terminal works on macOS and Linux only.

## How Claude is reached

Quire talks to Claude through the [Claude Agent SDK](https://docs.claude.com/en/docs/claude-code/sdk),
which runs the `claude` CLI on your `PATH` with whatever login it has. Quire has no API key and asks for
none: if `claude` works in a terminal, Quire works. When `claude` runs on an API key instead of a Claude
Code sign-in, the panel shows a `key: …` pill so you know.

- **Model.** `--model` sets the default. The model picker in the panel's message box changes it for the
  chat (your Claude Code default, Fable, Opus, Sonnet or Haiku) and keeps the conversation.
- **Instructions.** Quire gives Claude its own system prompt, which you can read and change in the app
  ([Chats and the system prompt](#chats-and-the-system-prompt)). It does not load `CLAUDE.md` or your
  Claude Code settings.
- **Chats** live in `~/.quire/sessions/`, never in the notebook. The notebook keeps each question and its
  final answer.
- **Tools.** Claude works on the notebook through Quire's tools: `read_cell`, `read_output`,
  `inspect_variable`, `list_variables`, `insert_cell`, `edit_cell`, `move_cell`, `run_cell`,
  `run_scratch` (runs Python on a copy of the kernel's names, with no cell and no new names bound) and
  `start_arms`. Each tool call is listed under the answer.

### Other agents: Codex and opencode

A chat can also run on [Codex](https://github.com/openai/codex) (`codex app-server`) or
[opencode](https://opencode.ai) (`opencode acp`), each through its own CLI and login. Quire looks for the
command on your `PATH`, then in `~/.local/bin`, and never reads or sets a key.

- **Choose the agent** in the picker beside the model picker. An agent that cannot run is marked "not
  available"; its tooltip says why and which command fixes it (`codex login`, `opencode auth login`).
  Choose it again after the fix: Quire checks again.
- **A chat belongs to one agent.** Choosing another agent in a chat with turns opens a new chat. Arms run
  on the agent of the chat that starts them.
- **Same tools, same modes.** The CLIs reach the notebook tools through a small MCP server on
  `127.0.0.1`, with a token per chat. Read, Ask and Auto are enforced on Quire's side in each tool call;
  the CLIs' own tools (shell, file edits) are off for the run, without touching your config files.
- They get Claude's system prompt with one line in front that names them. opencode refuses a system
  prompt that contains `{env:` or `{file:`.

Codex and opencode support is tested against the two CLIs' recorded protocols (codex-cli 0.166,
opencode 1.19), and is less tried than Claude.

## The notebook's Python

Each notebook gets its own Jupyter kernel. Quire picks the Python in this order:

1. the interpreter in the notebook's metadata (`metadata.quire.python`, a path), if any;
2. the nearest `.venv` above the notebook (its folder, then each parent);
3. Quire's own Python, shown as **built-in** next to the kernel's state. It has no project packages.

The kernel's pill in the top bar names the choice (`idle · .venv`), and a click on it starts a stopped
kernel. The chosen Python needs `ipykernel`; if it has none, Quire says so and prints the install command.

To give a folder of notebooks its packages, make a `.venv` there:

```bash
cd my-notebooks
uv venv
uv pip install ipykernel pandas matplotlib
```

Quire picks the Python when it starts a kernel, so after you make a `.venv`, **Shut down the kernel**
(right click on the tab, or the command palette) and run a cell. Packages added later to the same `.venv`
need a kernel restart (`0 0`), or nothing for a package not imported yet.
[`examples/`](https://github.com/jwuthri-cloud/QuireAi/blob/main/examples/README.md) has a
`pyproject.toml` for its notebooks: `cd examples && uv sync`.

## Tour

### Files and tabs

The sidebar shows the **Files** of the served folder, the **Outline** of the open notebook, or **Git**
(`Cmd+Shift+E`, `Cmd+Shift+O`, `Cmd+Shift+G`, or the first three toolbar buttons). The file tree hides
dot-files, tool folders, virtual environments, `node_modules`, `__pycache__` and `site-packages`; it marks
notebooks open in a tab, those with a running kernel (a dot), and files changed since the last commit
(`M`, `A`, `U`…). Its buttons make a new notebook in the selected folder and list the files again.

Each notebook opens in a tab with its own kernel, chats and panel. Other files open in a tab too:

| File | Shown as |
|---|---|
| text (UTF-8, up to 2 MB) | an editor with line numbers; `.py`/`.pyi` highlighted as Python, `.md` as Markdown (not rendered); `Cmd+S` saves |
| image (png, jpg, gif, webp, svg, bmp, ico) | the picture |
| anything else | one line with its size |

A switch keeps the scroll position and the selection, and a cell running in a hidden tab goes on. Open tabs
come back after a reload. Closing a tab (or a middle click) closes the view only; the kernel keeps running.
A right click on a tab has **Close the tab** and **Shut down the kernel**. Closing a file with unsaved
edits asks first, and saving over a file changed on disk asks whether to reload or overwrite.

![Four notebooks in tabs, the files sidebar with a dot for each running kernel, and a dict laid out by rich](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/tabs-rich.png)

### Cells

Code, text (Markdown) and raw cells, as in Jupyter, plus a fourth kind: a question for Claude. The toolbar
runs the cell (and moves on), runs all, interrupts and restarts the kernel, adds, cuts, copies, pastes,
deletes and moves cells, and sets the kind of the selected cell. Between cells, **+ Code**, **+ Text** and
**✦ Ask Claude** insert one.

Each cell's number is in the gutter (`@1`, `@2`, …): it is how you point Claude at a cell. The `⋯` menu of
a cell has run, **Debug cell**, move up/down, change kind, clear outputs, show/hide outputs, delete,
**Pin** (always in Claude's context) and **Hide from Claude** (never sent to Claude).

In a code cell, completions come from the running kernel (attributes of live objects, dict keys, paths,
magics) together with the editor's own. Hovering a name shows its signature and docstring; typing `(` or `,`
in a call shows that call's signature. With ipykernel 7 or later this works while a cell runs. With the
kernel off, only the editor's completion is there: typing never starts a kernel.

### Claude in a cell and in the panel

Press `c` (or **✦ Ask Claude** between cells), type a question, and run it with `Cmd+Enter` (or
`Shift+Enter`, which also moves on). In the panel (`Cmd+K`), `Enter` sends and `Shift+Enter` adds a line.
Panel and cells share one chat: Claude sees both.

Under each question you get:

- **context** — exactly what was sent, by section, with token counts (a full packet is about 6,000 tokens);
- each **tool call** with its result (`insert_cell`, `run_cell` …), and Claude's **Thinking** when it
  thinks;
- the answer, then **Kernel effects** (cells run, names bound or rebound; these cannot be undone) and
  **Edits**;
- **Reply…** for a follow-up. `o` collapses a long one. The pill in the panel header shows how full
  Claude's context window is.

![A question for Claude in a cell: its tool calls, its answer, the kernel effects, and the cell it wrote and ran, waiting to be kept or undone](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/claude-cell.png)

Every cell Claude adds or edits is marked **written by Claude** until you **Keep** or **Undo** it, one by
one or all of a turn's edits at once. Undo puts the cell back as it was; if you changed the cell since,
Quire reports a conflict instead of overwriting your work. What Claude ran in the kernel cannot be undone.

In the `.ipynb` a question is a Markdown cell with the prompt and the answer, so Jupyter and GitHub show
it; the structured copy is in `metadata.quire`.

### Permission modes

| Mode | Claude can |
|---|---|
| **Read** | read cells, outputs and variables. No edits, no runs. |
| **Ask** | propose edits you keep or undo; asks before it runs code |
| **Auto** | edit and run without asking; every edit can still be undone |

The mode is in the panel's message box; `Shift+Tab` there switches it, and the command palette sets it
directly. In Ask mode a run waits for you with the code it will run: **Allow** or **Deny**, with an
optional note that goes to Claude when you deny.

![Ask mode: Claude proposed cell 12 and waits for Allow or Deny before running it](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/permission.png)

### Mentions and attachments

| Mention | Sends |
|---|---|
| `@3` | cell 3, with its outputs |
| `@above` | every cell above the question (in the panel: every cell); each cut to 500 tokens, its outputs to 250 |
| `$name` | the kernel variable `name` |

Typing `@` or `$` offers the cells and variables. Cells and variables you name are sent in full, cut to
the context budget; Claude reads more with its tools when it needs to.

A panel message can carry images (PNG, JPEG, GIF, WebP) and text files: paperclip, paste or drop. At most
5 files, 5 MB each, 10 MB in all; a text file over 20,000 tokens keeps its head and tail. Quire does not
keep the files.

### Chats and the system prompt

A notebook can have many chats. The panel header names the open one; its menu reopens earlier ones with
their timeline and Claude's memory. **New chat** in that menu, or `/clear`, starts a new one.

**System prompt** in the chat menu (also in the command palette, and linked from each answer's context
box) shows the instructions Claude works under and lets you change them. Your text is kept in
`~/.quire/system_prompt.md` and counts for every notebook on the computer; saving the built-in text again
removes the file. After a change each chat goes on in a fresh Claude session from its next question:
Claude gets the whole notebook again, but not the earlier talk.

### Arms: several approaches side by side

Ask for it in a cell or in the panel: "try 3 approaches to flag the outliers: z-score, IQR, MAD", or just
"try 3 approaches" and Claude picks them. You get one block with a tab per arm. Each arm is a separate
agent with its own cells and its own copy of the kernel's variables, so arms don't overwrite each other,
and your notebook does not change until you keep one.

![A block of three arms, z-score, IQR and MAD: the MAD arm's brief, its tool calls, its verdict and its cell](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/arms.png)

- **A tab** shows the arm's state, its brief, what it did, its verdict, and its cells with outputs. You
  can edit and run a cell in a tab: it runs with that arm's variables.
- **Keep this arm** turns its cells into normal cells and applies its variables to yours (no re-run). The
  other arms go. **Discard all** removes the block; **Stop** halts one arm.
- In **Ask** mode you approve the block once. In **Read** mode Claude cannot start arms (a manual
  block still works).
- 2 to 4 arms per block, one block working at a time. `@3` counts a block as one cell. A cell in a tab
  shows `#4`: the place it gets when its arm is kept.
- Arms work under Quire's own instructions for arms; your system prompt is for the chat.

**Arms without an agent.** Click the Split button in the toolbar, or choose **New arms block** in a
cell's `⋯` menu or in the command palette. A block of two empty arms appears below the selected cell.
Double-click the block's name or an arm's name to rename it, and use **+ Arm** to add up to 4 arms. Each
arm runs with its own copy of the kernel's variables, and **Keep this arm** and **Discard all** work as
above. A manual block has no brief or verdict, and it works in every mode, Read included.

What an arm shares with your notebook, because it is the same kernel:

| Not shared (until you keep the arm) | Shared |
|---|---|
| names it binds, rebinds or deletes | objects changed in place (`df["x"] = ...`): Quire warns on the tab when one of your variables changed shape |
| its cells | module state (`random.seed`, `plt.rcParams`, the working folder), files, GPU memory |
| | names that start with `_`, and IPython's `In`, `Out`, `_` |

The agents think at the same time, but one kernel runs one cell at a time: the cells of all arms take turns
with each other and with yours. After a kernel restart an arm keeps its cells and verdict, not its
variables. In the `.ipynb` a block is ordinary cells (a summary, then each arm's cells) marked in
`metadata.quire`, so any notebook program opens it.

### Outputs

- **Text** with ANSI colours, stdout and stderr, tracebacks in colour.
- **Tables** (pandas DataFrames), **images** (PNG, JPEG, SVG), **LaTeX** and **Markdown**.
- **matplotlib** and **seaborn** plots, as PNG.
- **HTML.** Plain HTML is drawn in the page, cleaned. HTML with scripts or its own style sheet runs in a
  sandboxed frame.
- **Plotly** figures (`fig.show()`, or a figure as a cell's last value) are interactive.
- **Mermaid.** A ```` ```mermaid ```` block in a text cell or an answer becomes a diagram, with a
  **Source** button. Text cells also render maths (`$...$`, `$$...$$`), GitHub tables and task lists.

![An interactive Plotly scatter of temperature and rain by city](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/outputs.png)

To hide a cell's outputs, click in the margin on their left or press `o`. One line stays that says how many
are hidden and whether one is an error. They are hidden on the page only: they stay in the file, and Claude
still reads them. Claude looks at PNG and JPEG outputs as pictures; an SVG-only image it reads as text.

### Rich output

The kernel draws four things with [rich](https://github.com/Textualize/rich): a cell's result, `print`,
`logging`, and tracebacks. A list, dict or dataclass is laid out to the width of the page; log lines get
their level and time; a traceback is a box with the code around each frame. The colours are the 16 standard
ANSI colours, so the theme draws them and a saved notebook reads the same in any Jupyter front end. Claude
reads the text without the colour codes.

- `print` keeps its text exactly. A `print` to a file, or of text with control characters (a `\r`
  progress line, colour codes), is Python's own `print`, as is `print` in imported modules.
- `logging.basicConfig()` with no handler, stream, file or format gets rich's handler; a call that sets its
  own format is left alone.
- Quire uses the notebook environment's `rich`, or lends its own copy (and nothing else). Hover the kernel's
  pill to see which.
- To turn it off for a notebook, set `"rich_output": false` in its `quire` metadata.

### Widgets

[ipywidgets](https://ipywidgets.readthedocs.io/) controls (sliders, text boxes, check boxes, buttons,
boxes), `interact`, the Output widget and `tqdm.notebook` progress bars work. Two browser tabs on one
notebook show the same state. Widgets live in the kernel: after a restart, or in a notebook read from disk,
a widget shows one line until you run its cell again.

Widgets made with [anywidget](https://anywidget.dev) (`anywidget.AnyWidget`, Plotly's `FigureWidget`) work
too: their code comes from the kernel and runs in a sandboxed frame that follows the theme. Other widget
libraries show one line naming what is missing. Quire never loads widget code from the web.

![interact with a slider and a dropdown, and a tqdm progress bar](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/widgets.png)

### Outline and sections

`Cmd+Shift+O`, or the second toolbar button, shows the outline: the `#`, `##` and `###` headings of the text
cells as a tree. A click goes to the cell.

A text cell that starts with a heading has a chevron that folds its section: every cell up to the next
heading of the same or a higher level (`←` / `→` in command mode). Folded cells are only off the page:
Claude still reads them and **Run all** still runs them. The fold is saved in `metadata.quire.folded`;
Jupyter ignores it.

### Git

`Cmd+Shift+G`, the **Git** tab of the sidebar, or the branch button of the toolbar shows the repository
that holds the open file. The served folder can lie inside a repository or hold several.

- **Changes** lists the files the next commit leaves out, **Staged** the ones it takes. `+` stages, `−`
  unstages; the buttons beside the titles do every file. A file edited after staging is in both lists.
- **A click on a changed file** shows what changed since the last commit. A notebook is compared cell by
  cell, including text you typed but did not save, and a changed cell can **Restore from HEAD**. Other files
  get a line diff. **Changes** in the toolbar does the same for the open notebook.
- **Commit** (`Cmd+Enter` in the message) runs the repository's hooks, as `git commit` does. The name and
  email the commit is signed as are shown under the message. When a hook or git refuses, its words are
  shown and the message stays.
- **✦ beside Commit** has an agent write the message from what is staged: Claude if connected, else Codex,
  else opencode. The agent gets the staged changes as text (a notebook as its cells' source, no outputs) and
  the last commit subjects for style, and no tools. Its answer lands in the message box for you to edit;
  nothing is committed.
- **Keep outputs out of Git** (the box button in the files header) sets up `quire strip` as the clean
  filter, so commits of notebooks hold the cells and no outputs.

![The Git tab: a staged notebook and the commit message an agent wrote from the staged changes](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/git.png)

![The changes in a notebook since the last commit: one text cell changed, one code cell added](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/git-diff.png)

Quire has no pull, push, branch switch or merge: use the terminal (`Cmd+J`).

### Find and replace

`Cmd+F`, `f` in command mode, or **Find** in the toolbar opens the find bar over the cells' sources: match
case, whole word, regular expression. `Enter` / `Shift+Enter` go to the next and previous match; the second
row replaces one match or all.

### Variables

`Cmd+Shift+I`, or **Variables** in the toolbar, lists the kernel's variables in the drawer under the
notebook. The list updates after each run. Click one to see it:

- **A pandas or polars DataFrame** (or a pandas Series) is a grid, 50 rows a page, with dtypes and index.
  - **Sort**: click a header (ascending, descending, then the frame's own order).
  - **Filter**: add conditions on columns; all must hold. Text: contains, equals, starts with. Numbers and
    dates: =, ≠, <, ≤, >, ≥, between. Any column: is missing, is not missing. The search box finds text in
    any column. The grid says "N of M rows".
  - **Summary**: the chart button of a header shows dtype, missing and distinct counts, quartiles, mean and
    a histogram (or the most frequent values for text), over the filtered rows.
  - **Copy as code**: the pandas (`pd`) or polars (`pl`) expression of the filter and order, to paste in a
    cell. **Full size** opens the view over the notebook; `Esc` brings it back.
- The kernel does the work on your frame, never copies or changes it, and sends one page. A request stops
  after 8 seconds and says what took too long. Filters, sorts and summaries cover the first 500 columns. A
  polars LazyFrame shows its schema only.
- **An array or tensor** shows shape, dtype, statistics and a corner of its values; **a dict, list, set or
  tuple** its items; anything else a short description, drawn with rich in the theme's colours.

![The variables drawer: a DataFrame sorted by growth, filtered to light_hours ≥ 10, with the summary of the growth column](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/variables.png)

### Debugger

Click beside a line of a code cell to set a breakpoint (or `F9` on the cursor's line), then **Debug cell**
(`⌥⇧↵`, the cell's `⋯` menu, or the command palette). The cell runs in turn with other runs and pauses at
the first breakpoint it reaches; with no breakpoint, on its first line.

- The paused line is marked in its cell, also inside a function an earlier cell defined. A stop in your own
  `.py` module names the file and line.
- The **Debugger** tab of the drawer shows the call stack, the chosen frame's variables as a tree, and a box
  that evaluates an expression in that frame. Continue `F8`, step over `F10`, step in `F11`, step out
  `⇧F11`; stop `⇧F8` ends the session and interrupts the run.
- Only your code stops: libraries, IPython, ipykernel and Quire's helper are stepped over.
- Breakpoints live in the page, per cell, and follow their lines as you edit; they are not saved.
- While paused, queued runs wait, Claude's included; the Variables tab and Claude's variable reads still
  answer. The kernel pill says **paused**.
- It needs ipykernel with debugpy (ipykernel brings it). Cells of arms cannot be debugged.

![Paused at a breakpoint in a loop: the call stack, the frame's locals, and an expression evaluated in the frame](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/debugger.png)

### Terminal

`Cmd+J`, or **Terminal** in the toolbar, opens your login shell in the notebook's folder, on the machine
that runs Quire, in the drawer. Each notebook has one; it keeps running when you hide it, reload the page or
lose the connection, and shows its recent output when you come back. **End shell** ends it; so does stopping
Quire. Only you reach it, behind the same login as the notebook: Claude has no access to it. macOS and Linux
only.

### Export

The **Export** menu in the toolbar (also in the command palette) saves the open notebook, unsaved edits and
hidden cells included, as:

- **Python script (`.py`)** in [Jupytext](https://jupytext.readthedocs.io)'s percent format: `# %%`
  starts a code cell, text cells are comments, questions to Claude and arms become Markdown cells, magics
  are commented out. No outputs.
- **HTML file** with every output, that opens from disk with no network: plotly.js and mermaid are embedded
  only when needed. Scripted outputs stay in sandboxed frames.
- **PDF**: that HTML file, printed by the browser in a new tab.

### Command palette, themes and layout

`Cmd+Shift+P` (or **Commands** in the toolbar) opens the command palette: every command with its key, to
search by name. Some commands have no key: restart and run all, clear all outputs, start or shut down the
kernel, stop Claude, set the permission mode, show the debugger, move a cell.

![The command palette filtered to themes](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/palette.png)

**Themes.** The palette button in the top bar, or "Theme: …" in the command palette. Two are Quire's own
(Paper, light, and Ink, dark; until you choose, Quire follows the system's light or dark setting); the others follow editor themes: Monokai and Mariana (Sublime
Text), Dark+ and Light+ (VS Code), One Dark, Dracula, Nord, Solarized Dark, Solarized Light and GitHub
Light. Each colours code as its editor does. The choice is kept in the browser.

**Layout.** Drag the edge of the sidebar, the Claude panel or the drawer to resize it; the arrow keys work
on the edge too, and a double click resets it. The button at the right of the top bar shows or hides the
panel. Sizes are kept in the browser.

## Keys

| Key | Action |
|---|---|
| `Shift+Enter` / `Cmd+Enter` | run cell and go to the next / run cell |
| `Enter` / `Esc` | edit mode / command mode |
| `j` / `k` (or `↓` / `↑`) | select the next / previous cell |
| `a` / `b` | insert cell above / below |
| `x` / `v` | cut cell / paste below (`Cmd+X`, `Cmd+C`, `Cmd+V` work too) |
| `d d` / `z` | delete cell / put it back |
| `y` / `m` / `r` | change the cell to code / text / raw |
| `i i` / `0 0` | interrupt / restart the kernel |
| `c` | ask Claude here (new question cell) |
| `o` | collapse or expand a question for Claude, or a code cell's outputs |
| `←` / `→` | fold / unfold the section under the selected heading |
| `Cmd+S` | save |
| `Cmd+Shift+E` / `Cmd+Shift+O` / `Cmd+Shift+G` | files / outline / Git |
| `Cmd+K` | ask in the panel |
| `Cmd+J` / `Cmd+Shift+I` | show or hide the terminal / the variables |
| `Cmd+F` / `f` | find and replace in the cells |
| `F9` / `⌥⇧↵` | set or clear a breakpoint / debug the cell |
| `F8` / `F10` / `F11` / `⇧F11` / `⇧F8` | continue / step over / step in / step out / stop |
| `Cmd+Shift+P` | all commands |
| `Shift+Tab` (in the panel) | switch permission mode |
| `Enter` / `Shift+Enter` (in the panel) | send / new line |
| `Shift+Tab` (in a code cell) | the kernel's docs for the name at the cursor (after spaces only: dedent) |
| `Ctrl+Space` (in a code cell) | completions from the kernel and the editor |
| `Tab` (in a code cell) | right after code: completions, and with the list open, the chosen one. Elsewhere: indent |

On Linux, `Ctrl` takes the place of `Cmd`.

## Security model

Quire runs code on your computer and lets an agent run code there: use it only on notebooks and folders you
are willing to execute. Within that, it keeps a page or a notebook from doing more than it should.

- **Local only.** The server listens on `127.0.0.1`. Each start makes a new random launch token; the printed
  link trades it for a session cookie (named after the port). Every request needs that cookie, a `Host`
  header naming this server (against DNS rebinding) and, when the browser sends one, an `Origin` of this app.
- **A notebook from disk is untrusted.** Outputs that carry scripts (HTML with `<script>`, Plotly, Mermaid)
  run in frames with `sandbox="allow-scripts"` and no same-origin access: they cannot read the page or its
  cookie, or call Quire's API. Other HTML, and widgets' HTML, is cleaned with DOMPurify; Markdown is drawn
  without its raw HTML. ipywidgets code comes from Quire's own bundle, never a URL; an anywidget's code
  comes from the kernel and runs sandboxed, and its messages are read as untrusted.
- **Paths stay in the served folder.** Every path from the page is checked: no absolute path, no `..`, no
  symbolic link that leaves the folder.
- **Files are shown, never run.** A text file is shown as text. An image is served with
  `Content-Security-Policy: sandbox` and `nosniff`, so an SVG opened at its address cannot run a script in
  Quire's origin. Quire saves a text file only over an existing one, never a notebook.
- **Git runs nothing while you look.** Listing changes and reading commits run git with hooks, filter
  programs, the file-system monitor and every transport turned off, so someone else's repository cannot make
  it run a program. Only your clicks run your git: staging runs the clean filters (Git LFS, `quire strip`),
  a commit runs the hooks. The ✦ button sends the staged changes to the connected agent, which has no tools
  there; files outside the served folder, large files and binary files are named but not sent.
- **Agents work within their mode.** Read mode only reads; Ask mode asks before it runs code; every edit can
  be undone. Cells hidden from Claude are left out of its context and its tools refuse to read them. No
  agent can reach the terminal. Codex and opencode reach the tools through an MCP server on `127.0.0.1` that
  takes only the chat's own token and refuses requests from a web page.

## Limits

- One user, on one computer (or one machine through an SSH tunnel). No collaboration between people; two
  tabs on one notebook stay in step.
- Python kernels only.
- Each turn starts with a context packet of about 6,000 tokens: long cells, outputs and variables are cut to
  fit. Claude reads more with its tools when it needs to.
- The terminal works on macOS and Linux only.
- Widgets: `@jupyter-widgets/base`, `@jupyter-widgets/controls`, the Output widget and anywidget (code up to
  20 MB; tested against its front-end contract, not yet with many real widgets).
- Codex and opencode are less tried than Claude.
- Lock files are not in the repository: installs resolve fresh, with a 7-day release cooldown.

## Project layout

```
server/       Python: Starlette + jupyter_client + claude-agent-sdk
  src/quire/
    cli.py      the `quire` command (and `quire strip`)
    app.py      the Starlette app and its routes; auth.py: launch token and cookie
    hub.py      notebooks, kernels and agents of one server
    agent/      conversations (chat, arms), tools, prompts, attachments; backends/ for Claude,
                Codex and opencode, and the MCP server for the CLIs
    context/    context packet: cells, variables, token budget
    doc/        notebook model, .ipynb I/O, checkpoints, arms blocks, `quire strip`
    kernel/     kernel lifecycle, execution, variables and table views, widgets, rich output
    git.py, git_api.py, git_diff.py   the Git tab
    debugging.py  the debugger;  terminal.py  the shell
    files.py, file_api.py   the files sidebar, file tabs and path checks
    static/     the built web app (from web/)
web/          React + TypeScript + Vite, CodeMirror 6, plain CSS tokens (export runs here, in the page)
examples/     example notebooks, one per feature, and their environment
course/       a 15-notebook course, from Python basics to language models
docs/         screenshots and the tour video for this page
spikes/       de-risking scripts (Agent SDK, kernel protocol)
```

## Develop

```bash
# server
cd server && uv sync && uv run pytest          # add `-m live` for one real turn through `claude`
ruff check server                              # from the repo root

# web
cd web && npm install && npm test && npm run typecheck

# hot reload: API on :8765, Vite on :5173
cd server && uv run quire ../examples --dev
cd web && npm run dev
```

- `uv` resolves packages with a 7-day release cooldown (`exclude-newer` in `pyproject.toml`).
- Lock files (`uv.lock`, `package-lock.json`) are gitignored on purpose: they name the package index of the
  machine that made them.
- A [gitleaks](https://github.com/gitleaks/gitleaks) pre-commit hook is configured: `pre-commit install`.

### Release to PyPI

1. Bump `version` in `server/pyproject.toml` and commit.
2. Publish a GitHub release (tag `vX.Y.Z`). The
   [publish workflow](https://github.com/jwuthri-cloud/QuireAi/blob/main/.github/workflows/publish.yml)
   builds the web app into the package (`server/src/quire/static/`), builds the sdist and wheel, and uploads
   them with PyPI trusted publishing (no token).

To build locally: `(cd web && npm run build) && (cd server && uv build)`; the files land in `server/dist/`.

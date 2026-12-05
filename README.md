# Quire

**A notebook where Claude is a cell.** Quire is a local, single-user, Jupyter-compatible notebook with
Claude built in: ask Claude in a cell or in the side panel, and it reads your cells, outputs and live
kernel variables, then answers, edits or runs code with your permission.

![A Quire notebook: Claude plotted the data in a cell it added and ran, then explained the plot under a question](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/analysis.png)

- **Jupyter-compatible.** Real Jupyter kernels, plain `.ipynb` files. Open any notebook you already have.
- **Claude in the notebook.** Questions for Claude are cells; the side panel shares the same chats.
- **Inspectable context.** Claude sees the notebook through an explicit context packet (cells, outputs,
  variables) that you can open and read.
- **No API key.** Claude runs through your local `claude` CLI and its login. Codex and opencode work the
  same way, through their own CLIs.
- **Several notebooks in one window.** A files sidebar and a tab per notebook, each with its own kernel.
- **Local only.** Serves on `127.0.0.1` behind a one-time login link.

The [example notebooks](https://github.com/jwuthri-cloud/QuireAi/blob/main/examples/README.md) show every feature below, with their outputs saved.

## Contents

- [Requirements](#requirements) · [Quick start](#quick-start) · [How Claude is reached](#how-claude-is-reached)
  · [The notebook's Python](#the-notebooks-python)
- [Tour](#tour): files and tabs, cells, Claude in a cell and in the panel, modes, mentions, chats, other
  agents, arms, outputs, rich output, widgets, outline, Git, find, variables, terminal, debugger, export, themes,
  layout
- [Keys](#keys) · [Security model](#security-model) · [Limits](#limits) · [Project layout](#project-layout)
  · [Develop](#develop)

## Requirements

| Tool | Version | Why |
|---|---|---|
| Python | ≥ 3.13 | runs the server and kernels |
| [uv](https://docs.astral.sh/uv/) | recent | from source only: Python env + deps |
| Node.js | ≥ 22 | from source only: builds the web app |
| [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude`) | signed in | runs Claude (`claude`, then `/login`, or workload identity federation) |

## Quick start

From PyPI (the package is `quireai`, the command is `quire`):

```bash
uvx --from quireai quire my-notebook.ipynb     # run without installing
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

`quire [folder or notebook]` serves that folder (default: the current one), and opens the notebook if you
name one. The files sidebar on the left browses the folder and makes new notebooks. Options:

| Flag | Default | Meaning |
|---|---|---|
| `--port` | `8765` | port to serve on |
| `--model` | your Claude Code default | Claude model to use for new chats |
| `--no-browser` | off | print the link, don't open it |
| `--dev` | off | serve the API only, for the Vite dev server |

Quire saves the notebook by itself a second after each change (`Cmd+S` saves at once). If another program
changes the file on disk, Quire pauses saving and asks which version to keep.

### On another machine

Start Quire there with `--no-browser --port N`, forward the same port, and open the printed link locally.
The port must be the same on both sides.

```bash
ssh -N -L N:127.0.0.1:N host
```

## How Claude is reached

Quire talks to Claude through the [Claude Agent SDK](https://docs.claude.com/en/docs/claude-code/sdk), which
runs the `claude` CLI found on your `PATH`. It uses whatever login `claude` uses on that machine: Quire has
no API key and asks for none. If `claude` works in a terminal, Quire works.

- **Model.** `--model` sets the default; the model picker in the panel's message box changes it for the
  chat (your Claude Code default, Fable, Opus, Sonnet or Haiku). Changing the model keeps the conversation.
- **Instructions.** Quire gives Claude its own system prompt, which you can read and change in the app
  ([System prompt](#system-prompt)). It does not load `CLAUDE.md` or your Claude Code settings.
- **Chats** live in `~/.quire/sessions/`, never in the notebook. The notebook keeps only each question
  and its final answer.

### Other agents: Codex and opencode

A chat can also run on [Codex](https://github.com/openai/codex) (`codex app-server`) or
[opencode](https://opencode.ai) (`opencode acp`), each through its own CLI and its own login. Quire looks
for the command on your `PATH`, then in `~/.local/bin`, and never reads or sets a key.

- **Choose the agent** in the picker beside the model picker in the panel's message box. An agent that
  cannot run here is marked "not available"; its tooltip says why and which command fixes it (for
  example `codex login`, or `opencode auth login`). Choose it again after you fix it: Quire checks once
  more. The model picker lists the models the chat's agent offers.
- **A chat belongs to one agent.** Choosing another agent in a chat that has turns opens a new chat. Arms
  run on the agent of the chat that starts them.
- **The same tools and modes.** These CLIs reach the notebook tools over a small MCP server on
  `127.0.0.1`, with a token for each chat. Read, Ask and Auto are enforced on Quire's side, in each tool
  call; the CLIs' own tools (shell, file edits) are turned off for the run, without touching your config
  files.
- They get the same system prompt as Claude, with one line in front that names them.

Codex and opencode support is new: it is tested against the two CLIs' recorded protocols (codex-cli
0.166, opencode 1.19), not yet in daily use.

## The notebook's Python

Each notebook gets its own Jupyter kernel. Quire picks the Python for it in this order:

1. the interpreter named in the notebook's metadata (`metadata.quire.python`, a path), if any;
2. the nearest `.venv` above the notebook (the notebook's folder, then each parent folder);
3. Quire's own Python, shown as **built-in** next to the kernel's state. It has no project packages.

The chosen Python needs `ipykernel`. If it has none, Quire says so and prints the command that installs it.

To give a folder of notebooks its packages, make a `.venv` there, for example with uv:

```bash
cd my-notebooks
uv venv
uv pip install ipykernel pandas matplotlib
```

Then restart Quire: it picks the Python when it first starts a notebook's kernel, and a kernel restart
keeps it. Packages you add later to the same `.venv` only need a kernel restart (`0 0`), or none at all
for a package that was not imported yet. [`examples/`](https://github.com/jwuthri-cloud/QuireAi/blob/main/examples/README.md) has a `pyproject.toml` for its
notebooks.

## Tour

### Files and tabs

The sidebar on the left shows the **Files** of the served folder, or the **Outline** of the open notebook.
`Cmd+Shift+E`, or the folder button of the toolbar, shows the files. The tree lists every file (not hidden
files, tool folders or virtual environments), marks the notebooks open in a tab and those with a running
kernel, and makes a new notebook in the selected folder.

Each notebook opens in a tab in the top bar, with its own kernel, chats and panel. Other files open in a
tab too: a text file (UTF-8, up to 2 MB) in an editor with line numbers, which `Cmd+S` saves; an image as a
picture; any other file as one line with its size. Text is shown as text only: Markdown is not rendered.
If the file changed on disk since Quire read it, saving asks whether to reload it or overwrite it.
Closing a tab with unsaved edits asks first. A switch keeps the
scroll position and the selection, and a cell running in a hidden tab goes on. The open tabs come back
after a reload. Closing a tab (or a middle click) closes the view only: the kernel keeps running. A right
click on a tab has **Shut down the kernel**.

![Notebooks open in tabs, the files sidebar with a dot for each running kernel, and log lines drawn by rich](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/tabs-rich.png)

### Cells

Code, text (Markdown) and raw cells, as in Jupyter, plus a fourth kind: a question for Claude. The
toolbar above the notebook runs cells, runs all, stops and restarts the kernel, adds, cuts, copies, pastes
and moves cells, and sets the kind of the selected cell. Each cell's number is in the gutter (`@1`, `@2`,
...): it is how you point Claude at a cell. The `⋯` menu of a cell also has **Pin** (always in Claude's
context) and **Hide from Claude** (never sent to Claude).

### Claude in a cell and in the panel

Press `c` (or "Ask Claude" between cells), type a question, `Shift+Enter`. Claude answers under it, and
in Ask or Auto mode it can add, edit and run cells. Each answer shows what Claude did (each tool call),
a **context** box with exactly what was sent (by section, with token counts), and **Reply…** for a
follow-up. `o` collapses a long one.

![Claude fixed cell @7 and ran it, added cell @8: its answer lists each tool call and what the run changed in the kernel](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/claude-edit.png)

Every cell that Claude adds or edits is marked until you **Keep** or **Undo** it, one by one or all the
turn's edits at once. Undo puts back the cell as it was; if you changed the cell since, Quire reports a
conflict instead of overwriting your work. What Claude ran in the kernel cannot be undone.

`Cmd+K` puts the cursor in the side panel. Panel and cells share the same chat: Claude sees both.

In the `.ipynb` a question is a Markdown cell with the prompt and the answer, so Jupyter and GitHub show
it; the structured copy is in `metadata.quire`.

### Permission modes

| Mode | Claude can |
|---|---|
| **Read** | only read |
| **Ask** | propose edits you keep or undo; asks before running code |
| **Auto** | edit and run without asking |

The mode is in the panel's message box; `Shift+Tab` there switches it.

### Mentions

- `@3` — cell 3. `@above` — every cell above the asking one (in the panel: every cell).
- `$name` — a kernel variable.

Typing `@` or `$` offers the cells and variables. Referenced cells and variables are sent in full, cut
to the context budget.

![A question that names the variable $orders, and one that names cell @7](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/claude-cell.png)

### Attachments

Images (PNG, JPEG, GIF, WebP) and text files can go with a panel message: paperclip, paste, or drop.
At most 5 files, 5 MB each, 10 MB total; long text files are cut. Quire does not keep the files.

### Chats

A notebook can have many chats. The panel header names the open one; its menu reopens earlier ones with
their timeline and Claude's memory. "New chat" in that menu, or `/clear`, starts a new chat.

### System prompt

**System prompt** in the chat menu (also in the command palette, and linked from each turn's context box)
shows the instructions Claude works under, and lets you change them. Your text is kept in
`~/.quire/system_prompt.md` and counts for every notebook on the computer; saving the built-in text again
removes the file. Claude Code keeps the prompt a session started with, so after a change each chat goes on
in a fresh Claude session from its next question: Claude gets the whole notebook again, but not the
earlier talk.

### Arms: try several approaches side by side

Ask for it in a cell or in the panel: "try 3 approaches to flag the outliers: z-score, IQR, MAD", or
just "try 3 approaches for the outliers" and Claude picks them. You get one block with a tab per arm.
Each arm is a separate Claude with its own cells and its own copy of the kernel's variables, so the
arms do not overwrite each other, and your notebook does not change until you keep one.

![A block of two arms, z-score and IQR, with the z-score arm's work and its cell](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/arms.png)

- **A tab** shows the arm's state, what Claude did, its verdict, and its cells with their outputs. You
  can edit and run a cell in a tab: it runs with that arm's variables.
- **Keep this arm** makes its cells normal cells and applies what it changed to your variables (no
  re-run). The other arms are removed. **Discard all** removes the block. **Stop** halts one arm.
- In **Ask** mode you approve the block once; the arms then work in their tabs without asking again.
  In **Read** mode Claude cannot start arms.
- 2 to 4 arms per block, one block working at a time. `@3` counts a block as one cell. A cell in a tab
  shows `#4`: the place it gets when its arm is kept.
- A cell you add or paste in a tab belongs to that arm. A deleted cell of an arm comes back in its arm.
- The arms work under Quire's own instructions for arms. Your own system prompt is for the chat.

What an arm shares with your notebook, because it is the same kernel:

| Not shared (until you keep the arm) | Shared |
|---|---|
| names it binds, rebinds or deletes | objects changed in place (`df["x"] = ...`, `items.append(...)`): Quire warns on the tab when the shape of one of your variables changed |
| its cells | module state (`random.seed`, `plt.rcParams`, the working folder), files, GPU memory |
| | names that start with `_`, and IPython's `In`, `Out`, `_` |

The agents think at the same time, but one kernel runs one cell at a time: the cells of all arms take
turns with each other and with yours. After a kernel restart an arm's cells and verdict are still
there, its variables are not: keeping it then keeps the cells only.

In the `.ipynb` a block is ordinary cells: a summary cell, then the cells of each arm, marked in
`metadata.quire`. Any notebook program opens it.

### Outputs

- **Text** with ANSI colours, stdout and stderr, and tracebacks in colour.
- **Tables** (pandas DataFrames), **images** (PNG, JPEG, SVG), **LaTeX** and **Markdown**.
- **matplotlib** and **seaborn** plots, as PNG.
- **HTML.** Plain HTML is drawn in the page, cleaned. HTML with scripts or its own style sheet runs in a
  sandboxed frame.
- **Plotly** figures (`fig.show()`, or a figure as a cell's last value) are interactive.
- **Mermaid.** A ```` ```mermaid ```` block in a text cell, or in an answer from Claude, becomes a
  diagram, with a **Source** button to see its text. Text cells also render maths (`$...$`, `$$...$$`) and
  GitHub-style tables and task lists.

Scripted HTML, Plotly and Mermaid each run in a sandboxed frame: see [Security model](#security-model).

To hide the outputs of a cell, click in the margin on their left, or press `o`. One line stays that says
how many outputs are hidden, and whether one is an error: a click on it shows them again. They are hidden
on the page only: they stay in the file, and Claude still reads them.

### Rich output

The kernel draws four things with [rich](https://github.com/Textualize/rich): the result of a cell,
`print` in the notebook, `logging`, and tracebacks. A list, a dict or a dataclass is laid out to the
width of the page; log lines get their level and time; a traceback is a box with the code around each
frame. The colours are the 16 standard ANSI colours, so the theme draws them, and a saved notebook reads
the same in any Jupyter front end. Claude reads the text without the colour codes.

- `print` keeps its text exactly. A `print` to a file, or of text with control characters (a `\r`
  progress line, colour codes), is Python's own `print`. Imported modules keep Python's `print`.
- `logging.basicConfig()` with no handler, stream, file or format gets rich's handler; a call that sets
  its own format is left alone.
- Quire uses the `rich` of the notebook's environment; when it has none, Quire lends its own copy, and
  nothing else of Quire's packages. Hover the kernel's state to see which `rich` is in use.
- To turn it off for a notebook, set `"rich_output": false` in its `quire` metadata.

Claude looks at PNG and JPEG outputs as pictures. An image that exists only as SVG it reads as source
text, so for a plot Claude should look at, keep PNG on (the default of matplotlib).

### Widgets

The controls of [ipywidgets](https://ipywidgets.readthedocs.io/) (sliders, text boxes, check boxes,
buttons, boxes), `interact`, the Output widget (`with out:`) and `tqdm.notebook` progress bars work. Two
browser tabs on one notebook show the same state. Widgets live in the kernel: after a kernel restart, or
in a notebook read from disk, a widget shows one line in its place until you run its cell again.

Widgets made with [anywidget](https://anywidget.dev) (`anywidget.AnyWidget`, Plotly's `FigureWidget`)
work too. Their code comes from the kernel, so each one runs in a sandboxed frame, follows the theme,
and reloads when its code changes. Other widget libraries show one line that names what is missing.
Quire never loads widget code from the web.

![interact with a slider and a dropdown, and a tqdm progress bar](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/widgets.png)

### Outline and sections

`Cmd+Shift+O`, or the first button of the toolbar, shows the outline on the left: the `#`, `##` and `###`
headings of the text cells, as a tree. A click goes to the cell.

A text cell that starts with a heading has a chevron. It folds the section under it: every cell up to the
next heading of the same or a higher level (`←` / `→` in command mode). Folded cells are only off the
page: Claude still reads them and "run all" still runs them. The fold is saved in the notebook file
(`metadata.quire.folded`); Jupyter ignores it.

### Git

`Cmd+Shift+G`, the **Git** tab of the sidebar or the branch button of the toolbar shows the repository
that holds the open file. The folder Quire serves need not be a repository itself: it can lie inside
one or hold several, and the open file says which one is on show.

- **Changes** lists the files with a change that the next commit leaves, **Staged** the ones it takes.
  `+` stages a file and `−` takes it out again; the buttons beside the two titles do it for every file.
  A file edited after it was staged is in both lists.
- A click on a notebook opens it and shows its changes since the last commit, cell by cell, with the
  text you typed but have not saved. A changed cell can take its committed source back.
- Type a message and press **Commit** (`Cmd+Enter` in the message). Under the message is the name and
  email the commit is signed as. The repository's hooks run, as with `git commit` in a terminal. When a
  hook or git says no, its words are shown and the message stays.
- The **✦** button beside Commit has an agent write the message from what is staged. It works when one
  agent is connected: Claude first, else Codex, else opencode. The agent gets the staged changes as text
  (a notebook as the source of its cells, without outputs), the last commit subjects for their style,
  and no tool. Its answer goes into the message box for you to read and change: nothing is committed.
- When the served folder is itself in a repository, the first line of the files names the branch and
  each changed file carries a letter (`M`, `A`, `U`...). The box button there keeps outputs out of
  commits: with it on, commits of notebooks hold the cells and no outputs.

Quire has no pull, push, branch switch or merge: use the terminal (`Cmd+J`) for those.

### Find and replace

`Cmd+F`, or `f` in command mode, opens the find bar over the sources of the cells. Options: match case, whole word, regular expression. `Enter` / `Shift+Enter` go to the next and
previous match; the second row replaces one match or all.

### Variables

`Cmd+Shift+I`, or "Variables" in the toolbar, opens the kernel's variables in the drawer under the
notebook. The list follows the kernel: it updates after each run.

- Click a variable to see it. A pandas or polars DataFrame (or a pandas Series) is a grid, 50 rows to a
  page, with its dtypes and its index:
  - **Sort**: click a column's header (ascending, descending, then the frame's own order).
  - **Filter**: "Filter" adds a condition on a column; all conditions must hold. Text: contains, equals,
    starts with. Numbers and dates: =, ≠, <, ≤, >, ≥, between (dates as `2024-01-31` or
    `2024-01-31 14:30`). Any column: is missing, is not missing. The search box finds text in any column,
    in any case. The grid says "N of M rows".
  - **Summary**: the chart button of a header shows the column's dtype, missing and distinct counts, then
    min, quartiles, max and mean with a histogram for numbers, or the most frequent values for text. It
    covers the filtered rows.
  - **Copy as code**: copies the pandas or polars expression of the filter and the order, to paste in a
    cell (it writes pandas as `pd` and polars as `pl`).
  - **Full size**: opens the same view over the notebook; `Esc` brings it back to the pane.
- The kernel does the work on your frame, never copies or changes it, and sends one page. Each request
  stops after 8 seconds and says what took too long. A polars LazyFrame shows its schema only: filtering
  it would run its query.
- An array or a tensor shows its shape, dtype, statistics and a corner of its values. A dict, list, set or
  tuple shows its items. Anything else shows a short description. These are drawn by the server with
  [rich](https://github.com/Textualize/rich), as text in the colours of the theme, as wide as the pane;
  they have no filter.

![The outline on the left, and the variables drawer under the notebook showing a DataFrame](https://raw.githubusercontent.com/jwuthri-cloud/QuireAi/main/docs/img/variables.png)

### Terminal

`Cmd+J`, or "Terminal" in the toolbar, opens a shell on the other tab of the drawer. It is your login
shell, in the notebook's folder, on the machine that runs Quire (so on the remote machine when Quire runs
there).

- Each notebook has one. It keeps running when you hide it, reload the page or lose the connection, and
  shows its recent output when you come back. "End shell" ends it; so does stopping Quire.
- Only you reach it: it is behind the same login as the notebook. Claude has no access to it.
- macOS and Linux only.

### Debugger

Click beside a line of a code cell to set a breakpoint (or `F9` on the cursor's line), then **Debug cell**
(`⌥⇧↵`, the cell's `⋯` menu, or the command palette). The cell runs as usual, in turn with the other runs,
and pauses at the first breakpoint it reaches; with no breakpoint anywhere, it pauses on its first line.

- The paused line is marked in its cell, also in a function that an earlier cell defined. A stop in a module
  of your own (a `.py` file) names the file and the line.
- The **Debugger** tab of the drawer shows the call stack, the variables of the chosen frame as a tree, and a
  box that evaluates an expression in that frame. Continue `F8`, step over `F10`, step in `F11`, step out
  `⇧F11`; stop `⇧F8` ends the session and interrupts the run. Interrupt, restart and shutdown also end it.
- Only your code stops: libraries, IPython, ipykernel and Quire's own helper are stepped over.
- Breakpoints live in the page, per cell, and follow their lines as you edit; they are not saved in the
  notebook. Two tabs of a notebook show the same session.
- While the code is paused, the runs queued behind it wait, Claude's included; the Variables tab and
  Claude's reads of variables still answer. The kernel's state says **paused**.
- It needs ipykernel with debugpy (ipykernel brings it). A kernel that cannot debug says why, and **Debug
  cell** is off. Cells of arms cannot be debugged.

### Export

The **Export** menu in the toolbar (also in the command palette) saves the open notebook as a file named
after it. It holds what the page shows now, unsaved edits and hidden cells included.

- **Python script (`.py`)** in [Jupytext](https://jupytext.readthedocs.io)'s percent format: `# %%`
  starts a code cell, text cells are comments, questions to Claude and arms become Markdown cells,
  IPython magics are commented out. No outputs.
- **HTML file** with every output, that opens from disk with no network: plotly.js and mermaid are put in
  the file only when a figure or a diagram needs them. Scripted outputs stay in sandboxed frames.
- **PDF**: that HTML file, printed by the browser in a new tab.

### Themes

The palette button in the top bar lists the themes; the command palette has them too ("Theme: ..."). Two
are Quire's own (Ink, Paper). The others follow code editor themes: Monokai and Mariana (Sublime Text),
Dark+ and Light+ (VS Code), One Dark, Dracula, Nord, Solarized Dark, Solarized Light and GitHub Light.
They colour code as those editors do: keywords, `def`/`class`, constants, names of functions and classes,
variables and operators each get their own colour. The choice is kept in the browser.

### Layout and the command palette

Drag the edge of the sidebar, of the Claude panel, or of the drawer (terminal, variables and debugger), to
resize it; the arrow keys work on the edge too, and a double click gives it its own size back. The sizes
are kept in the browser.
The button at the right of the top bar shows or hides the panel.

`Cmd+Shift+P` opens the command palette: every command, with its key, to search by name.

## Keys

| Key | Action |
|---|---|
| `Shift+Enter` / `Cmd+Enter` | run cell and go to the next / run cell |
| `Enter` / `Esc` | edit mode / command mode |
| `j` / `k` (or `↓` / `↑`) | select the next / previous cell |
| `a` / `b` | insert cell above / below |
| `x` / `v` | cut cell / paste it below (`Cmd+X`, `Cmd+C`, `Cmd+V` work too) |
| `d d` / `z` | delete cell / put the deleted cell back |
| `y` / `m` / `r` | change the cell to code / text / raw |
| `i i` / `0 0` | interrupt / restart the kernel |
| `c` | ask Claude here (new agent cell) |
| `o` | collapse or expand a question for Claude, or the outputs of a code cell |
| `←` / `→` | fold / unfold the section under the selected heading |
| `Cmd+S` | save |
| `Cmd+Shift+E` / `Cmd+Shift+O` / `Cmd+Shift+G` | show or hide the files / the outline / Git |
| `Cmd+K` | ask in the panel |
| `Cmd+J` | show or hide the terminal |
| `Cmd+F` / `f` | find and replace in the cells |
| `Cmd+Shift+I` | show or hide the variables |
| `F9` / `⌥⇧↵` | set or clear a breakpoint / debug the cell |
| `F8` / `F10` / `F11` / `⇧F11` / `⇧F8` | continue / step over / step in / step out / stop (while debugging) |
| `Cmd+Shift+P` | all commands |
| `Shift+Tab` (in panel) | switch permission mode |
| `Shift+Tab` (in a code cell) | the kernel's docs for the name at the cursor (after spaces only: dedent) |
| `Ctrl+Space` (in a code cell) | completions from the kernel and the editor |
| `Tab` (in a code cell) | right after code: the completions, and with the list open, the chosen one. Elsewhere: indent |

In a code cell, completions come from the running kernel (attributes of live objects, dict keys, paths,
magics) together with the editor's own, each with its kind. Hovering a name shows its signature and
docstring, and typing `(` or `,` in a call shows that call's signature (`Esc` closes it). With ipykernel 7
or later it works while a cell runs. With the kernel off, only the editor's own completion is there: typing never starts a kernel.

On Linux, `Ctrl` takes the place of `Cmd`.

## Security model

Quire runs code on your computer, and lets Claude run code there: run it only on notebooks and folders
you are willing to execute. Within that, it keeps a page or a notebook from doing more than it should.

- **Local only.** The server listens on `127.0.0.1`. Each start makes a new random launch token; the
  printed link exchanges it for a session cookie (named after the port). Every request needs that cookie,
  a `Host` header naming this server (against DNS rebinding) and, when the browser sends one, an `Origin`
  of this app (against other sites' scripts).
- **A notebook from disk is untrusted.** Outputs that carry scripts (HTML with `<script>`, Plotly,
  Mermaid) run in frames with `sandbox="allow-scripts"` and no same-origin access: they cannot read the
  page or its cookie, or call Quire's API. Other HTML and the HTML of widgets are cleaned with DOMPurify
  before they reach the page; Markdown is drawn without its raw HTML. The code of ipywidgets comes from
  Quire's own bundle, never from a URL. An anywidget's code comes from the kernel and runs in a sandboxed
  frame; the page reads each message from that frame as untrusted.
- **Paths stay in the served folder.** Every path from the page is checked: no absolute path, no `..`,
  no symbolic link that leaves the folder.
- **Files are shown, never run.** A text file is shown as text. An image is served with
  `Content-Security-Policy: sandbox` and `nosniff`, so an SVG opened at its address cannot run a script
  in Quire's origin. Quire saves a text file only over an existing one, never a notebook.
- **Git runs nothing while you look.** To list the changes and to read a commit, Quire calls git with
  hooks, filter programs, the file-system monitor and every transport turned off, so a repository from
  someone else cannot make it run a program. Two actions are your own git, and happen only on your click
  in the Git tab: staging runs the repository's clean filters (Git LFS, Quire's own), and a commit runs
  its hooks, as both do in a terminal. A third click sends what is staged to the connected agent, to
  write the commit message: the agent has no tool there, and files outside the served folder, large
  files and binary files are named but not sent.
- **Claude works within its mode.** In Read mode it can only read; in Ask mode it asks before it runs
  code, and every edit can be undone. Cells you hide from Claude are left out of its context and its
  tools refuse to read them. Claude has no access to the terminal. Codex and opencode get the same tools
  through an MCP server on `127.0.0.1` that takes only the chat's own token and refuses requests from a
  web page.

## Limits

- One user, on one computer (or one machine reached through an SSH tunnel). No sharing or collaboration
  between people; two tabs on one notebook stay in step.
- Python kernels only.
- Each turn starts with a context packet of about 6,000 tokens: long cells, outputs and variables are
  cut to fit. Claude reads more with its tools (a cell, an output, a variable) when it needs to.
- The terminal works on macOS and Linux only.
- Widgets: `@jupyter-widgets/base`, `@jupyter-widgets/controls`, the Output widget and anywidget. An
  anywidget's code is limited to 20 MB. anywidget support is tested against its front-end contract, not
  yet with many real widgets.
- Codex and opencode are new and less tried than Claude.
- Lock files are not in the repository: installs resolve fresh, with a 7-day release cooldown.

## Project layout

```
server/     Python: Starlette + jupyter_client + claude-agent-sdk
  src/quire/
    agent/    conversations (the chat, the arms), tools, prompts, attachments; backends/ for Claude,
              Codex and opencode, and the MCP server for the CLIs
    context/  context packet: cells, variables, token budget
    doc/      notebook model, .ipynb I/O, checkpoints, blocks of arms
    kernel/   kernel lifecycle, execution, variables, widgets, rich output
    files.py  the files sidebar's folder listing and path checks
web/        React + TypeScript + Vite, CodeMirror 6, plain CSS tokens
examples/   example notebooks, one per feature, and their environment
docs/img/   screenshots for this page
spikes/     de-risking scripts (Agent SDK, kernel protocol)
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

Notes:

- `uv` resolves packages with a 7-day release cooldown (`exclude-newer` in `pyproject.toml`).
- Lock files (`uv.lock`, `package-lock.json`) are gitignored on purpose: they name the package index of
  the machine that made them.
- A [gitleaks](https://github.com/gitleaks/gitleaks) pre-commit hook is configured: `pre-commit install`.

### Release to PyPI

1. Bump `version` in `server/pyproject.toml` and commit.
2. Publish a GitHub release (tag `vX.Y.Z`). The [publish workflow](https://github.com/jwuthri-cloud/QuireAi/blob/main/.github/workflows/publish.yml)
   builds the web app into the package (`server/src/quire/static/`), builds the sdist and wheel, and uploads
   them with PyPI trusted publishing (no token).

To build locally: `(cd web && npm run build) && (cd server && uv build)`; the files land in `server/dist/`.

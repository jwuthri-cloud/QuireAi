# Quire

**A notebook where Claude is a cell.** Quire is a local, single-user, Jupyter-compatible notebook with
Claude built in: ask Claude in a cell or in the side panel, and it reads your cells, outputs and live
kernel variables, then answers, edits or runs code with your permission.

![A Quire notebook: Claude plotted the data in a cell it added and ran, then explained the plot under a question](docs/img/analysis.png)

- **Jupyter-compatible.** Real Jupyter kernels, plain `.ipynb` files. Open any notebook you already have.
- **Claude in the notebook.** Questions for Claude are cells; the side panel shares the same chats.
- **Inspectable context.** Claude sees the notebook through an explicit context packet (cells, outputs,
  variables) that you can open and read.
- **No API key.** Claude runs through your local `claude` CLI and its login.
- **Local only.** Serves on `127.0.0.1` behind a one-time login link.

The [example notebooks](examples/README.md) show every feature below, with their outputs saved.

## Contents

- [Requirements](#requirements) · [Quick start](#quick-start) · [How Claude is reached](#how-claude-is-reached)
  · [The notebook's Python](#the-notebooks-python)
- [Tour](#tour): cells, Claude in a cell and in the panel, modes, mentions, chats, arms, outputs, widgets,
  outline, find, variables, terminal, themes, layout
- [Keys](#keys) · [Security model](#security-model) · [Limits](#limits) · [Project layout](#project-layout)
  · [Develop](#develop)

## Requirements

| Tool | Version | Why |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | recent | Python env + deps (Python ≥ 3.13) |
| Node.js | ≥ 22 | builds the web app |
| [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude`) | signed in | runs Claude (`claude`, then `/login`, or workload identity federation) |

## Quick start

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

`quire [folder or notebook]` serves that folder (default: the current one). With a folder, the start page
lists the notebooks under it and makes new ones. Options:

| Flag | Default | Meaning |
|---|---|---|
| `--port` | `8765` | port to serve on |
| `--model` | your Claude Code default | Claude model to use |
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
for a package that was not imported yet. [`examples/`](examples/README.md) has a `pyproject.toml` for its
notebooks.

## Tour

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

![Claude fixed cell @7 and ran it, added cell @8: its answer lists each tool call and what the run changed in the kernel](docs/img/claude-edit.png)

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

![A question that names the variable $orders, and one that names cell @7](docs/img/claude-cell.png)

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

![A block of two arms, z-score and IQR, with the z-score arm's work and its cell](docs/img/arms.png)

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

Claude looks at PNG and JPEG outputs as pictures. An image that exists only as SVG it reads as source
text, so for a plot Claude should look at, keep PNG on (the default of matplotlib).

### Widgets

The controls of [ipywidgets](https://ipywidgets.readthedocs.io/) (sliders, text boxes, check boxes,
buttons, boxes), `interact`, the Output widget (`with out:`) and `tqdm.notebook` progress bars work. Two
tabs on one notebook show the same state. Widgets live in the kernel: after a kernel restart, or in a
notebook read from disk, a widget shows one line in its place until you run its cell again. Only the
widget classes of `@jupyter-widgets/base` and `@jupyter-widgets/controls` exist: a widget of another
library shows one line that names what is missing. Quire never loads widget code from the web.

![interact with a slider and a dropdown, and a tqdm progress bar](docs/img/widgets.png)

### Outline and sections

`Cmd+Shift+O`, or the first button of the toolbar, shows the outline on the left: the `#`, `##` and `###`
headings of the text cells, as a tree. A click goes to the cell.

A text cell that starts with a heading has a chevron. It folds the section under it: every cell up to the
next heading of the same or a higher level (`←` / `→` in command mode). Folded cells are only off the
page: Claude still reads them and "run all" still runs them. The fold is saved in the notebook file
(`metadata.quire.folded`); Jupyter ignores it.

### Find and replace

`Cmd+F`, or `f` in command mode, opens the find bar over the sources of the cells. Options: match case, whole word, regular expression. `Enter` / `Shift+Enter` go to the next and
previous match; the second row replaces one match or all.

### Variables

`Cmd+Shift+I`, or "Variables" in the toolbar, opens the kernel's variables in the drawer under the
notebook. The list follows the kernel: it updates after each run.

- Click a variable to see it. A DataFrame is a table with its dtypes and its index, 50 rows to a page,
  sortable by a column. An array or a tensor shows its shape, dtype, statistics and a corner of its values.
  A dict, list, set or tuple shows its items. Anything else shows a short description.
- The kernel pages and sorts a frame, so only the rows on show leave it. A wide frame shows the columns
  that fit the pane; the arrows next to "columns" step to the others.
- The server draws the variable with [rich](https://github.com/Textualize/rich), as text in the colours
  of the theme, as wide as the pane.

![The outline on the left, and the variables drawer under the notebook showing a DataFrame](docs/img/variables.png)

### Terminal

`Cmd+J`, or "Terminal" in the toolbar, opens a shell on the other tab of the drawer. It is your login
shell, in the notebook's folder, on the machine that runs Quire (so on the remote machine when Quire runs
there).

- Each notebook has one. It keeps running when you hide it, reload the page or lose the connection, and
  shows its recent output when you come back. "End shell" ends it; so does stopping Quire.
- Only you reach it: it is behind the same login as the notebook. Claude has no access to it.
- macOS and Linux only.

### Themes

The palette button in the top bar lists the themes; the command palette has them too ("Theme: ..."). Two
are Quire's own (Ink, Paper). The others follow code editor themes: Monokai and Mariana (Sublime Text),
Dark+ and Light+ (VS Code), One Dark, Dracula, Nord, Solarized Dark, Solarized Light and GitHub Light.
They colour code as those editors do: keywords, `def`/`class`, constants, names of functions and classes,
variables and operators each get their own colour. The choice is kept in the browser.

### Layout and the command palette

Drag the edge of the Claude panel, or of the drawer (terminal and variables), to resize it; the arrow keys
work on the edge too, and a double click gives it its own size back. The sizes are kept in the browser.
The button at the right of the top bar shows or hides the panel. The Quire name at the top left goes
back to the start page.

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
| `o` | collapse or expand a question for Claude |
| `←` / `→` | fold / unfold the section under the selected heading |
| `Cmd+S` | save |
| `Cmd+Shift+O` | show or hide the outline |
| `Cmd+K` | ask in the panel |
| `Cmd+J` | show or hide the terminal |
| `Cmd+F` / `f` | find and replace in the cells |
| `Cmd+Shift+I` | show or hide the variables |
| `Cmd+Shift+P` | all commands |
| `Shift+Tab` (in panel) | switch permission mode |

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
  before they reach the page; Markdown is drawn without its raw HTML. Widget code comes only from Quire's own bundle, never from a URL.
- **Claude works within its mode.** In Read mode it can only read; in Ask mode it asks before it runs
  code, and every edit can be undone. Cells you hide from Claude are left out of its context and its
  tools refuse to read them. Claude has no access to the terminal.

## Limits

- One user, on one computer (or one machine reached through an SSH tunnel). No sharing or collaboration
  between people; two tabs on one notebook stay in step.
- Python kernels only.
- Each turn starts with a context packet of about 6,000 tokens: long cells, outputs and variables are
  cut to fit. Claude reads more with its tools (a cell, an output, a variable) when it needs to.
- The terminal works on macOS and Linux only.
- Widgets: only `@jupyter-widgets/base`, `@jupyter-widgets/controls` and the Output widget.
- Lock files are not in the repository: installs resolve fresh, with a 7-day release cooldown.

## Project layout

```
server/     Python: Starlette + jupyter_client + claude-agent-sdk
  src/quire/
    agent/    Claude conversations (the chat, the arms), tools, prompts, attachments
    context/  context packet: cells, variables, token budget
    doc/      notebook model, .ipynb I/O, checkpoints, blocks of arms
    kernel/   kernel lifecycle, execution, variables, widgets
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

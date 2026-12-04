# Quire

**A notebook where Claude is a cell.** Quire is a local, single-user, Jupyter-compatible notebook with
Claude built in: ask Claude in a cell or in the side panel, and it reads your cells, outputs and live
kernel variables, then answers, edits or runs code with your permission.

- **Jupyter-compatible.** Real Jupyter kernels, plain `.ipynb` files. Open any notebook you already have.
- **Claude in the notebook.** Inline "Ask Claude" cells and a side panel share one conversation.
- **Inspectable context.** Claude sees the notebook through an explicit context packet (cells, outputs,
  variables) that you can open and read.
- **No API key.** Claude runs through your local `claude` CLI and its login.
- **Local only.** Serves on `127.0.0.1` behind a one-time login link.

## Requirements

| Tool | Version | Why |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | recent | Python env + deps (Python ≥ 3.13) |
| Node.js | ≥ 22 | builds the web app |
| [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude`) | signed in | runs Claude (`claude`, then `/login`, or workload identity federation) |

Quire uses whatever `claude -p` uses on that machine, and no API key.

## Quick start

```bash
git clone https://github.com/jwuthri-cloud/QuireAi.git && cd QuireAi
(cd web && npm install && npm run build)
cd server && uv sync && uv run quire ../examples/demo.ipynb
```

Quire prints a login link and opens it in your browser:

```
Quire is serving .../QuireAi/examples

  http://127.0.0.1:8765/api/login?token=...&path=demo.ipynb
```

`quire [folder or notebook]` serves that folder. Options:

| Flag | Default | Meaning |
|---|---|---|
| `--port` | `8765` | port to serve on |
| `--model` | your Claude Code default | Claude model to use |
| `--no-browser` | off | print the link, don't open it |
| `--dev` | off | serve the API only, for the Vite dev server |

**Kernel:** Quire uses the nearest `.venv` above the notebook (it needs `ipykernel`), otherwise its own
Python.

### On another machine

Start Quire there with `--no-browser --port N`, forward the same port, and open the printed link locally.
The port must be the same on both sides.

```bash
ssh -N -L N:127.0.0.1:N host
```

## Using it

### Keys

| Key | Action |
|---|---|
| `Shift+Enter` | run cell |
| `Enter` / `Esc` | edit mode / command mode |
| `a` / `b` | insert cell above / below |
| `x` / `v` | cut cell / paste it below (`Cmd+X`, `Cmd+C`, `Cmd+V` work too) |
| `d d` / `z` | delete cell / put the deleted cell back |
| `y` / `m` / `r` | change the cell to code / text / raw |
| `c` | ask Claude here (new agent cell) |
| `o` | collapse or expand a question for Claude |
| `←` / `→` | fold / unfold the section under the selected heading |
| `Cmd+Shift+O` | show or hide the outline |
| `Cmd+K` | ask in the panel |
| `Cmd+J` | show or hide the terminal |
| `Cmd+F` / `f` | find and replace in the cells |
| `Cmd+Shift+I` | show or hide the variables |
| `Cmd+Shift+P` | all commands |
| `Shift+Tab` (in panel) | switch permission mode |

The toolbar above the notebook has the same actions as buttons: run, run all, stop and restart the kernel,
add a cell, cut / copy / paste, move, and the kind of the selected cell. "Commands" opens the full list.

### Outline and sections

`Cmd+Shift+O`, or the first button of the toolbar, shows the outline on the left: the `#`, `##` and `###`
headings of the text cells, as a tree. A click goes to the cell.

A text cell that starts with a heading has a chevron. It folds the section under it: every cell up to the
next heading of the same or a higher level. Folded cells are only off the page: Claude still reads them and
"run all" still runs them. The fold is saved in the notebook file (`metadata.quire.folded`); Jupyter
ignores it.

### Terminal

`Cmd+J`, or "Terminal" in the toolbar, opens a shell under the notebook. It is your login shell, in the
notebook's folder, on the machine that runs Quire (so on the remote machine when Quire runs there).

- Each notebook has one. It keeps running when you hide it, reload the page or lose the connection, and
  shows its recent output when you come back. "End shell" ends it; so does stopping Quire.
- Only you reach it: it is behind the same login as the notebook. Claude has no access to it.
- macOS and Linux only.

### Variables

`Cmd+Shift+I`, or "Variables" in the toolbar, opens the kernel's variables on a second tab of the same
drawer. The list follows the kernel: it updates after each run.

- Click a variable to see it. A DataFrame is a table with its dtypes and its index, 50 rows to a page.
  An array or a tensor shows its shape, dtype, statistics and a corner of its values. A dict, list, set
  or tuple shows its items. Anything else shows a short description.
- The kernel pages and sorts a frame, so only the rows on show leave it. A wide frame shows the columns
  that fit the pane; the arrows next to "columns" step to the others.
- The server draws the variable with [rich](https://github.com/Textualize/rich), as text in the colours
  of the theme, as wide as the pane.

### Prompts

- `@3` — cell 3. `@above` — every cell above the asking one (in the panel: every cell).
- `$name` — a kernel variable.

Referenced cells and variables are sent in full, cut to the context budget.

### Permission modes

| Mode | Claude can |
|---|---|
| **Read** | only read |
| **Ask** | propose edits you keep or undo; asks before running code |
| **Auto** | edit and run without asking |

The panel's message box holds the mode and the model (your Claude Code default, or Fable, Opus, Sonnet,
Haiku). Changing the model keeps the conversation.

### Attachments

Images (PNG, JPEG, GIF, WebP) and text files can go with a panel message: paperclip, paste, or drop.
At most 5 files, 5 MB each, 10 MB total; long text files are cut. Quire does not keep the files.

### Outputs

Text, tables, images (PNG, JPEG, SVG), LaTeX and HTML render as in Jupyter. Plotly figures (`fig.show()`)
are interactive, and a ```` ```mermaid ```` block in a text cell or in an answer from Claude becomes a
diagram. HTML with scripts, Plotly and Mermaid each run in a sandboxed frame: a notebook from disk is not
trusted, and what it draws cannot reach the page or the API.

Claude looks at PNG and JPEG outputs as pictures. An image that exists only as SVG it reads as source
text, so for a plot Claude should look at, keep PNG on (the default of matplotlib).

### Themes

The palette button in the top bar lists the themes; the command palette has them too ("Theme: ..."). Two
are Quire's own (Ink, Paper). The others follow code editor themes: Monokai and Mariana (Sublime Text),
Dark+ and Light+ (VS Code), One Dark, Dracula, Nord, Solarized Dark, Solarized Light and GitHub Light.
They colour code as those editors do: keywords, `def`/`class`, constants, names of functions and classes,
variables and operators each get their own colour. The choice is kept in the browser.

### Chats

A notebook can have many chats. The panel header names the open one; its menu reopens earlier ones with
their timeline and Claude's memory. "New chat" in that menu, or `/clear`, starts a new chat. Chats live in
`~/.quire/sessions/`, never in the notebook.

### System prompt

**System prompt** in the chat menu (also in the command palette, and linked from each turn's context box)
shows the instructions Claude works under, and lets you change them. Your text is kept in
`~/.quire/system_prompt.md` and counts for every notebook on the computer; saving the built-in text again
removes the file. Claude Code keeps the prompt a session started with, so after a change each chat goes on
in a fresh Claude session from its next question: Claude gets the whole notebook again, but not the
earlier talk. Quire does not load `CLAUDE.md` or your Claude Code settings.

### Arms: try several approaches side by side

Ask for it in a cell or in the panel: "try 3 approaches to flag the outliers: z-score, IQR, MAD", or
just "try 3 approaches for the outliers" and Claude picks them. You get one block with a tab per arm.
Each arm is a separate Claude with its own cells and its own copy of the kernel's variables, so the
arms do not overwrite each other, and your notebook does not change until you keep one.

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

## Project layout

```
server/     Python: Starlette + jupyter_client + claude-agent-sdk
  src/quire/
    agent/    Claude conversations (the chat, the arms), tools, prompts, attachments
    context/  context packet: cells, variables, token budget
    doc/      notebook model, .ipynb I/O, checkpoints, blocks of arms
    kernel/   kernel lifecycle, execution, variables per arm
web/        React + TypeScript + Vite, CodeMirror 6, plain CSS tokens
examples/   demo.ipynb, a small notebook to try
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

# Quire

A notebook where Claude is a cell. Local, single user.

- Jupyter-compatible: real kernels, `.ipynb` files.
- Claude works inside the notebook: inline agent cells and a side panel share one chat.
- Claude sees the notebook through an explicit, inspectable context packet (cells, outputs, live variables).
- Claude runs through your local `claude` CLI and its login. No API key.

## Layout

- `server/` Python: Starlette + `jupyter_client` + `claude-agent-sdk`.
- `web/` React + TypeScript + Vite, CodeMirror 6, plain CSS tokens.
- `spikes/` three de-risking scripts (Agent SDK, toolchain, kernel protocol).

- `examples/demo.ipynb` a small notebook to try it on.

## Run

```bash
cd web && npm install && npm run build
cd ../server && uv sync && uv run quire ../examples/demo.ipynb
```

`quire [folder or notebook]` serves that folder on `127.0.0.1:8765` and prints a one-time login link.
The kernel uses the nearest `.venv` above the notebook (it needs `ipykernel`), else Quire's own Python.
Claude needs the `claude` command, signed in (`claude`, then `/login`) or set up with workload identity
federation. Quire uses whatever `claude -p` uses on that machine, and no API key.

To use Quire on another machine, start it there with `--no-browser --port N`, forward the same port
(`ssh -N -L N:127.0.0.1:N host`) and open the printed link. The port must be the same on both sides.

Keys: `Shift+Enter` run, `Enter` edit, `Esc` command mode, `a`/`b` insert, `c` ask Claude here,
`o` collapse or expand a question for Claude, `Cmd+K` ask in the panel, `Cmd+Shift+P` all commands.

In a prompt, `@3` means cell 3, `@above` every cell above the asking one (in the panel: every cell) and
`$name` a kernel variable. Claude gets these in full, cut to the context budget. Permission modes: **Read** (Claude only
reads), **Ask** (edits arrive as proposals you keep or undo; runs ask first), **Auto** (no questions).

The panel's message box holds the mode (`Shift+Tab` switches it) and the model (the default of your Claude
Code, or Fable, Opus, Sonnet, Haiku; the conversation stays when you change it).

Images (PNG, JPEG, GIF, WebP) and text files go with a panel message: the paperclip, a paste, or a drop on
the box. At most 5 files, 5 MB each, 10 MB together; a long text file is cut. Quire does not keep the files.

A notebook can have many chats with Claude. The panel's header names the open one; its menu lists the
earlier ones and opens them again, with their timeline and Claude's memory of them. The pencil button or
`/clear` starts a new chat. Chats are kept in `~/.quire/sessions/`, never in the notebook.

## Develop

```bash
cd server && uv sync && uv run pytest          # add `-m live` for one real turn through `claude`
cd web && npm install && npm test && npm run typecheck
ruff check server        # Homebrew ruff
uv run quire ../examples --dev                 # API only; then `npm run dev` in web/ (Vite on :5173)
```

Packages come from the configured registry with a 7-day release cooldown.

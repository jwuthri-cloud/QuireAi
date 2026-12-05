# Example notebooks

One notebook per part of Quire. Each is short, runs top to bottom, and is saved with its outputs, so it
also reads on GitHub. The questions for Claude were asked in Quire, in **Auto** mode; their answers are
saved in the file. All data is made up.

| Notebook | Shows |
|---|---|
| [`01-basics.ipynb`](01-basics.ipynb) | cells, command and edit mode, the kernel's state, interrupt and restart, raw cells |
| [`02-outputs.ipynb`](02-outputs.ipynb) | text, stderr, ANSI colours, an error, a DataFrame, matplotlib, seaborn, SVG, HTML with a script, LaTeX, Plotly |
| [`03-markdown.ipynb`](03-markdown.ipynb) | text cells: lists, tables, task lists, maths, code, Mermaid diagrams |
| [`04-widgets.ipynb`](04-widgets.ipynb) | ipywidgets controls, linked controls, `interact`, `tqdm.notebook` progress bars |
| [`05-claude-in-a-cell.ipynb`](05-claude-in-a-cell.ipynb) | questions for Claude in cells, `$variable` and `@cell` mentions, the three modes, an edit Claude made and ran |
| [`06-arms.ipynb`](06-arms.ipynb) | arms: two approaches to outliers side by side in one block, before you keep one |
| [`07-long-notebook.ipynb`](07-long-notebook.ipynb) | a longer notebook to try the outline, folding, find and replace, the variables drawer and the terminal |
| [`08-analysis-with-claude.ipynb`](08-analysis-with-claude.ipynb) | a small end-to-end analysis: you load the data, Claude summarises, plots and explains it |
| [`09-rich-output.ipynb`](09-rich-output.ipynb) | results, `print`, `logging` and tracebacks drawn by rich; where to try the Export menu |

`demo.ipynb` is the older demo notebook.

Open the folder in Quire and every notebook is in the files sidebar on the left; each one you open gets
its own tab and kernel.

On GitHub, Plotly figures and widgets do not show: GitHub draws neither. Open the notebooks in Quire to
see them.

## Set up

The notebooks need a few packages (pandas, matplotlib, seaborn, plotly, ipywidgets, tqdm), listed in
[`pyproject.toml`](pyproject.toml). `rich` is not in the list: when the environment has none, Quire lends
its own copy to the kernel. Make the environment in this folder: Quire uses the nearest `.venv`
above a notebook as its kernel.

```bash
cd examples
uv sync
```

Then start Quire on this folder (from `server/`, after the steps of the main [README](../README.md)):

```bash
uv run quire ../examples
```

The kernel's label next to its state reads `.venv` when Quire uses this environment. If Quire was already
running when you made the `.venv`, restart Quire.

`uv sync` writes a `uv.lock` here; it is ignored by git, as in the rest of the repository.

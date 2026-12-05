#!/usr/bin/env bash
# Makes the folder the tour is recorded in: a copy of examples/ plus tour.ipynb, as its own Git repository
# (so the Git scene can commit without touching this one). Usage: docs/video/make-demo.sh <folder>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
demo="${1:?usage: make-demo.sh <folder>}"
rm -rf "$demo"
cp -R "$here/../../examples" "$demo"
cd "$demo"
rm -rf .venv uv.lock
uv sync -q
.venv/bin/python -c 'import ipykernel, ipywidgets, pandas, matplotlib.pyplot, seaborn, plotly, tqdm'  # warm the .pyc files: a cold kernel takes a minute
printf '.venv/\nuv.lock\n' > .gitignore
git init -q -b main
git config user.name "Quire Demo"
git config user.email demo@example.com
git add -A && git commit -qm "Example notebooks"

.venv/bin/python - <<'EOF'
import nbformat as nbf

nb = nbf.v4.new_notebook()
nb.cells = [
    nbf.v4.new_markdown_cell("# Coffee shop sales\n\nFour weeks of orders from two shops. All data is made up."),
    nbf.v4.new_code_cell('''import numpy as np
import pandas as pd

rng = np.random.default_rng(7)
items = {"espresso": 2.8, "latte": 4.2, "croissant": 3.1, "cake": 5.5}
n = 240
sales = pd.DataFrame({
    "date": pd.Timestamp("2026-11-02") + pd.to_timedelta(rng.integers(0, 28, n), unit="D"),
    "shop": rng.choice(["Canal St", "Market Sq"], n),
    "item": rng.choice(list(items), n, p=[.3, .35, .2, .15]),
    "qty": rng.integers(1, 5, n),
})
sales["price"] = sales["item"].map(items)
sales = sales.sort_values("date", ignore_index=True)
sales.head()'''),
    nbf.v4.new_code_cell('''def weekly_totals(df):
    weeks = df["date"].dt.isocalendar().week
    totals = df.groupby(weeks)["qty"].sum()
    return totals

weekly_totals(sales)'''),
]
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
nbf.write(nb, "tour.ipynb")
EOF
printf 'espresso\nlatte\ncroissant\ncake\nflat white\nbanana bread\nchai latte\n' > menu.txt
git add -A && git commit -qm "Start the coffee sales notebook"
# Forget the chats of an earlier recording: Quire keeps them in ~/.quire/sessions/, by notebook path.
.venv/bin/python - <<'EOF'
import hashlib, pathlib, shutil
for nb in pathlib.Path(".").glob("*.ipynb"):
    digest = hashlib.sha256(str(nb.resolve()).encode()).hexdigest()[:16]
    shutil.rmtree(pathlib.Path.home() / ".quire" / "sessions" / digest, ignore_errors=True)
EOF
echo "demo folder ready: $demo"

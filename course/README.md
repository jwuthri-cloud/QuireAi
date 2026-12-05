# A Python course in notebooks

Fifteen notebooks that take you from your first line of Python to building and evaluating programs that use
a large language model. Each notebook says what you will learn, explains one idea per cell in plain words,
runs from top to bottom, and ends with exercises (with solutions) and a short recap. All data is made up in
the notebook or comes with scikit-learn: nothing is downloaded.

The notebooks are plain `.ipynb` files: open them in Quire or in Jupyter.

## The path

| # | Notebook | You learn | Needs |
|---|---|---|---|
| | **Part 1: Python basics** | | |
| 1 | [`01-values-variables-and-types`](01-values-variables-and-types.ipynb) | numbers, text, booleans, variables, types, f-strings | Python only |
| 2 | [`02-control-flow`](02-control-flow.ipynb) | `if`, `for`, `while`, `break`, comprehensions, `match` | 1 |
| 3 | [`03-functions-errors-and-debugging`](03-functions-errors-and-debugging.ipynb) | functions, type hints, tracebacks, `try`/`except`, `raise`, debugging with `assert` | 2 |
| 4 | [`04-lists-dicts-sets-files-and-json`](04-lists-dicts-sets-files-and-json.ipynb) | lists, tuples, dicts, sets, files, CSV, JSON | 3 |
| 5 | [`05-classes-and-dataclasses`](05-classes-and-dataclasses.ipynb) | classes, methods, properties, inheritance, `@dataclass` | 4 |
| | **Part 2: Data** | | |
| 6 | [`06-numpy-essentials`](06-numpy-essentials.ipynb) | arrays, vectorised maths, broadcasting, masks, axes, seeded random numbers | 1-5, NumPy |
| 7 | [`07-pandas-load-select-filter`](07-pandas-load-select-filter.ipynb) | DataFrames, `read_csv`, `loc`/`iloc`, filters, new columns, missing values | 6, pandas |
| 8 | [`08-pandas-group-merge-reshape-plot`](08-pandas-group-merge-reshape-plot.ipynb) | `groupby`, `merge`, `pivot_table`, `melt`, time series, matplotlib plots | 7, matplotlib |
| | **Part 3: Machine learning** | | |
| 9 | [`09-first-scikit-learn-model`](09-first-scikit-learn-model.ipynb) | train/test split, baseline, fit/predict, confusion matrix, precision/recall, thresholds, bootstrap | 8, scikit-learn |
| 10 | [`10-pipelines-cross-validation-and-overfitting`](10-pipelines-cross-validation-and-overfitting.ipynb) | overfitting, `Pipeline`, `ColumnTransformer`, leakage, cross-validation, `GridSearchCV` | 9 |
| | **Part 4: Language models** | | |
| 11 | [`11-calling-a-language-model`](11-calling-a-language-model.ipynb) | the OpenAI Python library: messages, parameters, reasoning effort, tokens and cost, structured output, streaming, errors | 5, an OpenAI API key |
| 12 | [`12-tool-calling`](12-tool-calling.ipynb) | tools with JSON schemas, the tool-calling loop, validation, step limits | 11 |
| 13 | [`13-embeddings-and-basic-rag`](13-embeddings-and-basic-rag.ipynb) | embeddings, cosine similarity, chunking, retrieval and recall@k, answers with sources | 6, 7, 11 |
| 14 | [`14-evaluating-a-language-model`](14-evaluating-a-language-model.ipynb) | an eval set, per-class metrics, bootstrap intervals, comparing two prompts, a model as judge with a rubric | 9, 11 |
| 15 | [`15-decision-model-with-gpt-6-luna`](15-decision-model-with-gpt-6-luna.ipynb) | the Decisions API: a policy-following decision (approve / escalate / reject) with probabilities, costs, thresholds, expected cost, calibration, dev and test sets | 9, 11, 14 |

All notebooks are saved with the outputs of a real run, so they also read on GitHub. Part 4 calls a paid API:
its saved outputs come from one run with `gpt-6-luna` in December 2026, and yours will differ in the details.

## Set up

The notebooks need Python 3.13 and a few packages, listed in [`pyproject.toml`](pyproject.toml). Make the
environment in this folder: Quire uses the nearest `.venv` above a notebook as its kernel.

```bash
cd course
uv sync
```

Then start Quire on this folder (from `server/`, after the steps of the main [README](../README.md)):

```bash
uv run quire ../course
```

In Jupyter instead: `uv run --with jupyterlab jupyter lab` from this folder.

`uv sync` writes a `uv.lock` here; it is ignored by git, as in the rest of the repository.

## Part 4: the language-model notebooks

Notebooks 11 to 15 use the [OpenAI Python library](https://github.com/openai/openai-python) and the
Responses API; notebook 15 also uses the
[Decisions API](https://developers.openai.com/api/docs/guides/decisions). To run them:

1. Install the extra group: `uv sync --group llm`.
2. Make an API key in your OpenAI account and put it in the environment variable `OPENAI_API_KEY` in the
   shell where you start Quire or Jupyter. `OpenAI()` reads it from there. Never write a key in a notebook.
3. Run the notebooks in order.

The model is GPT-6 Luna (`gpt-6-luna`), OpenAI's small, low-cost model; embeddings use
`text-embedding-3-small`. Model names and prices change: check OpenAI's
[models](https://developers.openai.com/api/docs/models) and
[pricing](https://developers.openai.com/api/docs/pricing) pages.

Rough size of each notebook, at the list prices of December 2026 ($0.10 per million input tokens and $0.50
per million output tokens for `gpt-6-luna`; the Decisions guide says its output tokens are not charged):

| Notebook | Calls (about) | Cost (about) |
|---|---|---|
| 11 | 18 | < $0.01 |
| 12 | 15 | < $0.01 |
| 13 | 10 (5 of them embeddings) | < $0.01 |
| 14 | 105, +100 for the exercises | < $0.05 |
| 15 | 80, +40 for the exercises | < $0.05 |

Answers from a model vary from run to run, so your outputs will differ in the details from anyone else's.

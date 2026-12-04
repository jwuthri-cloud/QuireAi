"""Variable inspection and arm variables, running INSIDE the user's kernel.

This file is sent to the kernel as source text, so it must stay self-contained: the standard library
and IPython (always present in an ipykernel kernel), no imports from Quire. Rich output (near the end of
the file) is the one part that needs a package, `rich`, and it imports it only when it is turned on.

Inspection must be safe on any object: it never calls `repr()` or `len()` on types it does not know (a
lazy frame or a remote handle could run a query), and it never raises. Its functions return a JSON string.

Arms (see the end of the file): several sets of variables in the one kernel namespace, one loaded at a time.
"""

import ast as _ast
import builtins as _builtins
import dataclasses as _dataclasses
import inspect as _inspect
import io as _io
import itertools as _itertools
import json as _json
import os as _os
import re as _re
import reprlib as _reprlib
import sys as _sys
import types as _types

_SKIP_NAMES = {"In", "Out", "exit", "quit", "get_ipython", "open", "print"}
_ARRAY_MODULES = (
    "numpy",
    "pandas",
    "torch",
    "jax",
    "jaxlib",
    "tensorflow",
    "polars",
    "xarray",
    "cupy",
    "scipy",
)
_BUILTIN_SIZED = (str, bytes, bytearray, list, tuple, dict, set, frozenset)
_SCALARS = (bool, int, float, complex, type(None))

_short = _reprlib.Repr()
_short.maxstring = 60
_short.maxother = 60
_short.maxlist = _short.maxtuple = _short.maxset = _short.maxfrozenset = 4
_short.maxdict = 3
_short.maxlevel = 2


def _shell():
    # Imported here, not used as a builtin: IPython only injects `get_ipython` into builtins while a
    # cell runs on the main shell, so it is missing for calls that arrive on a subshell.
    from IPython import get_ipython

    return get_ipython()


def _namespace(of=None):
    """The variables of the notebook (None), of an arm (its key), or the dict that was given."""
    if isinstance(of, dict):
        return of
    if of == _loaded:  # also None == None: no arm is loaded, the kernel namespace is the notebook's
        return _shell().user_ns
    return _parked if of is None else _arms[of]


def _module_root(value):
    return (type(value).__module__ or "").split(".")[0]


def _is_array_like(value):
    return _module_root(value) in _ARRAY_MODULES


def _is_lazy(value):
    return type(value).__name__ in ("LazyFrame", "LazyGroupBy") or _module_root(value) in (
        "dask",
        "ibis",
        "duckdb",
    )


def _visible(name, value):
    if name.startswith("_") or name in _SKIP_NAMES:
        return False
    return not isinstance(value, _types.ModuleType)


def _shape(value):
    """A short size string, or None. Only asks types that answer without doing work."""
    try:
        if isinstance(value, _BUILTIN_SIZED):
            return str(len(value))
        if _is_array_like(value) and not _is_lazy(value):
            shape = getattr(value, "shape", None)
            if shape is not None:
                return " x ".join(str(int(n)) for n in tuple(shape)) or "scalar"
    except Exception:
        return None
    return None


def _dtype(value):
    try:
        dtype = getattr(value, "dtype", None)
        return None if dtype is None else str(dtype)
    except Exception:
        return None


def _columns(value, limit):
    """[(name, dtype)] for a pandas or polars frame, read from metadata only."""
    try:
        if _module_root(value) == "pandas" and type(value).__name__ == "DataFrame":
            pairs = list(value.dtypes.items())
        elif _module_root(value) == "polars" and type(value).__name__ in ("DataFrame", "LazyFrame"):
            schema = value.collect_schema() if hasattr(value, "collect_schema") else value.schema
            pairs = list(schema.items())
        else:
            return None, 0
        return [(str(name), str(dtype)) for name, dtype in pairs[:limit]], len(pairs)
    except Exception:
        return None, 0


def _kind(value):
    if isinstance(value, type):
        return "class"
    if callable(value) and isinstance(
        value, (_types.FunctionType, _types.BuiltinFunctionType, _types.MethodType)
    ):
        return "function"
    return "value"


def _signature(value):
    try:
        return str(_inspect.signature(value))
    except Exception:
        return "(...)"


def _summary(value):
    """One short line about a value, built without calling repr() on unknown types."""
    try:
        if isinstance(value, (*_SCALARS, *_BUILTIN_SIZED)):
            return _short.repr(value)
        kind = _kind(value)
        if kind == "function":
            return "def " + getattr(value, "__name__", "?") + _signature(value)
        if kind == "class":
            return "class " + value.__name__
        columns, total = _columns(value, 8)
        if columns is not None:
            listed = ", ".join(name + ": " + dtype for name, dtype in columns)
            return (
                "columns " + listed + (f" ... +{total - len(columns)} more" if total > len(columns) else "")
            )
        if _is_array_like(value):
            parts = [part for part in (_dtype(value), str(getattr(value, "device", "")) or None) if part]
            return " ".join(parts)
    except Exception:
        return ""
    return ""


def _describe(name, value):
    return {
        "name": name,
        "kind": _kind(value),
        "type": type(value).__name__,
        "module": _module_root(value),
        "shape": _shape(value),
        "summary": _summary(value),
    }


def _snapshot(namespace):
    for _ in range(3):  # user code may be changing the namespace on another thread
        try:
            return list(namespace.items())
        except RuntimeError:
            continue
    return []


def variables(namespace=None):
    """Every user variable, one summary each, plus the names of imported modules."""
    items = _snapshot(_namespace(namespace))
    listed = sorted(
        (_describe(name, value) for name, value in items if _visible(name, value)), key=lambda v: v["name"]
    )
    modules = sorted(
        name
        for name, value in items
        if isinstance(value, _types.ModuleType) and not name.startswith("_") and name not in _SKIP_NAMES
    )
    return _json.dumps({"variables": listed, "modules": modules})


def fingerprints(namespace=None):
    """{name: identity} to detect changes. A rebound name gets a new identity; in-place mutation does not."""
    items = _snapshot(_namespace(namespace))
    prints = {
        name: f"{type(value).__name__}:{id(value)}:{_shape(value)}"
        for name, value in items
        if _visible(name, value)
    }
    return _json.dumps(prints)


def _number(value):
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else str(number)
    except Exception:
        return None


def _cell(value):
    """A JSON-safe table cell."""
    if isinstance(value, (bool, int, type(None))):
        return value
    if isinstance(value, float):
        return _number(value)
    if isinstance(value, str):
        return value if len(value) <= 80 else value[:77] + "..."
    try:
        return _short.repr(value) if isinstance(value, _BUILTIN_SIZED) else str(value)[:80]
    except Exception:
        return "?"


def _frame_detail(value, rows):
    columns, total = _columns(value, 60)
    detail = {"columns": [{"name": name, "dtype": dtype} for name, dtype in columns], "column_count": total}
    if _is_lazy(value):
        detail["note"] = "lazy frame: schema only, nothing was collected"
        return detail
    head = value.head(rows)
    if _module_root(value) == "pandas":
        detail["index_name"] = None if head.index.name is None else str(head.index.name)
        detail["sample"] = {
            "index": [_cell(i) for i in head.index.tolist()],
            "rows": [[_cell(v) for v in row] for row in head.iloc[:, :60].values.tolist()],
        }
    else:
        detail["sample"] = {
            "index": list(range(len(head))),
            "rows": [[_cell(v) for v in row] for row in head.rows()],
        }
    return detail


def _array_stats(value):
    """The dtype, and min, max and mean when the values are numbers and few enough for that to be quick."""
    stats = {"dtype": _dtype(value)}
    try:
        count = 1
        for length in value.shape:  # not `size`: on a torch tensor that is a method that returns the shape
            count *= int(length)
        kind = str(stats["dtype"]).rsplit(".", 1)[-1]  # torch writes "torch.float32"
        if 0 < count <= 1_000_000 and kind.startswith(("int", "float", "uint")):
            stats["min"], stats["max"], stats["mean"] = (
                _number(value.min()),
                _number(value.max()),
                _number(value.float().mean() if _module_root(value) == "torch" else value.mean()),
            )
        elif count > 1_000_000:
            stats["note"] = "more than 1,000,000 elements: statistics skipped"
    except Exception as error:
        stats["note"] = "no statistics: " + type(error).__name__
    return stats


def _array_detail(value, items):
    detail = _array_stats(value)
    try:
        flat = value.reshape(-1)[:items]
        detail["first"] = [_cell(v) for v in flat.tolist()]
    except Exception as error:
        detail["note"] = "could not sample: " + type(error).__name__
    return detail


def inspect(name, rows=5, namespace=None):
    """Details of one variable: schema and sample for frames, statistics for arrays, source for functions."""
    namespace = _namespace(namespace)
    if name not in namespace:
        return _json.dumps({"error": f"no variable named {name!r}"})
    value = namespace[name]
    detail = _describe(name, value)
    try:
        columns, _ = _columns(value, 1)
        kind = detail["kind"]
        if columns is not None:
            detail.update(_frame_detail(value, rows))
        elif _is_array_like(value) and detail["shape"] is not None:
            detail.update(_array_detail(value, max(rows, 1) * 4))
        elif kind in ("function", "class"):
            detail["doc"] = (_inspect.getdoc(value) or "").split("\n\n")[0][:400]
            try:
                source = _inspect.getsource(value).splitlines()
                detail["source"] = "\n".join(source[:60]) + (
                    f"\n# ... {len(source) - 60} more lines" if len(source) > 60 else ""
                )
            except Exception:
                detail["signature"] = _signature(value)
        elif isinstance(value, dict):
            keys = list(value)[:30]
            detail["keys"] = [{"key": _cell(key), "type": type(value[key]).__name__} for key in keys]
        elif isinstance(value, (list, tuple, set, frozenset)):
            detail["first"] = [_short.repr(item) for item in list(value)[: max(rows, 1) * 2]]
        elif isinstance(value, str):
            detail["text"] = value[:2000]
        elif isinstance(value, (bytes, bytearray)):
            detail["text"] = _short.repr(value)
        elif not isinstance(value, _SCALARS):
            detail["attributes"] = [attr for attr in dir(value) if not attr.startswith("_")][:40]
            detail["doc"] = (_inspect.getdoc(type(value)) or "").split("\n\n")[0][:300]
    except Exception as error:
        detail["note"] = f"inspection stopped: {type(error).__name__}: {str(error)[:200]}"
    return _json.dumps(detail)


# ---------------------------------------------------------------- view
#
# One page of a variable as plain data, for the Variables pane: the server draws it (see
# quire.kernel.variable_view). Only a page of rows and a window of columns is read from the object, and
# a sort orders one column, not the frame: a large frame costs little. Every value and every name is
# cut to a fixed length.

_VIEW_COLUMNS = 40  # columns of cells sent with one page: more than a wide pane shows
_SORT_NAMES = 200  # column names sent for the "sort by" control
_NAME_LENGTH = 80  # characters of a column name or a dtype that are sent: a frame is sorted by that part


def _pages(total, page, size):
    """(page, pages, start, stop): the page asked for, moved into range, and the items it holds."""
    pages = max(1, -(-total // size))
    page = min(max(int(page), 0), pages - 1)
    return page, pages, page * size, min(total, (page + 1) * size)


def _is_series(value):
    return _module_root(value) == "pandas" and type(value).__name__ == "Series"


def _sorted_rows(frame, position, descending, start, stop):
    """The positions of the rows of one page when the frame is ordered by one of its columns."""
    if _module_root(frame) == "pandas":
        keys = frame.iloc[:, position].reset_index(drop=True)
        return keys.sort_values(ascending=not descending, kind="stable").index[start:stop].tolist()
    order = frame.to_series(position).arg_sort(descending=bool(descending))
    return order.slice(start, stop - start).to_list()


def _frame_view(value, page, size, offset, sort, descending):
    """A page of a pandas or polars frame. A pandas Series is shown as a frame of one column."""
    frame = value.to_frame() if _is_series(value) else value  # no copy: a column over the same values
    rows = int(frame.shape[0])
    offset = max(int(offset), 0)
    pairs, total = _columns(frame, max(_SORT_NAMES, offset + _VIEW_COLUMNS))
    pairs = [(name[:_NAME_LENGTH], dtype[:_NAME_LENGTH]) for name, dtype in pairs]
    names = [name for name, _ in pairs]
    offset = min(offset, max(total - 1, 0))
    window = pairs[offset : offset + _VIEW_COLUMNS]
    page, pages, start, stop = _pages(rows, page, size)
    shown = {
        "view": "frame",
        "rows": rows,
        "column_count": total,
        "page": page,
        "pages": pages,
        "first": start,
        "offset": offset,
        "columns": [{"name": name, "dtype": dtype} for name, dtype in window],
        "sortable": names[:_SORT_NAMES],
        "sort": None,
        "descending": bool(descending),
    }
    order = None  # the row positions of the page, when the frame is sorted
    if sort is not None and rows:
        try:
            order = _sorted_rows(frame, names.index(sort), descending, start, stop)
            shown["sort"] = sort
        except Exception as error:  # no such column, or values that cannot be ordered
            shown["note"] = f"not sorted by {sort}: {type(error).__name__}"
    if _module_root(frame) == "pandas":
        part = frame.iloc[slice(start, stop) if order is None else order, offset : offset + len(window)]
        named = ", ".join(str(name) for name in frame.index.names if name is not None)
        shown["index_name"] = named[:_NAME_LENGTH] or None
        shown["index"] = [_cell(label) for label in part.index.tolist()]
        columns = [part.iloc[:, position].tolist() for position in range(len(window))]
    else:
        part = frame.slice(start, stop - start) if order is None else frame[order]
        shown["index_name"] = None
        shown["index"] = list(range(start, stop)) if order is None else order
        columns = [part.to_series(offset + position).to_list() for position in range(len(window))]
    shown["cells"] = [[_cell(column[row]) for column in columns] for row in range(len(shown["index"]))]
    return shown


def _listed(part):
    """The values as (nested) lists: numpy and torch say tolist(), polars says to_list()."""
    return part.tolist() if hasattr(part, "tolist") else part.to_list()


def _array_view(value, page, size, offset):
    """A corner of an array or a tensor: rows and columns of its last two axes, at the start of the others."""
    shape = [int(length) for length in value.shape]
    rows = shape[-2] if len(shape) > 1 else shape[0] if shape else 1
    total = shape[-1] if len(shape) > 1 else 1
    page, pages, start, stop = _pages(rows, page, size)
    offset = min(max(int(offset), 0), max(total - 1, 0))
    end = min(total, offset + _VIEW_COLUMNS)
    shown = _array_stats(value)
    shown.update(view="array", rows=rows, column_count=total, page=page, pages=pages, first=start)
    shown.update(offset=offset, index_name=None, index=list(range(start, stop)))
    shown.update(sortable=[], sort=None, descending=False)
    if len(shape) > 1:
        lead = (0,) * (len(shape) - 2)
        values = _listed(value[(*lead, slice(start, stop), slice(offset, end))])
        shown["columns"] = [{"name": str(position), "dtype": None} for position in range(offset, end)]
        if lead:
            shown["slice"] = "[" + ", ".join(["0"] * len(lead) + [":", ":"]) + "]"
    else:
        values = [[item] for item in _listed(value[start:stop])] if shape else [[_listed(value)]]
        shown["columns"] = [{"name": "", "dtype": None}]
    shown["cells"] = [[_cell(item) for item in row] for row in values]
    return shown


def _items_view(value, page, size):
    """A page of the items of a dict, list, tuple or set: key or position, type, and a short value."""
    page, pages, start, stop = _pages(len(value), page, size)
    if isinstance(value, dict):
        pairs = _itertools.islice(value.items(), start, stop)
    elif isinstance(value, (list, tuple)):
        pairs = enumerate(value[start:stop], start)
    else:
        pairs = enumerate(_itertools.islice(value, start, stop), start)
    items = [{"key": _cell(key), "type": type(item).__name__, "value": _summary(item)} for key, item in pairs]
    return {
        "view": "items",
        "rows": len(value),
        "page": page,
        "pages": pages,
        "first": start,
        "keyed": isinstance(value, dict),
        "items": items,
    }


def view(name, page=0, size=50, offset=0, sort=None, descending=False, namespace=None):
    """One page of a variable, as data to draw: rows of a frame, a corner of an array, items of a container.

    `offset` is the first column sent and `sort` names the column a frame is ordered by. Any other
    variable comes back as `inspect()` describes it.
    """
    namespace = _namespace(namespace)
    if name not in namespace:
        return _json.dumps({"error": f"no variable named {name!r}"})
    value = namespace[name]
    shown = _describe(name, value)
    try:
        if _is_series(value) or (_columns(value, 1)[0] is not None and not _is_lazy(value)):
            shown.update(_frame_view(value, page, size, offset, sort, descending))
        elif _is_array_like(value) and shown["shape"] is not None:
            shown.update(_array_view(value, page, size, offset))
        elif isinstance(value, (dict, list, tuple, set, frozenset)):
            shown.update(_items_view(value, page, size))
        else:
            return inspect(name, namespace=namespace)
    except Exception as error:
        shown["note"] = f"the view stopped: {type(error).__name__}: {str(error)[:200]}"
    return _json.dumps(shown)


def scratch(code):
    """Runs code against a COPY of the kernel namespace, so names it binds do not leak into the notebook.

    Objects are shared, not copied: code that mutates one in place still changes the user's object.
    A trailing expression is displayed, as in a cell. When the request names an arm, the kernel
    namespace holds that arm's variables while this runs.
    """
    namespace = dict(_shell().user_ns)
    tree = _ast.parse(code, "<scratch>", "exec")
    last = tree.body.pop() if tree.body and isinstance(tree.body[-1], _ast.Expr) else None
    exec(compile(tree, "<scratch>", "exec"), namespace)
    if last is not None:
        value = eval(compile(_ast.Expression(last.value), "<scratch>", "eval"), namespace)
        if value is not None:
            from IPython.display import display

            display(value)


# ---------------------------------------------------------------- arms
#
# An arm is a second set of variables for the same notebook: a copy of the notebook's variables, taken
# when the arm starts. A request that names an arm in its metadata runs with the arm's variables in the
# kernel namespace: `_before_cell` parks the notebook's variables and puts the arm's in, `_after_cell`
# does the reverse. The namespace dict itself is never replaced, only its contents, so functions defined
# earlier read the arm's variables while it runs, and IPython keeps its own references.
#
# Not isolated: names IPython owns (history, `_`, `In`, `Out`) and dunder names stay in the namespace
# for every arm, and objects are shared (an arm that changes one in place changes it for the notebook).

ARM_KEY = "quire_arm"  # in the metadata of an execute request: the arm whose variables it runs with
_KEPT = _re.compile(r"__\w+__|_+|_i+|_i?\d+|_ih|_oh|_dh|In|Out|get_ipython|exit|quit|open|print")

_arms = {}  # arm key -> its variables, while they are not in the kernel namespace
_bases = {}  # arm key -> the notebook's variables when the arm started
_loaded = None  # the arm whose variables are in the kernel namespace now
_parked = None  # the notebook's variables, while an arm's are in the kernel namespace


def _own(namespace):
    """The variables that belong to one set: everything except the names every set shares."""
    return {name: value for name, value in _snapshot(namespace) if _KEPT.fullmatch(name) is None}


def _put(variables):
    """Makes `variables` the contents of the kernel namespace, next to the shared names."""
    live = _shell().user_ns
    for name in _own(live):
        del live[name]
    live.update(variables)


def _restore():
    """Puts the notebook's variables back. Safe to call again when an interrupt cut it short."""
    global _loaded, _parked
    if _loaded is not None:
        if _loaded in _arms:
            _arms[_loaded] = _own(_shell().user_ns)
        _loaded = None
    _put(_parked)
    _parked = None


def _before_cell(*_):
    global _loaded, _parked
    if _parked is not None:  # the last restore did not finish
        _restore()
    metadata = _shell().get_parent().get("metadata", {})
    if _rich is not None and isinstance(metadata.get(COLUMNS_KEY), int):
        _rich.resize(metadata[COLUMNS_KEY])
    arm = metadata.get(ARM_KEY)
    if arm is None:
        return
    _parked = _own(_shell().user_ns)  # from here on `_restore` can undo whatever follows
    _put(_arms.get(arm, {}))  # an arm that is gone runs on nothing, never on the notebook's variables
    _loaded = arm


def _after_cell(*_):
    if _parked is not None:
        _restore()


def install():
    """Call once per kernel: every later request that names an arm runs with that arm's variables."""
    events = _shell().events
    events.register("pre_run_cell", _before_cell)
    events.register("post_run_cell", _after_cell)


def fork(arms):
    """Starts arms: each gets its own copy of the notebook's variables as they are now."""
    base = _own(_namespace())
    for arm in arms:
        _arms[arm] = dict(base)
        _bases[arm] = base
    return _json.dumps(sorted(_arms))


def adopt(arm):
    """Applies what an arm changed since it started to the notebook's variables, as they are now.

    Names the arm bound or rebound are set, names it deleted are removed. `overwritten` lists those
    the notebook had also changed in the meantime: the arm's value wins.
    """
    own, base, notebook = _arms[arm], _bases[arm], _namespace()
    bound = sorted(name for name, value in own.items() if name not in base or base[name] is not value)
    removed = sorted(name for name in base if name not in own)
    missing = object()
    overwritten = [
        name for name in bound + removed if notebook.get(name, missing) is not base.get(name, missing)
    ]
    for name in bound:
        notebook[name] = own[name]
    for name in removed:
        notebook.pop(name, None)
    return _json.dumps({"bound": bound, "removed": removed, "overwritten": sorted(overwritten)})


def drop(arms):
    """Forgets arms and their variables."""
    for arm in arms:
        _arms.pop(arm, None)
        _bases.pop(arm, None)
    return _json.dumps(sorted(_arms))


# ---------------------------------------------------------------- rich output
#
# The result of a cell, the notebook's own `print`, logging and tracebacks are drawn by the `rich` package.
# The text carries ANSI colour codes in the 16 standard colours: the page draws them in the theme's
# colours, and a saved notebook reads the same in any Jupyter front end. The messages keep their kinds:
# a result is still an `execute_result`, an error still an `error` with its name and value.
#
# `rich` comes from the notebook's environment. When that has none, Quire lends its own copy (`_Lent`).

COLUMNS_KEY = "quire_columns"  # in the metadata of an execute request: the characters that fit on a line
_PLAIN_ABOVE = 20_000  # a result with more characters than this stays as IPython wrote it
_TALL = 30  # lines above which rich's layout is used only if Python's text is not much shorter
_LAID_OUT = (dict, list, tuple, set, frozenset)  # exactly these types: a subclass may have its own repr
_CONTROL = _re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")  # not tab or newline; rich would drop or split these

_rich = None  # the consoles, once rich output is on
_warned = False


class _Lent:
    """Finds `rich` and the packages it needs in the folders of Quire's own copies.

    It is the last finder, so a package of the notebook's environment always wins, and it knows only
    these names: nothing else of Quire's environment becomes importable in the kernel.
    """

    def __init__(self, folders):
        self.folders = folders  # top-level package name -> the folder that holds the package

    def find_spec(self, name, path=None, target=None):
        if path is not None or name not in self.folders:
            return None  # a submodule is found through its package
        from importlib.machinery import PathFinder

        return PathFinder.find_spec(name, [self.folders[name]])


def _console(**options):
    from rich.console import Console

    # A terminal, not a notebook: rich then writes ANSI text to the stream. As a notebook it would send
    # HTML with colours of its own, which no theme can change.
    return Console(
        force_terminal=True,
        force_jupyter=False,
        force_interactive=False,
        color_system="standard",
        markup=False,  # "[INFO] ready" is text, not a style tag
        emoji=False,
        legacy_windows=False,
        **options,
    )


class _Consoles:
    def __init__(self, columns):
        self.columns = columns
        self.out = _console(width=columns)
        self.err = _console(width=columns, stderr=True)

    def resize(self, columns):
        self.columns = self.out.width = self.err.width = columns


def _plain_instead(error):
    """Rich could not draw something: the text is shown as it was, and the first time a line says so."""
    global _warned
    if not _warned:
        _warned = True
        note = f"Quire: rich could not draw this output ({type(error).__name__}: {error}). It is plain text."
        _builtins.print(note, file=_sys.stderr)


def _laid_out(value, plain):
    """A container as rich lays it out: one item on a line where the whole does not fit the page.

    None when that is much taller than the text Python writes (`plain`): rich gives every number of a long
    list a line of its own.
    """
    from rich.pretty import Pretty

    console = _rich.out
    with console.capture() as capture:
        console.print(Pretty(value))
    text = capture.get().rstrip("\n")
    lines = text.count("\n") + 1
    return None if lines > _TALL and lines > 3 * (plain.count("\n") + 1) else text


def _result_text(value, plain):
    """The text of a cell's result: laid out and coloured by rich."""
    if len(plain) > _PLAIN_ABOVE:
        return plain
    from rich.highlighter import ReprHighlighter
    from rich.text import Text

    by_rich = type(value) in _LAID_OUT or (_dataclasses.is_dataclass(value) and not isinstance(value, type))
    if by_rich or hasattr(type(value), "__rich_repr__"):
        text = _laid_out(value, plain)
        if text is not None:
            return text
    console = _rich.out
    with console.capture() as capture:  # IPython's own text (it knows `_repr_pretty_`), with colours only
        console.print(ReprHighlighter()(Text(plain)), soft_wrap=True)
    return capture.get().rstrip("\n")


def _draw_results(shell):
    hook = shell.displayhook
    plain_format = hook.compute_format_data

    def compute_format_data(result):
        data, metadata = plain_format(result)
        text = data.get("text/plain")
        if isinstance(text, str):
            try:
                data["text/plain"] = _result_text(result, text)
            except Exception as error:  # a formatter must never cost the user their result
                _plain_instead(error)
        return data, metadata

    hook.compute_format_data = compute_format_data


def _printed(value):
    """What rich prints for one argument of `print`. None: its text has control characters."""
    kind = type(value)
    if hasattr(kind, "__rich_console__") or hasattr(kind, "__rich__"):
        return value
    text = value if isinstance(value, str) else str(value)
    return None if _CONTROL.search(text) else text


def _print(*objects, sep=" ", end="\n", file=None, flush=False):
    """`print` for the notebook's own code: the same text, with colours on numbers, strings and paths, and
    a container that is printed alone laid out to the width of the page. A call that names a file, or
    whose text has control characters (a `\\r` progress line, colour codes), goes to Python's `print`
    untouched. Imported modules keep Python's `print`."""
    plain = file is not None or _CONTROL.search(sep) is not None or _CONTROL.search(end) is not None
    try:
        if not plain and len(objects) == 1 and type(objects[0]) in _LAID_OUT:
            # Alone, a container is laid out. Beside other arguments it is text, on the line where Python
            # puts it: rich gives what it lays out lines of its own.
            text = _laid_out(objects[0], str(objects[0]))
            if text is not None:
                return _builtins.print(text, end=end, flush=flush)
        parts = None if plain else [_printed(value) for value in objects]
        if parts is not None and all(part is not None for part in parts):
            _rich.out.print(*parts, sep=sep, end=end, soft_wrap=True)
            if flush:
                _sys.stdout.flush()
            return None
    except Exception as error:
        _plain_instead(error)
    return _builtins.print(*objects, sep=sep, end=end, file=file, flush=flush)


def _cell_label(filename):
    """ "In[3]" for the code of the cell that ran third. None: a real file."""
    number = getattr(_shell().compile, "_filename_map", {}).get(filename)
    return None if number is None else f"In[{number}]"


def _draw_logging():
    import logging

    from rich.logging import RichHandler

    class Handler(RichHandler):
        def render(self, *, record, traceback, message_renderable):
            label = _cell_label(record.pathname)
            if label is not None:  # the file name of a cell is a random number: name the cell
                record = logging.makeLogRecord(record.__dict__)  # a copy: other handlers keep the path
                record.pathname = label
            return super().render(record=record, traceback=traceback, message_renderable=message_renderable)

    def handler(level):
        return Handler(
            level=level,
            console=_rich.err,
            markup=False,
            rich_tracebacks=True,
            enable_link_path=False,
            log_time_format="[%X]",
        )

    plain_config = logging.basicConfig

    def basicConfig(**kwargs):
        # Only a call that leaves the place and the format open gets rich: the rest is the user's choice.
        if not kwargs.keys() & {"handlers", "stream", "filename", "format", "datefmt", "style"}:
            kwargs.update(handlers=[handler(logging.NOTSET)], format="%(message)s")
        plain_config(**kwargs)

    basicConfig.__doc__ = plain_config.__doc__
    logging.basicConfig = basicConfig
    logging.lastResort = handler(logging.WARNING)  # warnings of a program that set up no logging


def _traceback_lines(etype, evalue):
    import ipykernel
    import IPython
    from rich.traceback import Traceback

    shell_folders = tuple(_os.path.dirname(module.__file__) for module in (IPython, ipykernel))
    tb = evalue.__traceback__
    while tb is not None and tb.tb_frame.f_code.co_filename.startswith(shell_folders):
        tb = tb.tb_next  # the frames of the shell that ran the cell say nothing about the cell
    text = _io.StringIO()
    console = _console(file=text, width=max(_rich.columns - 4, 40))  # the page puts an error in a padded box
    console.print(Traceback.from_exception(etype, evalue, tb, width=console.width, word_wrap=True))
    return text.getvalue().rstrip("\n").split("\n")


def _draw_tracebacks(shell):
    plain_show = shell._showtraceback

    def _showtraceback(etype, evalue, stb):
        if isinstance(evalue, BaseException):
            try:
                stb = _traceback_lines(etype, evalue)
            except Exception as error:
                _plain_instead(error)
        plain_show(etype, evalue, stb)  # still an `error` message, with the name and the value

    shell._showtraceback = _showtraceback


def rich_output(lend, columns):
    """Turns rich output on, once per kernel. `lend` maps a package name to the folder of Quire's copy.

    Returns JSON: where `rich` came from ("environment" with its version, or "quire"), or the error that
    keeps the kernel on plain output.
    """
    global _rich
    import importlib.util

    answer = {"origin": "environment"}
    if importlib.util.find_spec("rich") is None:
        _sys.meta_path.append(_Lent(lend))
        answer = {"origin": "quire"}
    try:
        # Everything rich output needs is imported here, so a copy that cannot run in this Python fails
        # now, with a reason, and not in the middle of the user's work.
        import rich.highlighter
        import rich.logging
        import rich.pretty
        import rich.traceback  # noqa: F401

        consoles = _Consoles(columns)
    except Exception as error:
        return _json.dumps({"error": f"{type(error).__name__}: {error}"})
    if answer["origin"] == "environment":
        from importlib.metadata import version

        answer["version"] = version("rich")
    _rich = consoles
    shell = _shell()
    _draw_results(shell)
    _draw_logging()
    _draw_tracebacks(shell)
    shell.user_ns["print"] = _print
    return _json.dumps(answer)

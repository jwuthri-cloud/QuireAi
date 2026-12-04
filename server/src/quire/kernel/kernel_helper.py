"""Variable inspection and arm variables, running INSIDE the user's kernel.

This file is sent to the kernel as source text, so it must stay self-contained: the standard library
and IPython (always present in an ipykernel kernel), no imports from Quire.

Inspection must be safe on any object: it never calls `repr()` or `len()` on types it does not know (a
lazy frame or a remote handle could run a query), and it never raises. Its functions return a JSON string.

Arms (see the end of the file): several sets of variables in the one kernel namespace, one loaded at a time.
"""

import ast as _ast
import inspect as _inspect
import json as _json
import re as _re
import reprlib as _reprlib
import types as _types

_SKIP_NAMES = {"In", "Out", "exit", "quit", "get_ipython", "open"}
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


def _array_detail(value, items):
    detail = {"dtype": _dtype(value)}
    size = getattr(value, "size", None)
    size = size() if callable(size) else size
    try:
        if (
            size is not None
            and 0 < int(size) <= 1_000_000
            and str(detail["dtype"]).startswith(("int", "float", "uint"))
        ):
            detail["min"], detail["max"], detail["mean"] = (
                _number(value.min()),
                _number(value.max()),
                _number(value.float().mean() if _module_root(value) == "torch" else value.mean()),
            )
        elif size is not None and int(size) > 1_000_000:
            detail["note"] = "more than 1,000,000 elements: statistics skipped"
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
_KEPT = _re.compile(r"__\w+__|_+|_i+|_i?\d+|_ih|_oh|_dh|In|Out|get_ipython|exit|quit|open")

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
    arm = _shell().get_parent().get("metadata", {}).get(ARM_KEY)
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

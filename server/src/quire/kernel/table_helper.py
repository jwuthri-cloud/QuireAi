"""The frame viewer's work on a pandas or polars frame, running INSIDE the user's kernel.

Like kernel_helper, which calls it, this file is sent to the kernel as source text: standard library
only. pandas or polars is imported only for a frame of that library, so the kernel has it.

Column names and filter values arrive as data (JSON, decoded by kernel_helper), never as code. The work
is done with the library's own column operations on the user's frame, which is never changed or copied
whole: a filter makes one mask of booleans, a sort orders one column, and one page of rows leaves.

Each request has a time limit. It is checked between steps (one condition, one column of the search, one
part of a summary): when the time is out, the request stops and says why.

The rules for each condition match the code that the page offers to copy (web/src/variables/code.ts):
the rows the viewer shows are the rows that code selects.
"""

import math as _math
import operator as _operator
import re as _re
import time as _time
import warnings as _warnings
from datetime import date as _date
from datetime import datetime as _datetime

_WINDOW = 40  # columns of cells sent with one page: more than the full-size view shows
_SCHEMA = 500  # columns described for the filter, sort and summary controls
_NAME_LENGTH = 200  # characters of a column name or a dtype that are sent: columns are found by that part
_TEXT_LENGTH = 200  # characters of a cell
_CODE_LENGTH = 1000  # characters of a column label written as code
_TOP = 10  # most frequent values in a summary
_BINS = 20  # bars of a histogram
_SAFE_INTEGER = 2**53  # a larger integer is sent as text: a JavaScript number would round it
_NUMBER = _re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")  # also a Python literal, for the code
_INTEGER = _re.compile(r"[+-]?\d+")

# The conditions each kind of column offers. "text" also covers categories; "other" is anything else
# (lists, durations, objects of the user's own classes).
OPERATIONS = {
    "text": ("contains", "starts_with", "eq", "ne", "missing", "present"),
    "number": ("eq", "ne", "lt", "le", "gt", "ge", "between", "missing", "present"),
    "date": ("eq", "ne", "lt", "le", "gt", "ge", "between", "missing", "present"),
    "bool": ("eq", "ne", "missing", "present"),
    "other": ("missing", "present"),
}
_COMPARE = {
    "eq": _operator.eq,
    "ne": _operator.ne,
    "lt": _operator.lt,
    "le": _operator.le,
    "gt": _operator.gt,
    "ge": _operator.ge,
}


class Problem(Exception):
    """The request cannot be done as asked. The message says why, in words for the user."""


class _Clock:
    """The time a request may take."""

    def __init__(self, seconds):
        self.seconds = float(seconds)
        self.end = _time.monotonic() + self.seconds

    @property
    def out(self):
        return _time.monotonic() > self.end

    def check(self, what, where=""):
        if self.out:
            raise Problem(f"{what} took more than {self.seconds:g} seconds and was stopped{where}.")


def _library(value):
    return (type(value).__module__ or "").split(".")[0]


def _cut(text, length):
    return text if len(text) <= length else text[: length - 1] + "…"


def _cell(value):
    """A JSON-safe cell: a number, a boolean, None or a short text."""
    if value is None or isinstance(value, bool):
        return value
    if (
        _library(value) == "numpy"
        and getattr(value, "dtype", None) is not None
        and value.dtype.kind in "biuf"
    ):
        value = value.item()  # a numpy number, from a summary
    if isinstance(value, int):
        return value if abs(value) < _SAFE_INTEGER else str(value)
    if isinstance(value, float):
        return value if _math.isfinite(value) else str(value)
    try:
        return _cut(value if isinstance(value, str) else str(value), _TEXT_LENGTH)
    except Exception:
        return "?"


def _code(label):
    """The column label as Python code, for the code the page copies. None: it has no short literal."""
    plain = (str, int, float, bool)
    if type(label) in plain or (type(label) is tuple and all(type(part) in plain for part in label)):
        text = repr(label)
        return text if len(text) <= _CODE_LENGTH else None
    return None


def _number(text):
    if not _NUMBER.fullmatch(text.strip()):
        raise Problem(f"{text!r} is not a number.")
    return int(text) if _INTEGER.fullmatch(text.strip()) else float(text)


def _flag(text):
    if text not in ("true", "false"):
        raise Problem(f"{text!r} is not true or false.")
    return text == "true"


def _iso(text, date_only):
    """Checks that a date is written the one way the page and the copied code agree on."""
    try:
        return _date.fromisoformat(text) if date_only else _datetime.fromisoformat(text)
    except ValueError:
        example = "2024-01-31" if date_only else "2024-01-31 or 2024-01-31 14:30"
        raise Problem(f"{text!r} is not a date: write it as {example}.") from None


# ---------------------------------------------------------------- pandas


def _pandas_kind(dtype):
    from pandas.api import types

    if types.is_bool_dtype(dtype):
        return "bool"
    if types.is_complex_dtype(dtype):
        return "other"
    if types.is_numeric_dtype(dtype):
        return "number"
    if types.is_datetime64_any_dtype(dtype):
        return "date"
    if str(dtype) == "category" or types.is_string_dtype(dtype) or types.is_object_dtype(dtype):
        return "text"
    return "other"


def _pandas_text(column):
    """The column as text, for `contains` and `starts_with`: values that are not text become text."""
    return column if str(column.dtype).startswith("str") else column.astype("string")


def _pandas_value(column, kind, text):
    if kind == "number":
        return _number(text)
    if kind == "bool":
        return _flag(text)
    if kind == "date":
        import pandas

        _iso(text, date_only=False)
        return pandas.Timestamp(text, tz=getattr(column.dt, "tz", None))
    return text


def _pandas_condition(column, kind, condition):
    op, value = condition["op"], condition["value"]
    if op == "missing":
        return column.isna()
    if op == "present":
        return column.notna()
    if op == "contains":
        return _pandas_text(column).str.contains(value, regex=False, na=False)
    if op == "starts_with":
        return _pandas_text(column).str.startswith(value, na=False)
    left = _pandas_value(column, kind, value)
    if op == "between":
        return column.between(left, _pandas_value(column, kind, condition["value2"]))
    return _COMPARE[op](column, left)


def _truth(mask):
    """A mask as numpy booleans, by position. A missing answer counts as False, as in `df[mask]`."""
    return mask.to_numpy(dtype=bool, na_value=False)


class _Pandas:
    def __init__(self, value):
        self.frame = value.to_frame() if type(value).__name__ == "Series" else value  # no copy of the values
        self.rows = int(self.frame.shape[0])
        self.count = int(self.frame.shape[1])

    def schema(self, limit):
        pairs = zip(self.frame.columns[:limit], self.frame.dtypes.iloc[:limit], strict=True)
        return [(label, str(dtype), _pandas_kind(dtype)) for label, dtype in pairs]

    def positions(self, conditions, search, clock):
        """The positions of the rows that pass every condition and the search. None: no filter."""
        import numpy

        if not conditions and not search:
            return None
        keep = numpy.ones(self.rows, dtype=bool)
        for condition in conditions:
            column = self.frame.iloc[:, condition["position"]]
            keep &= _truth(_pandas_condition(column, condition["kind"], condition))
            clock.check("The filter")
        if search:
            found = numpy.zeros(self.rows, dtype=bool)
            for position in range(self.count):
                text = self.frame.iloc[:, position].astype("string")
                found |= _truth(text.str.contains(search, case=False, regex=False, na=False))
                clock.check("The search", f" after {position + 1} of {self.count} columns")
            keep &= found
        return numpy.flatnonzero(keep)

    def order(self, positions, sort, descending, start, stop):
        """The positions of the rows of one page."""
        if sort is None:
            return slice(start, stop) if positions is None else positions[start:stop]
        keys = self.frame.iloc[:, sort]
        if positions is not None:
            keys = keys.iloc[positions]
        ordered = keys.reset_index(drop=True).sort_values(ascending=not descending, kind="stable")
        picked = ordered.index[start:stop].to_numpy()
        return picked if positions is None else positions[picked]

    def page(self, rows, offset, width):
        part = self.frame.iloc[rows, offset : offset + width]
        named = ", ".join(str(name) for name in self.frame.index.names if name is not None)
        index = [_cell(label) for label in part.index.tolist()]
        columns = [part.iloc[:, position].tolist() for position in range(width)]
        return _cut(named, _NAME_LENGTH) or None, index, columns

    def column(self, position, positions):
        column = self.frame.iloc[:, position]
        return column if positions is None else column.iloc[positions]

    def summary(self, column, kind):
        """The parts of a column's summary, in order: (what it is called, the function that adds it)."""
        import numpy

        def numbers():
            return column.dropna().to_numpy(dtype="float64")

        def statistics(into):
            present = column.dropna()
            if len(present):
                into.update(min=_cell(present.min()), max=_cell(present.max()), mean=_cell(present.mean()))
                q25, q50, q75 = present.quantile([0.25, 0.5, 0.75]).tolist()
                into.update(q25=_cell(q25), q50=_cell(q50), q75=_cell(q75))

        def histogram(into):
            values = numbers()
            values = values[numpy.isfinite(values)]
            if values.size:
                counts, edges = numpy.histogram(values, bins=_BINS if values.min() < values.max() else 1)
                into["histogram"] = _bars(counts.tolist(), edges.tolist())

        def dates(into):
            present = column.dropna()
            if len(present):
                into.update(min=_cell(present.min()), max=_cell(present.max()))

        def top(into):
            counted = column.value_counts(dropna=True)
            counted = counted[counted > 0].head(_TOP)  # a category may have no row
            into["top"] = [{"value": _cell(v), "count": int(n)} for v, n in counted.items()]

        parts = [
            ("the missing count", lambda into: into.update(missing=int(column.isna().sum()))),
            ("the distinct count", lambda into: into.update(distinct=int(column.nunique(dropna=True)))),
        ]
        if kind == "number":
            return [*parts, ("the statistics", statistics), ("the histogram", histogram)]
        if kind == "date":
            return [*parts, ("the first and last dates", dates)]
        return [*parts, ("the most frequent values", top)]


# ---------------------------------------------------------------- polars


def _polars_kind(dtype):
    import polars

    if dtype == polars.Boolean:
        return "bool"
    if dtype.is_numeric():
        return "number"
    if dtype == polars.Date or dtype == polars.Datetime:
        return "date"
    if dtype == polars.String or dtype == polars.Categorical or dtype == getattr(polars, "Enum", None):
        return "text"
    return "other"


def _polars_value(series, kind, text):
    import polars

    if kind == "number":
        return _number(text)
    if kind == "bool":
        return _flag(text)
    if kind == "date":
        if series.dtype == polars.Date:
            return _iso(text, date_only=True)
        moment = _iso(text, date_only=False)
        zone = getattr(series.dtype, "time_zone", None)
        if zone is not None and moment.tzinfo is None:
            from zoneinfo import ZoneInfo

            moment = moment.replace(tzinfo=ZoneInfo(zone))
        return moment
    return text


def _polars_condition(series, kind, condition):
    import polars

    op, value = condition["op"], condition["value"]
    if op == "missing":
        return series.is_null()
    if op == "present":
        return series.is_not_null()
    if op in ("contains", "starts_with"):
        text = series if series.dtype == polars.String else series.cast(polars.String)
        return text.str.contains(value, literal=True) if op == "contains" else text.str.starts_with(value)
    left = _polars_value(series, kind, value)
    if op == "between":
        return series.is_between(left, _polars_value(series, kind, condition["value2"]))
    return _COMPARE[op](series, left)


class _Polars:
    def __init__(self, value):
        self.frame = value
        self.rows = int(value.shape[0])
        self.count = int(value.shape[1])

    def schema(self, limit):
        pairs = list(self.frame.schema.items())[:limit]
        return [(name, str(dtype), _polars_kind(dtype)) for name, dtype in pairs]

    def positions(self, conditions, search, clock):
        if not conditions and not search:
            return None
        keep = None
        for condition in conditions:
            series = self.frame.to_series(condition["position"])
            mask = _polars_condition(series, condition["kind"], condition).fill_null(False)
            keep = mask if keep is None else keep & mask
            clock.check("The filter")
        if search:
            import polars

            lower = search.lower()
            found = None
            searched = [
                position for position, (_, _, kind) in enumerate(self.schema(None)) if kind != "other"
            ]
            for done, position in enumerate(searched, 1):
                text = self.frame.to_series(position).cast(polars.String).str.to_lowercase()
                mask = text.str.contains(lower, literal=True).fill_null(False)
                found = mask if found is None else found | mask
                clock.check("The search", f" after {done} of {len(searched)} columns")
            if found is None:
                found = polars.Series([False] * self.rows)
            keep = found if keep is None else keep & found
        return keep.arg_true()

    def order(self, positions, sort, descending, start, stop):
        if sort is None:
            return (
                list(range(start, stop))
                if positions is None
                else positions.slice(start, stop - start).to_list()
            )
        keys = self.frame.to_series(sort)
        if positions is not None:
            keys = keys.gather(positions)
        picked = keys.arg_sort(descending=bool(descending), nulls_last=True).slice(start, stop - start)
        return (picked if positions is None else positions.gather(picked)).to_list()

    def page(self, rows, offset, width):
        """(index name, row labels, values of each column) of the rows at these positions."""
        part = self.frame[rows]
        columns = [part.to_series(offset + position).to_list() for position in range(width)]
        return None, rows, columns  # a polars frame has no index: the label of a row is its position

    def column(self, position, positions):
        series = self.frame.to_series(position)
        return series if positions is None else series.gather(positions)

    def summary(self, series, kind):
        import polars

        def present():
            values = series.drop_nulls()
            return values.drop_nans() if values.dtype.is_float() else values

        def statistics(into):
            values = present()
            if len(values):
                into.update(min=_cell(values.min()), max=_cell(values.max()), mean=_cell(values.mean()))
                for key, share in (("q25", 0.25), ("q50", 0.5), ("q75", 0.75)):
                    into[key] = _cell(values.quantile(share, interpolation="linear"))

        def histogram(into):
            values = present().cast(polars.Float64)
            values = values.filter(values.is_finite())
            if not len(values):
                return
            low, high = values.min(), values.max()
            bins = _BINS if low < high else 1
            step = (high - low) / bins or 1.0
            places = ((values - low) / step).floor().cast(polars.Int64).clip(0, bins - 1)
            counts = [0] * bins
            for place, count in places.value_counts().iter_rows():
                counts[place] = int(count)
            into["histogram"] = _bars(counts, [low + step * at for at in range(bins)] + [high])

        def dates(into):
            values = series.drop_nulls()
            if len(values):
                into.update(min=_cell(values.min()), max=_cell(values.max()))

        def top(into):
            counted = series.drop_nulls().value_counts(sort=True).head(_TOP)
            into["top"] = [{"value": _cell(v), "count": int(n)} for v, n in counted.iter_rows()]

        parts = [
            ("the missing count", lambda into: into.update(missing=int(series.null_count()))),
            ("the distinct count", lambda into: into.update(distinct=int(series.drop_nulls().n_unique()))),
        ]
        if kind == "number":
            return [*parts, ("the statistics", statistics), ("the histogram", histogram)]
        if kind == "date":
            return [*parts, ("the first and last dates", dates)]
        return [*parts, ("the most frequent values", top)]


def _bars(counts, edges):
    return [
        {"low": _cell(float(edges[at])), "high": _cell(float(edges[at + 1])), "count": int(count)}
        for at, count in enumerate(counts)
    ]


# ---------------------------------------------------------------- requests


def _frame(value):
    if _library(value) == "polars":
        return _Polars(value)
    return _Pandas(value)


def _described(frame, count):
    """[(name, dtype, kind, code)] of the first `count` columns, names and dtypes cut to a fixed length."""
    return [
        (_cut(str(label), _NAME_LENGTH), _cut(dtype, _NAME_LENGTH), kind, _code(label))
        for label, dtype, kind in frame.schema(count)
    ]


def _columns(described):
    return [
        {"name": name, "dtype": dtype, "kind": kind, "code": code} for name, dtype, kind, code in described
    ]


def _find(schema, name):
    for position, (named, _, kind, _) in enumerate(schema):
        if named == name:
            return position, kind
    raise Problem(f"There is no column named {name!r} among the first {_SCHEMA} columns.")


def _conditions(schema, filters):
    """The filters of a request, checked against the columns: each gets its column's position and kind."""
    conditions = []
    for asked in filters:
        position, kind = _find(schema, asked["column"])
        if asked["op"] not in OPERATIONS[kind]:
            raise Problem(f"The column {asked['column']!r} ({kind}) has no condition {asked['op']!r}.")
        conditions.append({**asked, "position": position, "kind": kind})
    return conditions


def _pages(total, page, size):
    """(page, pages, start, stop): the page asked for, moved into range, and the rows it holds."""
    pages = max(1, -(-total // size))
    page = min(max(int(page), 0), pages - 1)
    return page, pages, page * size, min(total, (page + 1) * size)


def page(value, request):
    """One page of a pandas or polars frame (a pandas Series is a frame of one column), filtered by the
    request's conditions and search, ordered by one column, with a window of its columns."""
    clock = _Clock(request["seconds"])
    frame = _frame(value)
    offset = min(max(int(request["offset"]), 0), max(frame.count - 1, 0))
    described = _described(frame, max(_SCHEMA, offset + _WINDOW))
    schema, window = described[:_SCHEMA], described[offset : offset + _WINDOW]
    shown = {
        "view": "table",
        "library": _library(value),
        "series": type(value).__name__ == "Series",
        "rows": frame.rows,
        "column_count": frame.count,
        "offset": offset,
        "described": _columns(schema),
        "columns": _columns(window),
        "sort": None,
        "descending": bool(request["descending"]),
        "problem": None,
    }
    try:
        positions = frame.positions(_conditions(schema, request["filters"]), request["search"], clock)
        matched = frame.rows if positions is None else len(positions)
    except Problem as problem:
        positions, matched, shown["problem"] = None, 0, str(problem)
    except Exception as error:  # a value the column cannot be compared with, for example
        positions, matched = None, 0
        shown["problem"] = f"The filter failed: {type(error).__name__}: {str(error)[:200]}"
    page, pages, start, stop = _pages(matched, request["page"], request["size"])
    shown.update(matched=matched, page=page, pages=pages, first=start, index_name=None, index=[], cells=[])
    if not matched:
        return shown
    rows = None
    if request["sort"] is not None:
        try:
            sort, _ = _find(schema, request["sort"])
            rows = frame.order(positions, sort, request["descending"], start, stop)
            shown["sort"] = request["sort"]
        except Exception as error:  # no such column, or values that cannot be ordered
            shown["note"] = f"Not sorted by {request['sort']}: {type(error).__name__}: {str(error)[:200]}"
    if rows is None:
        rows = frame.order(positions, None, False, start, stop)
    shown["index_name"], shown["index"], columns = frame.page(rows, offset, len(window))
    shown["cells"] = [[_cell(column[row]) for column in columns] for row in range(len(shown["index"]))]
    return shown


def summary(value, request):
    """A summary of one column, on the rows that pass the request's filter: as many of its parts as the
    time limit allows. A part that fails or that the time did not allow is named in `note`."""
    clock = _Clock(request["seconds"])
    frame = _frame(value)
    schema = _described(frame, _SCHEMA)
    position, kind = _find(schema, request["column"])
    positions = frame.positions(_conditions(schema, request["filters"]), request["search"], clock)
    column = frame.column(position, positions)
    into = {
        "column": schema[position][0],
        "dtype": schema[position][1],
        "kind": kind,
        "rows": frame.rows if positions is None else len(positions),
        "missing": None,
        "distinct": None,
        "top": [],
        "histogram": [],
    }
    skipped, failed = [], []
    for name, add in frame.summary(column, kind):
        if clock.out:
            skipped.append(name)
            continue
        try:
            with _warnings.catch_warnings():  # numpy warns about the infinite values it summarises
                _warnings.simplefilter("ignore")
                add(into)
        except Exception as error:  # an unhashable value has no distinct count, for example
            failed.append(f"{name} failed ({type(error).__name__}: {str(error)[:120]})")
    notes = []
    if skipped:
        notes.append(f"Stopped after {clock.seconds:g} seconds: {_listed(skipped)} not computed.")
    notes.extend(sentence[0].upper() + sentence[1:] + "." for sentence in failed)
    into["note"] = " ".join(notes) or None
    return into


def _listed(names):
    if len(names) == 1:
        return names[0] + " was"
    return ", ".join(names[:-1]) + " and " + names[-1] + " were"

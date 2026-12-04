"""Stand-ins for pandas, polars, numpy and torch objects: the attributes the kernel helper reads, no more.

The test environment has none of these libraries, and the helper may not import them. The unit tests
load this file with `runpy`, and one test runs it inside a real kernel: standard library only.
"""

READ = [0]  # values handed out as Python lists so far: one page of a frame must read one page of it


def _handed(values):
    READ[0] += len(values)
    return list(values)


class Index:
    """pandas.Index: the labels of the rows."""

    def __init__(self, labels, names=(None,)):
        self.labels, self.names = list(labels), list(names)

    def __getitem__(self, rows):
        return Index(self.labels[rows], self.names)

    def tolist(self):
        return list(self.labels)


class Series:
    """pandas.Series."""

    __module__ = "pandas.core.series"

    def __init__(self, values, index=None, name=None, dtype="object"):
        self.held, self.name, self.dtype = list(values), name, dtype
        self.index = Index(range(len(self.held)) if index is None else index)

    @property
    def shape(self):
        return (len(self.held),)

    def tolist(self):
        return _handed(self.held)

    def reset_index(self, drop):
        assert drop
        return Series(self.held, None, self.name, self.dtype)

    def sort_values(self, ascending=True, kind="quicksort"):
        assert kind == "stable"
        order = sorted(range(len(self.held)), key=self.held.__getitem__, reverse=not ascending)
        labels = [self.index.labels[position] for position in order]
        return Series([self.held[position] for position in order], labels, self.name, self.dtype)

    def to_frame(self):
        return DataFrame({0 if self.name is None else self.name: self.held}, self.index.labels, [self.dtype])


class DataFrame:
    """pandas.DataFrame: columns of one length, reached by position through `iloc`."""

    __module__ = "pandas.core.frame"

    def __init__(self, data, index=None, dtypes=None, index_name=None):
        self.names, self.data = list(data), [list(column) for column in data.values()]
        rows = len(self.data[0]) if self.data else 0
        self.index = Index(range(rows) if index is None else index, [index_name])
        self.kinds = ["object"] * len(self.names) if dtypes is None else list(dtypes)

    @property
    def shape(self):
        return (len(self.index.labels), len(self.names))

    @property
    def dtypes(self):
        return dict(zip(self.names, self.kinds, strict=True))

    @property
    def iloc(self):
        return _Positions(self)


class _Positions:
    """DataFrame.iloc: rows by slice or by a list of positions, columns by slice or by one position."""

    def __init__(self, frame):
        self.frame = frame

    def __getitem__(self, key):
        rows, columns = key
        frame = self.frame
        if isinstance(columns, int):
            assert rows == slice(None)
            return Series(frame.data[columns], frame.index.labels, frame.names[columns], frame.kinds[columns])
        picked = range(len(frame.index.labels))[rows] if isinstance(rows, slice) else rows
        data = {
            name: [column[position] for position in picked]
            for name, column in zip(frame.names[columns], frame.data[columns], strict=True)
        }
        part = DataFrame(data, [frame.index.labels[position] for position in picked], frame.kinds[columns])
        part.index.names = frame.index.names
        return part


class PolarsSeries:
    """polars.Series."""

    __module__ = "polars.series.series"

    def __init__(self, values):
        self.held = list(values)

    def arg_sort(self, descending=False):
        return PolarsSeries(sorted(range(len(self.held)), key=self.held.__getitem__, reverse=descending))

    def slice(self, offset, length):
        return PolarsSeries(self.held[offset : offset + length])

    def to_list(self):
        return _handed(self.held)


class PolarsFrame:
    """polars.DataFrame."""

    __module__ = "polars.dataframe.frame"

    def __init__(self, data, dtypes):
        self.names, self.data, self.kinds = list(data), [list(column) for column in data.values()], dtypes

    def _rows(self, picked):
        columns = ([column[position] for position in picked] for column in self.data)
        return PolarsFrame(dict(zip(self.names, columns, strict=True)), self.kinds)

    @property
    def shape(self):
        return (len(self.data[0]) if self.data else 0, len(self.names))

    def collect_schema(self):
        return dict(zip(self.names, self.kinds, strict=True))

    def slice(self, offset, length):
        return self._rows(range(self.shape[0])[offset : offset + length])

    def __getitem__(self, rows):
        assert all(isinstance(position, int) for position in rows)
        return self._rows(rows)

    def to_series(self, index=0):
        return PolarsSeries(self.data[index])


PolarsFrame.__name__ = "DataFrame"  # the helper knows a frame by the name and the module of its class


def _picked(nested, keys):
    if not keys:
        return nested
    if isinstance(keys[0], int):
        return _picked(nested[keys[0]], keys[1:])
    return [_picked(item, keys[1:]) for item in nested[keys[0]]]


def _flat(nested):
    return [value for item in nested for value in _flat(item)] if isinstance(nested, list) else [nested]


class Array:
    """numpy.ndarray, over nested lists."""

    __module__ = "numpy"

    def __init__(self, nested, dtype="float64"):
        self.nested, self.dtype = nested, dtype

    @property
    def shape(self):
        lengths, level = [], self.nested
        while isinstance(level, list):
            lengths.append(len(level))
            level = level[0] if level else None
        return tuple(lengths)

    def __getitem__(self, key):
        return type(self)(_picked(self.nested, key if isinstance(key, tuple) else (key,)), self.dtype)

    def tolist(self):
        READ[0] += len(_flat(self.nested))
        return self.nested

    def min(self):
        return min(_flat(self.nested))

    def max(self):
        return max(_flat(self.nested))

    def mean(self):
        return sum(_flat(self.nested)) / len(_flat(self.nested))


Array.__name__ = "ndarray"


class Tensor(Array):
    """torch.Tensor: its dtype is written "torch.float32", and `size` is a method."""

    __module__ = "torch"

    def size(self):
        return self.shape

    def float(self):
        return self

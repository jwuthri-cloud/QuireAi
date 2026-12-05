"""Stand-ins for pandas, numpy and torch objects: the attributes the kernel helper reads, no more.

The test environment may have none of these libraries, and the helper may not import them. The unit
tests load this file with `runpy`: standard library only. A real frame is tested with pandas or polars
themselves (test_table_helper), which skip when the library is missing.
"""

READ = [0]  # values handed out as Python lists so far: one page of an array must read one page of it


class DataFrame:
    """pandas.DataFrame, as the helper knows one: its shape and its dtypes."""

    __module__ = "pandas.core.frame"

    def __init__(self, data, dtypes=None):
        self.names, self.data = list(data), [list(column) for column in data.values()]
        self.kinds = ["object"] * len(self.names) if dtypes is None else list(dtypes)

    @property
    def shape(self):
        return (len(self.data[0]) if self.data else 0, len(self.names))

    @property
    def dtypes(self):
        return dict(zip(self.names, self.kinds, strict=True))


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

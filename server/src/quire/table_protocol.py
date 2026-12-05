"""The frame viewer's part of the WebSocket protocol (see protocol.py, which uses these shapes).

A pandas or polars frame is sent to the page as a grid of cells, not as drawn text: the page filters it,
sorts it by a click on a column, and asks for a summary of one column. The kernel does that work (see
quire.kernel.table_helper). `web/src/protocol/table.ts` mirrors this file by hand: change both together.
"""

from typing import Literal

from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt, StrictStr

# A cell as the kernel sends it: a number, a boolean, None, or a short text (a date, a missing value
# such as "nan" or "NaT", a value of any other type).
TableCell = StrictBool | StrictInt | StrictFloat | StrictStr | None

ColumnKind = Literal["number", "text", "date", "bool", "other"]
FilterOp = Literal[
    "contains", "starts_with", "eq", "ne", "lt", "le", "gt", "ge", "between", "missing", "present"
]


class ColumnFilter(BaseModel):
    """One condition on one column. `value` is text as the user typed it: the kernel reads it as the
    column's kind (a number, a date, true or false). `value2` is the upper end of `between`."""

    column: str = Field(max_length=500)
    op: FilterOp
    value: str = Field(default="", max_length=500)
    value2: str = Field(default="", max_length=500)


class TableColumn(BaseModel):
    name: str
    dtype: str
    kind: ColumnKind
    code: str | None  # the column's label as Python code, for "copy as code"; None: it has none


class FrameTable(BaseModel):
    """One page of a frame, filtered and sorted, with a window of its columns.

    The page, the number of pages, the first column on show and the column count are in the `vars.view`
    that carries this table."""

    library: Literal["pandas", "polars"]
    series: bool  # a pandas Series, shown as a frame of one column
    rows: int  # in the frame
    matched: int  # that pass the filter and the search
    first: int  # the position of the page's first row among the matched rows
    columns: list[TableColumn]  # the window of columns on show
    described: list[TableColumn]  # the first 500 columns: for the filter, sort and summary controls
    index_name: str | None
    index: list[TableCell]  # the label of each row (a polars frame: its position)
    cells: list[list[TableCell]]  # by row, then by column of the window
    sort: str | None
    descending: bool
    filters: list[ColumnFilter]  # as asked: the page goes on from them
    search: str
    problem: str | None = None  # why no rows are shown: a value that is not a number, the time ran out
    note: str | None = None  # something to know about the rows that are shown


class VarsSummaryMessage(BaseModel):
    """Summarise one column of a frame, on the rows that pass the filter and the search. The answer is a
    `vars.summary`, to this connection only."""

    t: Literal["vars.summary"] = "vars.summary"
    id: int = Field(ge=0)  # the page's number for this request: echoed in the answer
    name: str = Field(max_length=500)
    column: str = Field(max_length=500)
    filters: list[ColumnFilter] = Field(default_factory=list, max_length=20)
    search: str = Field(default="", max_length=200)


class SummaryBar(BaseModel):
    low: TableCell
    high: TableCell
    count: int


class TopValue(BaseModel):
    value: TableCell
    count: int


class ColumnSummary(BaseModel):
    """What the kernel computed in the time it had. A part it did not compute is None or empty, and
    `note` says why."""

    column: str
    dtype: str
    kind: ColumnKind
    rows: int  # rows summarised: those that pass the filter
    missing: int | None
    distinct: int | None
    min: TableCell = None
    max: TableCell = None
    mean: TableCell = None
    q25: TableCell = None
    q50: TableCell = None
    q75: TableCell = None
    top: list[TopValue]  # the most frequent values of text, categories and booleans
    histogram: list[SummaryBar]  # numbers only
    note: str | None = None


class VarsSummary(BaseModel):
    t: Literal["vars.summary"] = "vars.summary"
    id: int  # of the request this answers
    name: str
    column: str
    summary: ColumnSummary | None = None
    error: str | None = None  # one line in place of the summary: the kernel is busy, the time ran out

"""One kernel variable for the Variables pane: a frame as a grid of cells, anything else drawn with rich.

The kernel helper's `view()` reads one page of the variable as plain data. A pandas or polars frame goes
to the page as cells (a `FrameTable`), which the page shows as a grid it can filter and sort. Any other
value is turned into text with ANSI colour codes, never wider than the pane. That text uses bold and the
16 standard colours only: the page draws those with the colours of its theme.

Requests reach the kernel as one JSON string: variable names, column names and filter values are data
there, never code. The kernel stops its own work at a time limit (`KERNEL_SECONDS`) a little shorter than
the one this module waits for (`VIEW_TIMEOUT`), so that it can say what took too long.
"""

import io
import json
import logging
from dataclasses import dataclass
from typing import Any

from rich import box
from rich.cells import cell_len
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .. import protocol as p
from .. import table_protocol as tp
from ..context.variables import format_detail
from .session import EvaluationError, KernelBusy, KernelDied, KernelSession

log = logging.getLogger("quire")

PAGE_ROWS = 50
VIEW_TIMEOUT = 10.0  # seconds: filtering or ordering a column of a large frame takes a few
KERNEL_SECONDS = 8.0  # the kernel's own limit for a filter, a sort or a summary
MAX_COLUMN = 28  # characters: a longer cell ends in "…"
EDGES = 3  # characters a column takes besides its text: a space on each side and a border

QUIET = "bright_black"  # borders, the index, values that are not there
MISSING = {"nan", "NaT", "<NA>"}  # how such values arrive from the kernel helper
INFINITE = {"inf", "-inf"}  # JSON has no such numbers: they arrive as text, and still count as numbers

# Control characters as Python writes them ("\n", "\x1b"): raw, they would break the lines of a table
# or pass for colour codes.
_ESCAPES = {code: repr(chr(code))[1:-1] for code in (*range(32), *range(127, 160), 0x2028, 0x2029)}
_BLOCK_ESCAPES = {code: text for code, text in _ESCAPES.items() if code not in (9, 10)}  # tabs, line ends


@dataclass
class Column:
    header: Text
    cells: list[Text]
    right: bool  # a column of numbers is set to the right, as in a spreadsheet
    limit: int = MAX_COLUMN  # the widest it gets

    @property
    def width(self) -> int:
        lines = [*self.header.plain.split("\n"), *(cell.plain for cell in self.cells)]
        return min(self.limit, max(cell_len(line) for line in lines))


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _cell(value: Any, style: str) -> Text:
    """One value as the kernel helper sent it: a number, a boolean, None or a short string."""
    if value is None:
        return Text("None", style=QUIET)
    if isinstance(value, bool):
        return Text(str(value), style="green" if value else "red")
    if isinstance(value, float):
        return Text(f"{value:.8g}", style=style)
    text = str(value).translate(_ESCAPES)
    return Text(text, style=QUIET if text in MISSING else style)


def _column(header: Text, values: list[Any], style: str = "") -> Column:
    present = [value for value in values if value is not None and value not in MISSING | INFINITE]
    right = bool(present) and all(_is_number(value) for value in present)
    return Column(header, [_cell(value, style) for value in values], right)


def _header(name: str, dtype: str | None) -> Text:
    header = Text(name.translate(_ESCAPES))
    if dtype is not None:
        header.append("\n" + dtype.translate(_ESCAPES), style="not bold cyan")
    return header


def _table(columns: list[Column]) -> Table:
    named = any(column.header.plain for column in columns)  # the values of a vector have no header
    table = Table(box=box.ROUNDED, border_style=QUIET, header_style="bold", show_header=named)
    for column in columns:
        table.add_column(
            column.header,
            justify="right" if column.right else "left",
            no_wrap=True,
            overflow="ellipsis",
            max_width=column.limit,
        )
    for row in zip(*(column.cells for column in columns), strict=True):
        table.add_row(*row)
    return table


def _fitting(index: Column, columns: list[Column], width: int) -> int:
    """How many of the columns fit next to the index. One at least: it is cut to what the index leaves."""
    used = 1 + index.width + EDGES  # 1: the left border of the table
    for count, column in enumerate(columns):
        if used + column.width + EDGES > width:
            if count == 0:
                column.limit = max(width - used - EDGES, 1)
            return max(count, 1)
        used += column.width + EDGES
    return len(columns)


def _grid(data: dict[str, Any], width: int) -> tuple[Table, int]:
    """The table of an array: the index, then as many columns as fit. Returns that number too."""
    index = _column(Text((data["index_name"] or "").translate(_ESCAPES), style=QUIET), data["index"], QUIET)
    columns = [
        _column(_header(column["name"], column["dtype"]), [row[position] for row in data["cells"]])
        for position, column in enumerate(data["columns"])
    ]
    shown = _fitting(index, columns, width)
    return _table([index, *columns[:shown]]), shown


def _line(*parts: tuple[str, str]) -> Text:
    """One line of (text, style) parts. In a narrow pane it is cut, not folded."""
    escaped = ((text.translate(_ESCAPES), style) for text, style in parts)
    return Text.assemble(*escaped, no_wrap=True, overflow="ellipsis")


def _title(data: dict[str, Any], *facts: str) -> Text:
    """The first line: the name, the type, and what else is known (an array may have no dtype)."""
    known = (("  " + fact, "") for fact in facts if fact)
    return _line((data["name"], "bold"), ("  " + data["type"], "cyan"), *known)


def _count(count: int, what: str) -> str:
    return f"{count:,} {what}" if count == 1 else f"{count:,} {what}s"


def _part(what: str, first: int, count: int, total: int) -> str:
    """ "rows 51-100 of 1,000": the part of the whole that is on show."""
    return f"no {what}" if count == 0 else f"{what} {first + 1:,}-{first + count:,} of {total:,}"


def _footer(data: dict[str, Any], parts: list[str]) -> list[Text]:
    lines = [_line((" · ".join(parts), QUIET))]
    if "note" in data:
        lines.append(Text("note: " + data["note"].translate(_ESCAPES), style="yellow"))
    return lines


def _grid_footer(data: dict[str, Any], shown: int) -> list[Text]:
    parts = [_part("rows", data["first"], len(data["index"]), data["rows"])]
    if shown < data["column_count"]:
        parts.append(_part("columns", data["offset"], shown, data["column_count"]))
    if "slice" in data:
        parts.append(f"in {data['name']}{data['slice']}")
    return _footer(data, parts)


def _array(data: dict[str, Any], width: int) -> tuple[RenderableType, int]:
    table, shown = _grid(data, width)
    lines = [_title(data, data["shape"], data["dtype"] or "")]
    if "mean" in data:
        statistics = "   ".join(f"{key} {_cell(data[key], '').plain}" for key in ("min", "max", "mean"))
        lines.append(_line((statistics, "")))
    return Group(*lines, table, *_grid_footer(data, shown)), shown


def _items(data: dict[str, Any], width: int) -> RenderableType:
    """The items of a dict, list, tuple or set. The short value takes the width that the rest leaves."""
    items = data["items"]
    key = _column(Text("key" if data["keyed"] else "index"), [item["key"] for item in items], QUIET)
    kind = _column(Text("type"), [item["type"] for item in items], "cyan")
    value = _column(Text("value"), [item["value"] for item in items])
    value.limit = max(width - (1 + key.width + EDGES + kind.width + EDGES) - EDGES, 1)
    parts = [_part("items", data["first"], len(items), data["rows"])]
    return Group(
        _title(data, _count(data["rows"], "item")), _table([key, kind, value]), *_footer(data, parts)
    )


def _panel(data: dict[str, Any]) -> RenderableType:
    """Any other variable: what the kernel helper's `inspect()` says about it."""
    head, _, body = format_detail(data).partition("\n")
    title = Text(head.translate(_ESCAPES), style="bold")
    text = Text(body.translate(_BLOCK_ESCAPES))
    return Panel(text, title=title, title_align="left", border_style=QUIET, expand=False)


def _ansi(renderable: RenderableType, width: int) -> str:
    """The text a terminal `width` characters wide would get. Every setting is given here, so that
    none comes from the environment of the server (NO_COLOR, TERM, COLUMNS)."""
    out = io.StringIO()
    console = Console(
        file=out,
        width=width,
        height=PAGE_ROWS,  # without a height, rich gives a "dumb" terminal 80 columns, whatever the width
        force_terminal=True,
        force_jupyter=False,
        force_interactive=False,
        color_system="standard",
        no_color=False,
        legacy_windows=False,
        highlight=False,
        markup=False,
        emoji=False,
    )
    console.print(renderable)
    return out.getvalue().rstrip("\n")


_TABLE_KEYS = ("library", "series", "rows", "matched", "first", "columns", "described", "index_name")
_TABLE_KEYS += ("index", "cells", "sort", "descending", "problem")


def _frame(request: p.VarsViewMessage, data: dict[str, Any]) -> p.VarsView:
    """A frame, as cells for the page's grid. The filter and the search go back as they were asked."""
    table = tp.FrameTable.model_validate(
        {
            **{key: data[key] for key in _TABLE_KEYS},
            "note": data.get("note"),
            "filters": request.filters,
            "search": request.search,
        }
    )
    shows = {key: data[key] for key in ("page", "pages", "offset", "column_count")}
    return p.VarsView(id=request.id, name=request.name, shown=len(table.columns), table=table, **shows)


def draw(request: p.VarsViewMessage, data: dict[str, Any]) -> p.VarsView:
    """The answer to a request, from what the kernel helper's `view()` returned for it."""
    width = request.width
    if "error" in data:
        return p.VarsView(id=request.id, name=request.name, error=f"The kernel has {data['error']}.")
    kind = data.get("view")  # absent: the helper described the variable with `inspect()`
    if kind == "table":
        return _frame(request, data)
    if kind == "array":
        drawn, shown = _array(data, width)
        shows = {key: data[key] for key in ("page", "pages", "offset", "column_count")}
        shows.update(shown=shown)
    elif kind == "items":
        drawn, shows = _items(data, width), {"page": data["page"], "pages": data["pages"]}
    else:
        drawn, shows = _panel(data), {}
    return p.VarsView(id=request.id, name=request.name, text=_ansi(drawn, width), **shows)


async def _ask(
    session: KernelSession | None, call: str, arguments: dict[str, Any], waits: str
) -> dict[str, Any] | str:
    """Calls a function of the kernel helper with its arguments as one JSON string. Returns the answer,
    or one line that says why the kernel cannot give it now. `waits` names what the user waits for."""
    if session is None or session.state == "dead":
        return "No kernel is running."
    if session.state == "starting":
        return "The kernel is starting."
    if session.state == "busy" and not session.has_subshell:
        return f"The kernel is busy running a cell. {waits} shows when the cell has ended."
    try:
        return await session.helper(f"{call}({json.dumps(arguments)!r})", timeout=VIEW_TIMEOUT)
    except KernelBusy:
        return f"The kernel is busy: it did not answer in {VIEW_TIMEOUT:.0f} seconds."
    except KernelDied:
        return "The kernel stopped."
    except EvaluationError as error:
        return f"The kernel could not show {arguments['name']}: {error}"


def _filters(filters: list[tp.ColumnFilter]) -> list[dict[str, str]]:
    return [condition.model_dump() for condition in filters]


async def view_variable(session: KernelSession | None, request: p.VarsViewMessage) -> p.VarsView:
    """Shows the variable a page asked for, or says in one line why the kernel cannot show it now."""
    arguments = {
        "name": request.name,
        "page": request.page,
        "size": PAGE_ROWS,
        "offset": request.offset,
        "sort": request.sort,
        "descending": request.descending,
        "filters": _filters(request.filters),
        "search": request.search,
        "seconds": KERNEL_SECONDS,
    }
    data = await _ask(session, "view", arguments, "The variable")
    if isinstance(data, str):
        return p.VarsView(id=request.id, name=request.name, error=data)
    try:
        return draw(request, data)
    except Exception as error:  # this runs in a task of its own: nobody else would report the failure
        log.exception("drawing %s failed", request.name)
        return p.VarsView(
            id=request.id, name=request.name, error=f"Quire could not draw {request.name}: {_reason(error)}"
        )


async def summarise_column(session: KernelSession | None, request: tp.VarsSummaryMessage) -> tp.VarsSummary:
    """A summary of one column of a frame, on the rows that pass the filter, or one line that says why
    there is none."""
    arguments = {
        "name": request.name,
        "column": request.column,
        "filters": _filters(request.filters),
        "search": request.search,
        "seconds": KERNEL_SECONDS,
    }
    answer = tp.VarsSummary(id=request.id, name=request.name, column=request.column)
    data = await _ask(session, "summary", arguments, "The summary")
    if isinstance(data, str):
        return answer.model_copy(update={"error": data})
    if "error" in data:
        return answer.model_copy(update={"error": f"The kernel has {data['error']}."})
    if "problem" in data:
        return answer.model_copy(update={"error": data["problem"]})
    try:
        return answer.model_copy(update={"summary": tp.ColumnSummary.model_validate(data["summary"])})
    except Exception as error:  # as above: nobody else would report it
        log.exception("summarising %s failed", request.name)
        return answer.model_copy(update={"error": f"Quire could not read the summary: {_reason(error)}"})


def _reason(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"

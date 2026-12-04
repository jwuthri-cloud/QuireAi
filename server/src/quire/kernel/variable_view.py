"""Draws one kernel variable with rich, for the Variables pane.

The kernel helper's `view()` reads one page of the variable as plain data. This module asks for it and
turns it into text with ANSI colour codes, never wider than the pane. It uses bold and the 16 standard
colours only: the page draws those with the colours of its theme.
"""

import io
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
from ..context.variables import format_detail
from .session import EvaluationError, KernelBusy, KernelDied, KernelSession

log = logging.getLogger("quire")

PAGE_ROWS = 50
VIEW_TIMEOUT = 10.0  # seconds: ordering a column of a large frame takes a few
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


def _header(name: str, dtype: str | None, arrow: str) -> Text:
    header = Text(name.translate(_ESCAPES))
    if arrow:
        header.append(" " + arrow, style="yellow")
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
    """The table of a frame or an array: the index, then as many columns as fit. Returns that number too."""
    arrow = "▼" if data["descending"] else "▲"
    index = _column(Text((data["index_name"] or "").translate(_ESCAPES), style=QUIET), data["index"], QUIET)
    columns = [
        _column(
            _header(column["name"], column["dtype"], arrow if column["name"] == data["sort"] else ""),
            [row[position] for row in data["cells"]],
        )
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
    if data["sort"] is not None:
        parts.append(f"sorted by {data['sort']}, {'descending' if data['descending'] else 'ascending'}")
    if "slice" in data:
        parts.append(f"in {data['name']}{data['slice']}")
    return _footer(data, parts)


def _frame(data: dict[str, Any], width: int) -> tuple[RenderableType, int]:
    table, shown = _grid(data, width)
    title = _title(data, f"{_count(data['rows'], 'row')} x {_count(data['column_count'], 'column')}")
    return Group(title, table, *_grid_footer(data, shown)), shown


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


def draw(request: p.VarsViewMessage, data: dict[str, Any]) -> p.VarsView:
    """The answer to a request, from what the kernel helper's `view()` returned for it."""
    width = request.width
    if "error" in data:
        return p.VarsView(id=request.id, name=request.name, error=f"The kernel has {data['error']}.")
    kind = data.get("view")  # absent: the helper described the variable with `inspect()`
    if kind in ("frame", "array"):
        drawn, shown = (_frame if kind == "frame" else _array)(data, width)
        shows = {key: data[key] for key in ("page", "pages", "offset", "column_count", "sortable", "sort")}
        shows.update(shown=shown, descending=data["descending"])
    elif kind == "items":
        drawn, shows = _items(data, width), {"page": data["page"], "pages": data["pages"]}
    else:
        drawn, shows = _panel(data), {}
    return p.VarsView(id=request.id, name=request.name, text=_ansi(drawn, width), **shows)


async def view_variable(session: KernelSession | None, request: p.VarsViewMessage) -> p.VarsView:
    """Draws the variable a page asked for, or says in one line why the kernel cannot show it now."""

    def line(text: str) -> p.VarsView:
        return p.VarsView(id=request.id, name=request.name, error=text)

    if session is None or session.state == "dead":
        return line("No kernel is running.")
    if session.state == "starting":
        return line("The kernel is starting.")
    if session.state == "busy" and not session.has_subshell:
        return line("The kernel is busy running a cell. The variable shows when the cell has ended.")
    call = (
        f"view({request.name!r}, {request.page}, {PAGE_ROWS}, {request.offset}, "
        f"{request.sort!r}, {request.descending})"
    )
    try:
        data = await session.helper(call, timeout=VIEW_TIMEOUT)
    except KernelBusy:
        return line(f"The kernel is busy: it did not answer in {VIEW_TIMEOUT:.0f} seconds.")
    except KernelDied:
        return line("The kernel stopped.")
    except EvaluationError as error:
        return line(f"The kernel could not show {request.name}: {error}")
    try:
        return draw(request, data)
    except Exception as error:  # this runs in a task of its own: nobody else would report the failure
        log.exception("drawing %s failed", request.name)
        return line(f"Quire could not draw {request.name}: {type(error).__name__}: {error}")

"""The Variables pane, server side: the kernel helper's `view()` on stand-ins for numpy and torch objects
(neither is installed here), the drawing that rich makes of what it returns, and the answer for a frame,
which goes to the page as cells. The frame viewer's own work is tested in test_table_helper."""

import ast
import json
import re
import runpy
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError
from rich.cells import cell_len

from quire import protocol as p
from quire import table_protocol as tp
from quire.kernel import kernel_helper as helper
from quire.kernel import table_helper
from quire.kernel.session import EvaluationError, KernelBusy, KernelDied
from quire.kernel.variable_view import draw, summarise_column, view_variable

STAND_INS = runpy.run_path(str(Path(__file__).parent.parent / "fixtures" / "stand_ins.py"))
DataFrame, Array, Tensor = STAND_INS["DataFrame"], STAND_INS["Array"], STAND_INS["Tensor"]
READ = STAND_INS["READ"]
SGR = re.compile(r"\x1b\[([0-9;]*)m")


@pytest.fixture(autouse=True)
def table_module(monkeypatch):
    """In a kernel the frame viewer's module is installed next to the helper: here too."""
    monkeypatch.setitem(sys.modules, helper.TABLE_MODULE, table_helper)


class Explosive:
    """Stands for a lazy or remote object: looking at it must not call repr() or len()."""

    def __repr__(self):
        raise AssertionError("repr() was called on an unknown object")

    def __len__(self):
        raise AssertionError("len() was called on an unknown object")


def total(values, scale=1.0):
    """Adds values."""
    return sum(values) * scale


def cube():
    return Array(
        [
            [[plane * 1000 + row * 60 + column for column in range(50)] for row in range(60)]
            for plane in (0, 1)
        ]
    )


def asked(name: str, **extra) -> str:
    base = {"name": name, "page": 0, "size": 50, "offset": 0, "sort": None, "descending": False}
    return json.dumps({**base, "filters": [], "search": "", "seconds": 5, **extra})


def look(name: str, namespace: dict, **extra) -> dict:
    return json.loads(helper.view(asked(name, **extra), namespace=namespace))


def drawn(data: dict, width: int = 80, **request) -> p.VarsView:
    return draw(p.VarsViewMessage(id=7, name=data.get("name", "gone"), width=width, **request), data)


def plain(text: str) -> str:
    return SGR.sub("", text)


# ---------------------------------------------------------------- what the kernel helper sends


def test_a_lazy_frame_is_described_and_never_collected():
    class LazyFrame:
        __module__ = "polars.lazyframe.frame"

        def collect_schema(self):
            return {"a": "Int64"}

    described = look("lazy", {"lazy": LazyFrame()})
    assert "view" not in described and described["columns"] == [{"name": "a", "dtype": "Int64"}]
    assert described["note"] == "lazy frame: schema only, nothing was collected"


def test_an_array_is_sent_as_a_corner_with_statistics():
    namespace = {"cube": cube(), "vector": Array([3.0, 1.0, 2.0]), "one": Array(3.5)}
    before = READ[0]
    corner = look("cube", namespace)
    assert READ[0] - before == 50 * 40  # of 2 x 60 x 50 values
    assert (corner["view"], corner["shape"], corner["dtype"]) == ("array", "2 x 60 x 50", "float64")
    assert (corner["rows"], corner["column_count"], corner["pages"], corner["slice"]) == (
        60,
        50,
        2,
        "[0, :, :]",
    )
    assert (corner["min"], corner["max"]) == (0, 1000 + 59 * 60 + 49)
    assert corner["index"] == list(range(50)) and corner["cells"][1][:3] == [60, 61, 62]
    assert [column["name"] for column in corner["columns"]] == [str(at) for at in range(40)]
    rest = look("cube", namespace, page=1, offset=45)
    assert rest["index"] == list(range(50, 60)) and rest["cells"][0] == [50 * 60 + at for at in range(45, 50)]

    vector = look("vector", namespace)
    assert (vector["rows"], vector["column_count"], vector["cells"]) == (3, 1, [[3.0], [1.0], [2.0]])
    assert "slice" not in vector and vector["columns"] == [{"name": "", "dtype": None}]
    assert look("one", namespace)["cells"] == [[3.5]]


def test_a_tensor_gets_statistics_and_a_large_array_does_not():
    tensor = look("t", {"t": Tensor([[1.0, 2.0], [3.0, 6.0]], "torch.float32")})
    assert (tensor["dtype"], tensor["min"], tensor["max"], tensor["mean"]) == ("torch.float32", 1.0, 6.0, 3.0)

    class Large(Array):
        __module__ = "numpy"
        shape = (2000, 1000)

        def min(self):
            raise AssertionError("statistics were computed over 2,000,000 values")

    large = look("big", {"big": Large([[1.0, 2.0]])})
    assert large["note"] == "more than 1,000,000 elements: statistics skipped" and "min" not in large
    assert large["cells"] == [[1.0, 2.0]]


def test_the_items_of_a_container_are_paged_and_never_repr_ed():
    config = {f"key{at}": at for at in range(118)} | {"lazy": Explosive(), 7: total}
    namespace = {"config": config, "numbers": list(range(1000)), "tags": {"only"}, "pair": (1, "two")}
    first = look("config", namespace)
    assert (first["view"], first["rows"], first["pages"], first["keyed"]) == ("items", 120, 3, True)
    assert first["items"][:2] == [
        {"key": "key0", "type": "int", "value": "0"},
        {"key": "key1", "type": "int", "value": "1"},
    ]
    assert look("config", namespace, page=2)["items"][-2:] == [
        {"key": "lazy", "type": "Explosive", "value": ""},
        {"key": 7, "type": "function", "value": "def total(values, scale=1.0)"},
    ]
    numbers = look("numbers", namespace, page=19)
    assert (numbers["first"], numbers["keyed"]) == (950, False)
    assert numbers["items"][0] == {"key": 950, "type": "int", "value": "950"} and len(numbers["items"]) == 50
    assert look("tags", namespace)["items"] == [{"key": 0, "type": "str", "value": "'only'"}]
    assert [item["value"] for item in look("pair", namespace)["items"]] == ["1", "'two'"]


def test_any_other_variable_is_what_inspect_says_about_it():
    namespace = {"total": total, "thing": Explosive(), "n": 42}
    for name in namespace:
        assert helper.view(asked(name), namespace=namespace) == helper.inspect(name, namespace=namespace)
    assert look("gone", namespace) == {"error": "no variable named 'gone'"}


def test_a_frame_goes_to_the_frame_viewer_and_a_view_that_stopped_says_why():
    class Broken(DataFrame):
        __module__ = "pandas.core.frame"

        @property
        def columns(self):
            raise RuntimeError("the frame is being written to")

    Broken.__name__ = "DataFrame"
    data = look("frame", {"frame": Broken({"a": [1]}, dtypes=["int64"])})
    assert (
        "view" not in data and data["note"] == "the view stopped: RuntimeError: the frame is being written to"
    )
    text = plain(drawn(data).text)
    assert "frame: DataFrame (1 x 1)" in text and "note: the view stopped: RuntimeError" in text


# ---------------------------------------------------------------- the drawing


DRAWINGS = {
    "cube": cube(),
    "config": {"name": "x" * 300, "nested": {"a": [1, 2, 3]}, "東京": "都", 5: None},
    "total": total,
    "text": "a long line of text, " * 40,
    "n": 42,
}


@pytest.mark.parametrize("width", [20, 33, 60, 100, 240])
@pytest.mark.parametrize("name", DRAWINGS)
def test_no_line_of_a_drawing_is_wider_than_the_pane(name, width):
    answer = drawn(look(name, DRAWINGS), width=width)
    lines = plain(answer.text).split("\n")
    assert len(lines) > 2 and max(cell_len(line) for line in lines) <= width


def test_a_drawing_uses_bold_and_the_standard_colours_only():
    codes = set()
    for name in DRAWINGS:
        text = drawn(look(name, DRAWINGS)).text
        codes |= {code for group in SGR.findall(text) for code in group.split(";")}
        assert "\x1b[" not in SGR.sub("", text)  # nothing but colour codes
    assert codes <= {"0", "1", *(str(code) for code in (*range(30, 38), *range(90, 98)))}
    assert {"1", "36", "90"} <= codes  # bold names, cyan types, quiet borders


def test_the_text_of_a_cell_cannot_break_the_table_or_colour_it():
    def table(key: str) -> str:
        return drawn(look("items", {"items": {key: 1, "plain": 2}})).text

    hostile, harmless = table("two\nlines \x1b[31mred\x07"), table("x")
    assert hostile.count("\n") == harmless.count("\n")
    assert "\x1b[31m" not in hostile and "\x07" not in hostile
    assert r"two\nlines \x1b[31mred\x07" in plain(hostile)
    markup = drawn(look("items", {"items": {"[bold]name[/bold]": ":smile: [red]x"}})).text
    assert "[bold]name[/bold]" in plain(markup) and ":smile: [red]x" in plain(markup)  # no rich markup


def test_the_environment_of_the_server_does_not_change_the_drawing(monkeypatch):
    data = look("cube", {"cube": cube()})
    usual = drawn(data, width=100).text
    for name, value in {"NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "30", "LINES": "5"}.items():
        monkeypatch.setenv(name, value)
    assert drawn(data, width=100).text == usual and "\x1b[36m" in usual


def test_an_array_is_drawn_with_its_shape_dtype_statistics_and_corner():
    answer = drawn(look("cube", {"cube": cube()}), width=70)
    lines = plain(answer.text).split("\n")
    assert lines[0] == "cube  ndarray  2 x 60 x 50  float64" and lines[1] == "min 0   max 4589   mean 2294.5"
    assert re.fullmatch(r"│\s+│\s+0 │\s+1 │\s+2 │.*", lines[3])
    assert re.fullmatch(r"│\s+1 │\s+60 │\s+61 │\s+62 │.*", lines[6])
    assert lines[-1] == f"rows 1-50 of 60 · columns 1-{answer.shown} of 50 · in cube[0, :, :]"
    assert (answer.pages, answer.column_count, answer.table) == (2, 50, None) and 0 < answer.shown < 40
    following = drawn(look("cube", {"cube": cube()}, offset=answer.shown), width=70)
    assert f"columns {answer.shown + 1}-" in plain(following.text) and following.offset == answer.shown

    vector = plain(drawn(look("v", {"v": Array([3.0, 1.5])})).text).split("\n")
    assert vector[:2] == ["v  ndarray  2  float64", "min 1.5   max 3   mean 2.25"]
    assert vector[2:] == ["╭───┬─────╮", "│ 0 │   3 │", "│ 1 │ 1.5 │", "╰───┴─────╯", "rows 1-2 of 2"]


def test_a_container_is_drawn_as_a_table_of_its_items():
    namespace = {"config": {"lr": 3e-4, "steps": 1000, "lazy": Explosive(), "nested": {"a": [1, 2]}}}
    answer = drawn(look("config", namespace))
    lines = plain(answer.text).split("\n")
    assert lines[0] == "config  dict  4 items" and lines[-1] == "items 1-4 of 4"
    assert re.fullmatch(r"│ key\s+│ type\s+│ value\s+│", lines[2])
    assert re.fullmatch(r"│ lr\s+│ float\s+│ 0.0003\s+│", lines[4])
    assert re.fullmatch(r"│ lazy\s+│ Explosive │\s+│", lines[6])
    assert re.fullmatch(r"│ nested\s+│ dict\s+│ \{'a': \[1, 2\]\}\s+│", lines[7])
    assert (answer.page, answer.pages, answer.shown, answer.table) == (0, 1, 0, None)

    numbers = drawn(look("numbers", {"numbers": list(range(120))}, page=2), page=2)
    listed = plain(numbers.text).split("\n")
    assert listed[0] == "numbers  list  120 items" and listed[-1] == "items 101-120 of 120"
    assert re.fullmatch(r"│ index │ type │ value │", listed[2]) and re.fullmatch(
        r"│\s+100 │ int\s+│ 100\s+│", listed[4]
    )
    assert (numbers.page, numbers.pages) == (2, 3)


def test_any_other_variable_is_drawn_in_a_panel_with_what_inspect_says():
    namespace = {"total": total, "text": "first\nsecond \x1b[31mred", "lazy": Explosive()}
    function = plain(drawn(look("total", namespace)).text).split("\n")
    assert function[0].startswith("╭─ total: function ─") and function[-1].startswith("╰─")
    assert "│ doc: Adds values." in function[1] and "│     return sum(values) * scale" in function[5]
    text = drawn(look("text", namespace)).text
    assert "│ first " in plain(text) and r"│ second \x1b[31mred " in plain(text) and "\x1b[31m" not in text
    assert "╭─ lazy: Explosive ─" in plain(drawn(look("lazy", namespace)).text)


FRAME_PAGE = {
    "view": "table",
    "name": "df",
    "type": "DataFrame",
    "library": "pandas",
    "series": False,
    "rows": 120,
    "matched": 2,
    "column_count": 2,
    "page": 0,
    "pages": 1,
    "first": 0,
    "offset": 0,
    "columns": [
        {"name": "name", "dtype": "object", "kind": "text", "code": "'name'"},
        {"name": "age", "dtype": "int64", "kind": "number", "code": "'age'"},
    ],
    "described": [
        {"name": "name", "dtype": "object", "kind": "text", "code": "'name'"},
        {"name": "age", "dtype": "int64", "kind": "number", "code": "'age'"},
    ],
    "index_name": None,
    "index": [3, 7],
    "cells": [["Ann", 44], [None, 31]],
    "sort": "age",
    "descending": True,
    "problem": None,
}


def test_a_frame_goes_to_the_page_as_cells_with_the_filter_it_was_asked():
    conditions = [tp.ColumnFilter(column="age", op="gt", value="30")]
    request = p.VarsViewMessage(id=7, name="df", width=80, sort="age", descending=True, filters=conditions)
    answer = draw(request, FRAME_PAGE)
    assert (answer.text, answer.error, answer.shown, answer.column_count) == ("", None, 2, 2)
    table = answer.table
    assert (table.rows, table.matched, table.index, table.cells) == (
        120,
        2,
        [3, 7],
        [["Ann", 44], [None, 31]],
    )
    assert (table.sort, table.descending, table.filters, table.search) == ("age", True, conditions, "")
    assert table.described[1] == tp.TableColumn(name="age", dtype="int64", kind="number", code="'age'")
    sent = json.loads(answer.model_dump_json())
    assert sent["table"]["filters"] == [{"column": "age", "op": "gt", "value": "30", "value2": ""}]
    assert p.VarsView.model_validate(sent) == answer


# ---------------------------------------------------------------- asking the kernel


class Session:
    """What `view_variable` needs of a KernelSession: its state, and the call into the helper."""

    def __init__(self, answer, state="idle", has_subshell=True):
        self.answer, self.state, self.has_subshell = answer, state, has_subshell
        self.calls = []

    async def helper(self, call: str, *, timeout: float):
        self.calls.append(call)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def arguments(call: str) -> tuple[str, dict]:
    """The function a call names, and its one argument: a Python string literal that holds JSON."""
    function, _, rest = call.partition("(")
    assert rest.endswith(")")
    return function, json.loads(ast.literal_eval(rest[:-1]))


async def test_the_kernel_is_asked_for_one_page_with_its_arguments_as_json():
    namespace = {"cube": cube()}
    session = Session(look("cube", namespace, page=1), state="busy")
    conditions = [tp.ColumnFilter(column="it's", op="contains", value="'); import os; ('")]
    request = p.VarsViewMessage(
        id=3, name="cube", width=80, page=1, offset=1, filters=conditions, search='"x"'
    )
    answer = await view_variable(session, request)
    function, sent = arguments(session.calls[0])  # busy, but it has a subshell
    assert function == "view" and sent == {
        "name": "cube",
        "page": 1,
        "size": 50,
        "offset": 1,
        "sort": None,
        "descending": False,
        "filters": [{"column": "it's", "op": "contains", "value": "'); import os; ('", "value2": ""}],
        "search": '"x"',
        "seconds": 8.0,
    }
    assert answer.error is None and "rows 51-60 of 60" in plain(answer.text) and answer.id == 3
    # The call is the helper's own signature: evaluated as the kernel would, it gives the same page.
    again = eval(
        session.calls[0][:-1] + ", namespace=namespace)", {"view": helper.view, "namespace": namespace}
    )
    assert json.loads(again)["first"] == 50


async def test_a_kernel_that_cannot_answer_now_says_so_in_one_line():
    request = p.VarsViewMessage(id=1, name="df", width=80)
    assert (await view_variable(None, request)).error == "No kernel is running."
    assert (await view_variable(Session({}, state="dead"), request)).error == "No kernel is running."
    assert (await view_variable(Session({}, state="starting"), request)).error == "The kernel is starting."

    waiting = Session({}, state="busy", has_subshell=False)
    answer = await view_variable(waiting, request)
    assert (
        answer.error.startswith("The kernel is busy running a cell. The variable shows")
        and waiting.calls == []
    )
    assert (answer.id, answer.name, answer.text) == (1, "df", "")

    slow = await view_variable(Session(KernelBusy("timeout")), request)
    assert slow.error == "The kernel is busy: it did not answer in 10 seconds."
    assert (await view_variable(Session(KernelDied("gone")), request)).error == "The kernel stopped."
    failed = await view_variable(Session(EvaluationError("NameError: _quire_helper")), request)
    assert failed.error == "The kernel could not show df: NameError: _quire_helper"


async def test_a_variable_that_is_gone_and_data_that_cannot_be_drawn_say_so():
    request = p.VarsViewMessage(id=1, name="df", width=80)
    gone = await view_variable(Session({"error": "no variable named 'df'"}), request)
    assert gone.error == "The kernel has no variable named 'df'." and gone.text == ""
    odd = await view_variable(Session({"view": "table", "name": "df", "type": "DataFrame"}), request)
    assert odd.error.startswith("Quire could not draw df: KeyError")


SUMMARY = {
    "column": "age",
    "dtype": "int64",
    "kind": "number",
    "rows": 2,
    "missing": 0,
    "distinct": 2,
    "min": 31,
    "max": 44,
    "mean": 37.5,
    "q25": 34.25,
    "q50": 37.5,
    "q75": 40.75,
    "top": [],
    "histogram": [{"low": 31.0, "high": 44.0, "count": 2}],
    "note": None,
}


async def test_a_column_is_summarised_in_the_kernel_on_the_filtered_rows():
    conditions = [tp.ColumnFilter(column="name", op="present")]
    request = tp.VarsSummaryMessage(id=4, name="df", column="age", filters=conditions, search="a")
    session = Session({"summary": SUMMARY})
    answer = await summarise_column(session, request)
    function, sent = arguments(session.calls[0])
    assert function == "summary" and sent == {
        "name": "df",
        "column": "age",
        "filters": [{"column": "name", "op": "present", "value": "", "value2": ""}],
        "search": "a",
        "seconds": 8.0,
    }
    assert (answer.id, answer.name, answer.column, answer.error) == (4, "df", "age", None)
    assert answer.summary == tp.ColumnSummary.model_validate(SUMMARY)


async def test_a_summary_that_cannot_be_made_says_why_in_one_line():
    request = tp.VarsSummaryMessage(id=5, name="df", column="age")

    async def error(answer) -> str | None:
        return (await summarise_column(Session(answer), request)).error

    assert (await summarise_column(None, request)).error == "No kernel is running."
    waiting = await summarise_column(Session({}, state="busy", has_subshell=False), request)
    assert waiting.error.startswith("The kernel is busy running a cell. The summary shows")
    assert await error({"error": "no variable named 'df'"}) == "The kernel has no variable named 'df'."
    assert await error({"problem": "The filter took more than 8 seconds and was stopped."}) == (
        "The filter took more than 8 seconds and was stopped."
    )
    assert await error(KernelBusy("timeout")) == "The kernel is busy: it did not answer in 10 seconds."
    assert (await error({"summary": {"column": "age"}})).startswith("Quire could not read the summary:")


# ---------------------------------------------------------------- the messages


def test_the_requests_and_the_answers_cross_the_wire():
    asked_json = '{"t": "vars.view", "id": 3, "name": "df", "width": 96}'
    assert p.CLIENT_MESSAGE.validate_json(asked_json) == p.VarsViewMessage(
        id=3, name="df", width=96, page=0, offset=0, sort=None, descending=False, filters=[], search=""
    )
    conditions = [tp.ColumnFilter(column="age", op="between", value="1", value2="5")]
    full = p.VarsViewMessage(
        id=4,
        name="df",
        width=120,
        page=2,
        offset=8,
        sort="score",
        descending=True,
        filters=conditions,
        search="x",
    )
    assert p.CLIENT_MESSAGE.validate_json(full.model_dump_json()) == full
    for bad in (
        {"width": 19},
        {"width": 401},
        {"page": -1},
        {"offset": -1},
        {"name": "x" * 501},
        {"id": -1},
        {"search": "x" * 201},
        {"filters": [{"column": "a", "op": "like", "value": "x"}]},
        {"filters": [{"column": "a", "op": "missing"}] * 21},
    ):
        with pytest.raises(ValidationError):
            p.CLIENT_MESSAGE.validate_python({"t": "vars.view", "id": 1, "name": "df", "width": 80, **bad})

    summary = p.CLIENT_MESSAGE.validate_python({"t": "vars.summary", "id": 2, "name": "df", "column": "age"})
    assert summary == tp.VarsSummaryMessage(id=2, name="df", column="age", filters=[], search="")

    answer = drawn(look("cube", {"cube": cube()}))
    sent = json.loads(answer.model_dump_json())
    assert sent["t"] == "vars.view" and sent["text"] == answer.text and sent["error"] is None
    assert {key: sent[key] for key in ("id", "name", "page", "pages", "offset", "column_count", "table")} == {
        "id": 7,
        "name": "cube",
        "page": 0,
        "pages": 2,
        "offset": 0,
        "column_count": 50,
        "table": None,
    }
    assert p.VarsView.model_validate(sent) == answer
    made = tp.VarsSummary(id=5, name="df", column="age", summary=tp.ColumnSummary.model_validate(SUMMARY))
    assert tp.VarsSummary.model_validate_json(made.model_dump_json()) == made

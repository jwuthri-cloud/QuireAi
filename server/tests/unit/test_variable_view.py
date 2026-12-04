"""The Variables pane, server side: the kernel helper's `view()` on stand-ins for pandas, polars, numpy
and torch objects (none of them is installed here), and the drawing that rich makes of what it returns."""

import json
import re
import runpy
from pathlib import Path

import pytest
from pydantic import ValidationError
from rich.cells import cell_len

from quire import protocol as p
from quire.kernel import kernel_helper as helper
from quire.kernel.session import EvaluationError, KernelBusy, KernelDied
from quire.kernel.variable_view import draw, view_variable

STAND_INS = runpy.run_path(str(Path(__file__).parent.parent / "fixtures" / "stand_ins.py"))
DataFrame, Series, PolarsFrame = STAND_INS["DataFrame"], STAND_INS["Series"], STAND_INS["PolarsFrame"]
Array, Tensor = STAND_INS["Array"], STAND_INS["Tensor"]
READ = STAND_INS["READ"]
SGR = re.compile(r"\x1b\[([0-9;]*)m")


class Explosive:
    """Stands for a lazy or remote object: looking at it must not call repr() or len()."""

    def __repr__(self):
        raise AssertionError("repr() was called on an unknown object")

    def __len__(self):
        raise AssertionError("len() was called on an unknown object")


def total(values, scale=1.0):
    """Adds values."""
    return sum(values) * scale


def score(row: int) -> float:
    return (row * 37 % 101) / 4


def people(rows: int = 120):
    return DataFrame(
        {
            "name": [f"user {row}" for row in range(rows)],
            "age": [20 + row % 50 for row in range(rows)],
            "score": [score(row) for row in range(rows)],
        },
        index=[f"r{row}" for row in range(rows)],
        dtypes=["object", "int64", "float64"],
        index_name="id",
    )


def wide(columns: int = 30):
    return DataFrame({f"column_{at}": [at, at + 1] for at in range(columns)}, dtypes=["int64"] * columns)


def cube():
    return Array(
        [
            [[plane * 1000 + row * 60 + column for column in range(50)] for row in range(60)]
            for plane in (0, 1)
        ]
    )


def look(name: str, namespace: dict, **asked) -> dict:
    return json.loads(helper.view(name, namespace=namespace, **asked))


def drawn(data: dict, width: int = 80, **asked) -> p.VarsView:
    return draw(p.VarsViewMessage(id=7, name=data.get("name", "gone"), width=width, **asked), data)


def plain(text: str) -> str:
    return SGR.sub("", text)


# ---------------------------------------------------------------- what the kernel helper sends


def test_a_page_of_a_frame_reads_one_page_of_it():
    namespace = {"people": people(1000)}
    before = READ[0]
    page = look("people", namespace, page=3)
    assert READ[0] - before == 50 * 3  # 50 rows of 3 columns, out of 1000 rows
    assert (page["view"], page["rows"], page["column_count"]) == ("frame", 1000, 3)
    assert (page["page"], page["pages"], page["first"], page["offset"]) == (3, 20, 150, 0)
    assert page["columns"] == [
        {"name": "name", "dtype": "object"},
        {"name": "age", "dtype": "int64"},
        {"name": "score", "dtype": "float64"},
    ]
    assert page["index_name"] == "id" and page["index"] == [f"r{row}" for row in range(150, 200)]
    assert page["cells"][0] == ["user 150", 20, score(150)] and len(page["cells"]) == 50
    assert page["sortable"] == ["name", "age", "score"] and page["sort"] is None

    last = look("people", {"people": people(120)}, page=99)  # past the end: the last page
    assert (last["page"], last["pages"], last["first"], len(last["index"])) == (2, 3, 100, 20)
    empty = look("people", {"people": people(0)})
    assert (empty["pages"], empty["index"], empty["cells"]) == (1, [], [])


def test_a_frame_is_sorted_by_one_column_in_the_kernel():
    namespace = {"people": people()}
    ordered = sorted(range(120), key=score, reverse=True)
    before = READ[0]
    top = look("people", namespace, sort="score", descending=True)
    assert READ[0] - before == 50 * 3  # the order is made in the frame: only the page is read
    assert (top["sort"], top["descending"]) == ("score", True)
    assert top["index"] == [f"r{row}" for row in ordered[:50]]
    assert [row[2] for row in top["cells"]] == [score(row) for row in ordered[:50]]
    after = look("people", namespace, page=1, sort="score", descending=True)
    assert after["index"] == [f"r{row}" for row in ordered[50:100]]
    rising = look("people", namespace, sort="age")
    assert [row[1] for row in rising["cells"]][:4] == [20, 20, 20, 21] and rising["index"][:2] == [
        "r0",
        "r50",
    ]

    mixed = {"frame": DataFrame({"mixed": ["a", 1, None], "n": [3, 1, 2]})}
    unordered = look("frame", mixed, sort="mixed")
    assert unordered["note"] == "not sorted by mixed: TypeError" and unordered["sort"] is None
    assert unordered["cells"] == [["a", 3], [1, 1], [None, 2]]
    assert look("frame", mixed, sort="nope")["note"] == "not sorted by nope: ValueError"

    named = look("frame", {"frame": DataFrame({"x" * 300: [2, 1]}, index_name="i" * 300)}, sort="x" * 80)
    assert named["columns"][0]["name"] == named["sortable"][0] == named["sort"] == "x" * 80  # names are cut
    assert named["index_name"] == "i" * 80 and named["cells"] == [[1], [2]]


def test_a_wide_frame_is_sent_one_window_of_columns_at_a_time():
    namespace = {"wide": wide(100)}
    first = look("wide", namespace)
    assert [column["name"] for column in first["columns"]] == [f"column_{at}" for at in range(40)]
    assert first["column_count"] == 100 and len(first["sortable"]) == 100 and len(first["cells"][0]) == 40
    end = look("wide", namespace, offset=95)
    assert [column["name"] for column in end["columns"]] == [f"column_{at}" for at in range(95, 100)]
    assert end["cells"] == [[95, 96, 97, 98, 99], [96, 97, 98, 99, 100]]
    past = look("wide", namespace, offset=500)
    assert past["offset"] == 99 and past["cells"] == [[99], [100]]


def test_a_series_is_a_frame_of_one_column():
    prices = Series([1.5, 0.5, 2.5], index=["a", "b", "c"], name="price", dtype="float64")
    shown = look("prices", {"prices": prices}, sort="price")
    assert (shown["view"], shown["type"], shown["rows"], shown["column_count"]) == ("frame", "Series", 3, 1)
    assert shown["columns"] == [{"name": "price", "dtype": "float64"}]
    assert (shown["index"], shown["cells"]) == (["b", "a", "c"], [[0.5], [1.5], [2.5]])


def test_a_polars_frame_pages_and_sorts_like_a_pandas_one():
    frame = PolarsFrame(
        {"n": [row * 7 % 120 for row in range(120)], "label": [f"l{row}" for row in range(120)]},
        ["Int64", "String"],
    )
    namespace = {"frame": frame}
    page = look("frame", namespace, page=1)
    assert (page["view"], page["rows"], page["pages"], page["index_name"]) == ("frame", 120, 3, None)
    assert page["columns"] == [{"name": "n", "dtype": "Int64"}, {"name": "label", "dtype": "String"}]
    assert page["index"] == list(range(50, 100)) and page["cells"][0] == [50 * 7 % 120, "l50"]
    top = look("frame", namespace, sort="n", descending=True)
    assert [row[0] for row in top["cells"]][:3] == [119, 118, 117]
    assert top["index"][0] == 17 and top["cells"][0][1] == "l17"  # 17 * 7 % 120 == 119: its own row number
    assert look("frame", namespace, offset=1)["cells"][0] == ["l0"]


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
        assert helper.view(name, namespace=namespace) == helper.inspect(name, namespace=namespace)
    assert look("gone", namespace) == {"error": "no variable named 'gone'"}


# ---------------------------------------------------------------- the drawing


def test_a_frame_is_drawn_as_a_table_with_names_dtypes_index_and_shape():
    answer = drawn(look("people", {"people": people()}))
    lines = plain(answer.text).split("\n")
    assert lines[0] == "people  DataFrame  120 rows x 3 columns"
    assert re.fullmatch(r"│\s+│ name\s+│\s+age │\s+score │", lines[2])
    assert re.fullmatch(r"│ id\s+│ object\s+│ int64 │ float64 │", lines[3])
    assert re.fullmatch(r"│ r0\s+│ user 0\s+│\s+20 │\s+0 │", lines[5])
    assert re.fullmatch(r"│ r1\s+│ user 1\s+│\s+21 │\s+9.25 │", lines[6])  # numbers are set to the right
    assert re.fullmatch(r"│ r49\s+│ user 49\s+│\s+69 │\s+24 │", lines[54])
    assert lines[-1] == "rows 1-50 of 120" and len(lines) == 57
    assert (answer.id, answer.name, answer.error) == (7, "people", None)
    assert (answer.page, answer.pages, answer.offset, answer.shown, answer.column_count) == (0, 3, 0, 3, 3)
    assert answer.sortable == ["name", "age", "score"] and answer.sort is None


def test_the_sorted_column_carries_an_arrow_and_the_last_line_names_it():
    data = look("people", {"people": people()}, page=1, sort="score", descending=True)
    answer = drawn(data, page=1, sort="score", descending=True)
    lines = plain(answer.text).split("\n")
    assert "score ▼" in lines[2] and "age ▼" not in lines[2]
    assert lines[-1] == "rows 51-100 of 120 · sorted by score, descending"
    assert (answer.page, answer.sort, answer.descending) == (1, "score", True)
    rising = plain(drawn(look("people", {"people": people()}, sort="age")).text)
    assert "age ▲" in rising and "sorted by age, ascending" in rising


def test_the_columns_that_do_not_fit_wait_for_the_next_window():
    namespace = {"wide": wide()}
    answer = drawn(look("wide", namespace), width=60)
    text = plain(answer.text)
    assert 0 < answer.shown < 30 and answer.column_count == 30
    assert f"column_{answer.shown - 1}" in text and f"column_{answer.shown}" not in text
    assert text.endswith(f"rows 1-2 of 2 · columns 1-{answer.shown} of 30")
    following = drawn(look("wide", namespace, offset=answer.shown), width=60, offset=answer.shown)
    assert following.offset == answer.shown and f"column_{answer.shown} " in plain(following.text)
    assert f"columns {answer.shown + 1}-{answer.shown + following.shown} of 30" in plain(following.text)
    assert drawn(look("wide", namespace), width=400).shown == 30  # all of them, and no word about columns
    assert "columns 1-" not in plain(drawn(look("wide", namespace), width=400).text)
    long = {"frame": DataFrame({"text": ["x" * 40]}, index=["row"])}
    assert "│ row │ xxxxxxxxx… │" in plain(drawn(look("frame", long), width=20).text)  # the index stays whole


DRAWINGS = {
    "people": people(),
    "wide": wide(),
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
    assert {"1", "36", "90"} <= codes  # bold names, cyan dtypes, quiet borders


def test_the_text_of_a_cell_cannot_break_the_table_or_colour_it():
    def table(cell: str, column: str) -> str:
        frame = DataFrame({column: [cell, "plain"]}, index=["first\nrow", "second"])
        return drawn(look("frame", {"frame": frame})).text

    hostile, harmless = table("two\nlines \x1b[31mred\x07", "tab\tbed"), table("x", "y")
    assert hostile.count("\n") == harmless.count("\n")
    assert "\x1b[31m" not in hostile and "\x07" not in hostile
    assert r"two\nlines \x1b[31mred\x07" in plain(hostile)
    assert r"tab\tbed" in plain(hostile) and r"first\nrow" in plain(hostile)
    markup = drawn(look("frame", {"frame": DataFrame({"[bold]name[/bold]": [":smile: [red]x"]})})).text
    assert "[bold]name[/bold]" in plain(markup) and ":smile: [red]x" in plain(markup)  # no rich markup


def test_the_environment_of_the_server_does_not_change_the_drawing(monkeypatch):
    data = look("people", {"people": people()})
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
    assert (answer.pages, answer.column_count, answer.sortable) == (2, 50, []) and 0 < answer.shown < 40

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
    assert (answer.page, answer.pages, answer.shown, answer.sortable) == (0, 1, 0, [])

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


def test_a_view_that_stopped_shows_what_is_known_and_why():
    class Broken(DataFrame):
        __module__ = "pandas.core.frame"

        @property
        def iloc(self):
            raise RuntimeError("the frame is being written to")

    Broken.__name__ = "DataFrame"
    data = look("frame", {"frame": Broken({"a": [1]})})
    assert (
        "view" not in data and data["note"] == "the view stopped: RuntimeError: the frame is being written to"
    )
    text = plain(drawn(data).text)
    assert "frame: DataFrame (1 x 1)" in text and "note: the view stopped: RuntimeError" in text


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


async def test_the_kernel_is_asked_for_one_page_and_the_answer_is_drawn():
    namespace = {"people": people()}
    session = Session(look("people", namespace, page=2, sort="age", descending=True), state="busy")
    request = p.VarsViewMessage(id=3, name="people", width=80, page=2, offset=1, sort="age", descending=True)
    answer = await view_variable(session, request)
    assert session.calls == ["view('people', 2, 50, 1, 'age', True)"]  # busy, but it has a subshell
    assert answer.error is None and "rows 101-120 of 120" in plain(answer.text) and answer.id == 3
    # The call is the helper's own signature: evaluated as the kernel would, it gives the same page.
    again = eval(
        session.calls[0][:-1] + ", namespace=namespace)", {"view": helper.view, "namespace": namespace}
    )
    assert json.loads(again)["first"] == 100
    odd = p.VarsViewMessage(id=4, name="it's", width=80, sort='a"b')
    await view_variable(session, odd)
    assert session.calls[-1] == """view("it's", 0, 50, 0, 'a"b', False)"""


async def test_a_kernel_that_cannot_answer_now_says_so_in_one_line():
    request = p.VarsViewMessage(id=1, name="df", width=80)
    assert (await view_variable(None, request)).error == "No kernel is running."
    assert (await view_variable(Session({}, state="dead"), request)).error == "No kernel is running."
    assert (await view_variable(Session({}, state="starting"), request)).error == "The kernel is starting."

    waiting = Session({}, state="busy", has_subshell=False)
    answer = await view_variable(waiting, request)
    assert answer.error.startswith("The kernel is busy running a cell.") and waiting.calls == []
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
    odd = await view_variable(Session({"view": "frame", "name": "df", "type": "DataFrame"}), request)
    assert odd.error.startswith("Quire could not draw df: KeyError")


# ---------------------------------------------------------------- the messages


def test_the_request_and_the_answer_cross_the_wire():
    asked = p.CLIENT_MESSAGE.validate_json('{"t": "vars.view", "id": 3, "name": "df", "width": 96}')
    assert asked == p.VarsViewMessage(
        id=3, name="df", width=96, page=0, offset=0, sort=None, descending=False
    )
    full = p.VarsViewMessage(id=4, name="df", width=120, page=2, offset=8, sort="score", descending=True)
    assert p.CLIENT_MESSAGE.validate_json(full.model_dump_json()) == full
    for bad in ({"width": 19}, {"width": 401}, {"page": -1}, {"offset": -1}, {"name": "x" * 501}, {"id": -1}):
        with pytest.raises(ValidationError):
            p.CLIENT_MESSAGE.validate_python({"t": "vars.view", "id": 1, "name": "df", "width": 80, **bad})

    answer = drawn(look("people", {"people": people()}, sort="age"), sort="age")
    sent = json.loads(answer.model_dump_json())
    assert sent["t"] == "vars.view" and sent["text"] == answer.text and sent["error"] is None
    assert {key: sent[key] for key in ("id", "name", "page", "pages", "offset", "shown", "column_count")} == {
        "id": 7,
        "name": "people",
        "page": 0,
        "pages": 3,
        "offset": 0,
        "shown": 3,
        "column_count": 3,
    }
    assert (sent["sortable"], sent["sort"], sent["descending"]) == (["name", "age", "score"], "age", False)
    assert p.VarsView.model_validate(sent) == answer

import json
from pathlib import Path

import pytest

from quire.doc.model import Cell, Notebook
from quire.doc.ops import OutStream, apply
from quire.kernel.outputs import CellOutputs, DisplayRegistry, coalesce, resolve_carriage_returns

FIXTURES = Path(__file__).parent.parent / "fixtures" / "iopub"


def replay(name: str, *, merge: bool = False) -> Cell:
    """Feeds a recorded kernel message sequence through the reducer and applies the ops to a cell."""
    nb = Notebook(
        cells=[
            Cell(id="c", kind="code", outputs=[{"output_type": "stream", "name": "stdout", "text": "old"}])
        ]
    )
    reducer = CellOutputs("c", DisplayRegistry())
    ops = reducer.start()
    for message in json.loads((FIXTURES / f"{name}.json").read_text())["iopub"]:
        ops += reducer.handle(message["msg_type"], message["content"])
    for op in coalesce(ops) if merge else ops:
        apply(nb, op)
    return nb.cell("c")


def test_recorded_stream_keeps_stdout_and_stderr_apart():
    # ipykernel flushed both prints to stdout as one message, then stderr.
    cell = replay("stream")
    assert cell.execution_count is not None
    assert [(o["name"], o["text"]) for o in cell.outputs] == [
        ("stdout", "out 1\nout 2\n"),
        ("stderr", "err 1\n"),
    ]


@pytest.mark.parametrize("merge", [False, True])
def test_stream_merges_by_name_and_a_new_name_starts_a_new_output(merge):
    nb = Notebook(cells=[Cell(id="c", kind="code")])
    reducer = CellOutputs("c", DisplayRegistry())
    ops = []
    for name, text in [("stdout", "a"), ("stdout", "b\n"), ("stderr", "c"), ("stdout", "d")]:
        ops += reducer.handle("stream", {"name": name, "text": text})
    for op in coalesce(ops) if merge else ops:
        apply(nb, op)
    assert [(o["name"], o["text"]) for o in nb.cell("c").outputs] == [
        ("stdout", "ab\n"),
        ("stderr", "c"),
        ("stdout", "d"),
    ]


def test_execute_result():
    cell = replay("execute_result")
    assert cell.outputs == [
        {
            "output_type": "execute_result",
            "data": {"text/plain": "42"},
            "metadata": {},
            "execution_count": cell.execution_count,
        }
    ]


def test_display_update_rewrites_the_first_display():
    cell = replay("display_update")
    assert len(cell.outputs) == 1
    assert cell.outputs[0]["data"]["text/markdown"] == "v2"


@pytest.mark.parametrize("merge", [False, True])
def test_clear_output_wait_keeps_only_the_last_print(merge):
    cell = replay("clear_output_wait", merge=merge)
    assert [o["text"] for o in cell.outputs] == ["2\n"]


@pytest.mark.parametrize("merge", [False, True])
def test_carriage_return_progress_shows_the_last_state(merge):
    cell = replay("carriage_return", merge=merge)
    assert [o["text"] for o in cell.outputs] == ["3/3"]


def test_error_and_interrupt_keep_the_traceback():
    error = replay("error").outputs[0]
    assert (error["output_type"], error["ename"]) == ("error", "ZeroDivisionError")
    assert error["traceback"]
    assert replay("interrupt").outputs[0]["ename"] == "KeyboardInterrupt"


def test_image_result():
    assert "image/png" in replay("image").outputs[0]["data"]


def test_update_reaches_a_display_in_another_cell():
    registry = DisplayRegistry()
    first, second = CellOutputs("a", registry), CellOutputs("b", registry)
    first.handle(
        "display_data", {"data": {"text/plain": "v1"}, "metadata": {}, "transient": {"display_id": "d"}}
    )
    ops = second.handle(
        "update_display_data",
        {"data": {"text/plain": "v2"}, "metadata": {}, "transient": {"display_id": "d"}},
    )
    assert [(op.id, op.index, op.output["data"]["text/plain"]) for op in ops] == [("a", 0, "v2")]
    first.start()  # re-running the cell removes its displays
    assert second.handle("update_display_data", {"data": {}, "transient": {"display_id": "d"}}) == []


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("abc", "abc"),
        ("abc\rd", "dbc"),
        ("1/3\r2/3\r3/3", "3/3"),
        ("a\r\nb", "a\nb"),
        ("x\ry\nlong\rs", "y\nsong"),
    ],
)
def test_resolve_carriage_returns(raw, shown):
    assert resolve_carriage_returns(raw) == shown


def test_a_trailing_carriage_return_makes_the_next_write_overwrite():
    nb = Notebook(cells=[Cell(id="c", kind="code")])
    reducer = CellOutputs("c", DisplayRegistry())
    for chunk in ["epoch 1\n", "10%\r", "50%\r", "100%\n", "done"]:
        for op in reducer.handle("stream", {"name": "stdout", "text": chunk}):
            apply(nb, op)
    assert nb.cell("c").outputs[0]["text"] == "epoch 1\n100%\ndone"


def test_coalesce_merges_only_consecutive_writes_to_one_output():
    ops = [
        OutStream(id="c", index=0, keep=0, text="1/3"),
        OutStream(id="c", index=0, keep=0, text="2/3"),
        OutStream(id="c", index=0, keep=3, text="\nmore"),
        OutStream(id="c", index=1, keep=0, text="x"),
    ]
    assert coalesce(ops) == [
        OutStream(id="c", index=0, keep=0, text="2/3\nmore"),
        OutStream(id="c", index=1, keep=0, text="x"),
    ]

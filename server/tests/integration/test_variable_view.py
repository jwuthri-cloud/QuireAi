"""The Variables pane against a real kernel: a page asks the Room, the kernel reads one page of the
variable (filtered and sorted for a frame) or summarises a column, and the answer goes back to that page
only, with the number of its request.

The frame test needs pandas in the kernel's Python (the one running these tests): it skips without it."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from quire import protocol as p
from quire import table_protocol as tp
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.hub import Connection, Hub

from .fakes import QuietAgent, drain

pytestmark = pytest.mark.kernel

SETUP = 'settings = {"rate": 0.5, "steps": 10}\nnumbers = list(range(120))\n'
FRAME = (
    "import pandas as pd\n"
    "frame = pd.DataFrame({\n"
    '    "name": [f"user {row}" for row in range(1000)],\n'
    '    "score": [row * 37 % 101 for row in range(1000)],\n'
    '    "city": pd.Categorical(["Paris", "Lyon", "Nice", None][row % 4] for row in range(1000)),\n'
    "})\n"
)


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


async def answer_to(connection: Connection, kind: str, request: int) -> dict:
    """The message of this kind that answers this request, once it has arrived."""
    while True:
        message = json.loads(await asyncio.wait_for(connection.outbox.get(), 15))
        if message["t"] == kind and message["id"] == request:
            return message


def room_with(tmp_path: Path, cells: list[Cell]):
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells), None)
    hub = Hub(tmp_path, lambda room: QuietAgent())
    room = hub.room("nb.ipynb")
    asking, other = Connection(), Connection()
    room.join(asking)
    room.join(other)
    return hub, room, asking, other


async def test_a_page_gets_a_variable_of_the_kernel_drawn_and_paged(tmp_path):
    cells = [
        Cell(id="setup", kind="code", source=SETUP),
        Cell(id="slow", kind="code", source="import time\ntime.sleep(2)\ndel settings"),
    ]
    hub, room, asking, other = room_with(tmp_path, cells)

    await room.handle(asking, p.VarsViewMessage(id=1, name="settings", width=60))
    assert (await answer_to(asking, "vars.view", 1))["error"] == "No kernel is running."

    await asyncio.gather(*await room.run_cells(["setup"]))
    await room.handle(asking, p.VarsViewMessage(id=2, name="settings", width=60))
    settings = await answer_to(asking, "vars.view", 2)
    text = plain(settings["text"])
    assert "settings  dict  2 items" in text and re.search(r"│ rate\s+│ float │ 0.5\s+│", text)
    assert settings["table"] is None and max(len(line) for line in text.split("\n")) <= 60

    await room.handle(asking, p.VarsViewMessage(id=3, name="numbers", width=60, page=2))
    numbers = await answer_to(asking, "vars.view", 3)
    assert plain(numbers["text"]).endswith("items 101-120 of 120") and numbers["page"] == 2

    # A filter on what is not a frame: the kernel says so, and runs nothing of the request's text.
    attempt = tp.ColumnFilter(column="'); import os; ('", op="missing")
    await room.handle(asking, tp.VarsSummaryMessage(id=4, name="numbers", column="x", filters=[attempt]))
    refused = await answer_to(asking, "vars.summary", 4)
    assert refused["error"] == "numbers is not a pandas or polars DataFrame or a pandas Series."

    # The kernel answers on its subshell while a cell runs: the page does not wait for the cell.
    running = await room.run_cells(["slow"])
    await asyncio.sleep(0.5)
    await room.handle(asking, p.VarsViewMessage(id=5, name="settings", width=60))
    during = await answer_to(asking, "vars.view", 5)
    assert room.session.state == "busy" and room.executor.running == "slow"
    assert during["error"] is None and "2 items" in during["text"]
    await asyncio.gather(*running)

    await room.handle(asking, p.VarsViewMessage(id=6, name="settings", width=60))  # the cell deleted it
    gone = await answer_to(asking, "vars.view", 6)
    assert gone["error"] == "The kernel has no variable named 'settings'." and gone["text"] == ""
    assert [message for message in drain(other) if message["t"].startswith("vars.")] == []
    await hub.close()


async def test_a_frame_is_filtered_sorted_and_summarised_in_the_kernel(tmp_path):
    pytest.importorskip("pandas")
    hub, room, asking, other = room_with(tmp_path, [Cell(id="frame", kind="code", source=FRAME)])
    await asyncio.gather(*await room.run_cells(["frame"]))

    await room.handle(asking, p.VarsViewMessage(id=1, name="frame", width=60))
    first = await answer_to(asking, "vars.view", 1)
    table = first["table"]
    assert (first["text"], first["pages"], table["rows"], table["matched"]) == ("", 20, 1000, 1000)
    assert [(column["name"], column["kind"]) for column in table["described"]] == [
        ("name", "text"),
        ("score", "number"),
        ("city", "text"),
    ]
    assert table["cells"][1] == ["user 1", 37, "Lyon"] and table["index"][:3] == [0, 1, 2]

    conditions = [
        tp.ColumnFilter(column="score", op="ge", value="90"),
        tp.ColumnFilter(column="city", op="eq", value="Paris"),
    ]
    asked = p.VarsViewMessage(id=2, name="frame", width=60, sort="score", descending=True, filters=conditions)
    await room.handle(asking, asked)
    narrowed = (await answer_to(asking, "vars.view", 2))["table"]
    expected = sorted(
        (row for row in range(1000) if row * 37 % 101 >= 90 and row % 4 == 0),
        key=lambda row: row * 37 % 101,
        reverse=True,
    )
    assert narrowed["matched"] == len(expected) and narrowed["index"] == expected[:50]
    assert narrowed["filters"] == [condition.model_dump() for condition in conditions]
    assert (narrowed["sort"], narrowed["descending"], narrowed["problem"]) == ("score", True, None)

    await room.handle(asking, p.VarsViewMessage(id=3, name="frame", width=60, search="USER 99"))
    found = (await answer_to(asking, "vars.view", 3))["table"]
    assert found["index"] == [99, *range(990, 1000)] and found["matched"] == 11

    wrong = [tp.ColumnFilter(column="score", op="gt", value="lots")]
    await room.handle(asking, p.VarsViewMessage(id=4, name="frame", width=60, filters=wrong))
    refused = (await answer_to(asking, "vars.view", 4))["table"]
    assert (refused["problem"], refused["cells"]) == ("'lots' is not a number.", [])

    await room.handle(
        asking, tp.VarsSummaryMessage(id=5, name="frame", column="score", filters=conditions[1:])
    )
    summary = (await answer_to(asking, "vars.summary", 5))["summary"]
    paris = [row * 37 % 101 for row in range(1000) if row % 4 == 0]
    assert (summary["rows"], summary["missing"], summary["min"], summary["max"]) == (
        250,
        0,
        min(paris),
        max(paris),
    )
    assert sum(bar["count"] for bar in summary["histogram"]) == 250

    await room.handle(asking, tp.VarsSummaryMessage(id=6, name="frame", column="city"))
    cities = (await answer_to(asking, "vars.summary", 6))["summary"]
    assert (cities["missing"], cities["distinct"], len(cities["top"])) == (250, 3, 3)
    assert [message for message in drain(other) if message["t"].startswith("vars.")] == []
    await hub.close()

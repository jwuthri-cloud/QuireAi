"""The Variables pane against a real kernel: a page asks the Room, the kernel reads one page of the
variable, and the drawing goes back to that page only.

pandas is not installed here, so the frame is a stand-in with the attributes the helper reads."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from quire import protocol as p
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.hub import Connection, Hub

from .fakes import QuietAgent, drain

pytestmark = pytest.mark.kernel

SETUP = (Path(__file__).parent.parent / "fixtures" / "stand_ins.py").read_text() + (
    "\nframe = DataFrame(\n"
    '    {"name": [f"user {row}" for row in range(120)], "score": [row * 37 % 101 for row in range(120)]},\n'
    '    dtypes=["object", "int64"],\n'
    ")\n"
    'settings = {"rate": 0.5, "steps": 10}\n'
)


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


async def answer_to(connection: Connection, request: int) -> dict:
    """The `vars.view` that answers this request, once it has arrived."""
    while True:
        message = json.loads(await asyncio.wait_for(connection.outbox.get(), 15))
        if message["t"] == "vars.view" and message["id"] == request:
            return message


async def test_a_page_gets_a_variable_of_the_kernel_drawn_paged_and_sorted(tmp_path):
    cells = [
        Cell(id="setup", kind="code", source=SETUP),
        Cell(id="slow", kind="code", source="import time\ntime.sleep(2)\ndel settings"),
    ]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells), None)
    hub = Hub(tmp_path, lambda room: QuietAgent())
    room = hub.room("nb.ipynb")
    asking, other = Connection(), Connection()
    room.join(asking)
    room.join(other)

    await room.handle(asking, p.VarsViewMessage(id=1, name="frame", width=60))
    assert (await answer_to(asking, 1))["error"] == "No kernel is running."

    await asyncio.gather(*await room.run_cells(["setup"]))
    await room.handle(asking, p.VarsViewMessage(id=2, name="frame", width=60))
    first = await answer_to(asking, 2)
    text = plain(first["text"])
    assert text.startswith("frame  DataFrame  120 rows x 2 columns\n") and text.endswith("\nrows 1-50 of 120")
    assert re.search(r"│\s+│ name\s+│ score │\n│\s+│ object\s+│ int64 │\n", text)
    assert re.search(r"│\s+1 │ user 1\s+│\s+37 │\n", text) and "user 50 " not in text
    assert max(len(line) for line in text.split("\n")) <= 60 and "\x1b[36mint64" in first["text"]
    assert (first["page"], first["pages"], first["shown"], first["sortable"]) == (0, 3, 2, ["name", "score"])

    by_score = p.VarsViewMessage(id=3, name="frame", width=60, page=2, sort="score", descending=True)
    await room.handle(asking, by_score)
    last = await answer_to(asking, 3)
    lowest = sorted(range(120), key=lambda row: row * 37 % 101, reverse=True)[100]
    rows = plain(last["text"]).split("\n")
    assert re.fullmatch(rf"│\s+{lowest} │ user {lowest}\s+│\s+{lowest * 37 % 101} │", rows[5])
    assert rows[-1] == "rows 101-120 of 120 · sorted by score, descending" and len(rows) == 5 + 20 + 2
    assert (last["page"], last["sort"], last["descending"]) == (2, "score", True)

    await room.handle(asking, p.VarsViewMessage(id=4, name="settings", width=60))
    settings = plain((await answer_to(asking, 4))["text"])
    assert "settings  dict  2 items" in settings and re.search(r"│ rate\s+│ float │ 0.5\s+│", settings)

    # The kernel answers on its subshell while a cell runs: the page does not wait for the cell.
    running = await room.run_cells(["slow"])
    await asyncio.sleep(0.5)
    await room.handle(asking, p.VarsViewMessage(id=5, name="frame", width=60))
    during = await answer_to(asking, 5)
    assert room.session.state == "busy" and room.executor.running == "slow"
    assert during["error"] is None and "rows 1-50 of 120" in during["text"]
    await asyncio.gather(*running)

    await room.handle(asking, p.VarsViewMessage(id=6, name="settings", width=60))  # the cell deleted it
    gone = await answer_to(asking, 6)
    assert gone["error"] == "The kernel has no variable named 'settings'." and gone["text"] == ""
    assert [message for message in drain(other) if message["t"] == "vars.view"] == []
    await hub.close()

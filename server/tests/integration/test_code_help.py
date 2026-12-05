"""Completion and inspection against a real kernel: a page asks the Room, IPython answers about the live
objects, and the answer goes back to that page only. A running cell does not hold it up."""

import asyncio
import json
import re

import pytest

from quire import protocol as p
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.hub import Connection, Hub

from .fakes import QuietAgent, drain

pytestmark = pytest.mark.kernel

SETUP = (
    "class Model:\n"
    "    def fit(self, data, epochs=3):\n"
    '        """Fits the model to the data."""\n'
    "\n"
    "    learning_rate = 0.1\n"
    "\n"
    "model = Model()\n"
    'settings = {"rate": 0.5, "steps": 10}\n'
)


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


async def answer_to(connection: Connection, kind: str, request: int) -> dict:
    """The answer of this kind to this request, once it has arrived."""
    while True:
        message = json.loads(await asyncio.wait_for(connection.outbox.get(), 15))
        if message["t"] == kind and message["id"] == request:
            return message


async def test_a_page_gets_completions_and_docs_from_the_live_kernel(tmp_path):
    cells = [
        Cell(id="setup", kind="code", source=SETUP),
        Cell(id="slow", kind="code", source="import time\ntime.sleep(3)"),
    ]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells), None)
    hub = Hub(tmp_path, lambda room: QuietAgent())
    room = hub.room("nb.ipynb")
    asking, other = Connection(), Connection()
    room.join(asking)
    room.join(other)

    # No kernel: an empty answer, and no kernel starts because the user typed.
    await room.handle(asking, p.CompleteRequest(id=1, code="mod", cursor=3))
    empty = {"t": "complete", "id": 1, "start": 3, "end": 3, "matches": []}
    assert await answer_to(asking, "complete", 1) == empty
    await room.handle(asking, p.InspectRequest(id=2, code="len", cursor=3))
    assert (await answer_to(asking, "inspect", 2))["found"] is False
    assert room.session is None

    await asyncio.gather(*await room.run_cells(["setup"]))

    # The completer knows the attributes of a live object, with their kind.
    code = "x = 1\nmodel.f"
    await room.handle(asking, p.CompleteRequest(id=3, code=code, cursor=len(code)))
    attributes = await answer_to(asking, "complete", 3)
    assert (attributes["start"], attributes["end"]) == (len(code) - 1, len(code))
    fit = next(match for match in attributes["matches"] if match["text"] == "fit")
    assert fit["type"] == "function" and fit["signature"] == "(data, epochs=3)"

    # Cursor positions count code points: an emoji before the cursor is one, not two as in JavaScript.
    code = 's = "🙂"; settings["r'
    await room.handle(asking, p.CompleteRequest(id=4, code=code, cursor=len(code)))
    keys = await answer_to(asking, "complete", 4)
    assert keys["end"] == len(code) and any(match["text"].startswith("rate") for match in keys["matches"])
    assert code[keys["start"] : keys["end"]] in ("r", '"r')

    code = "model.fit"
    await room.handle(asking, p.InspectRequest(id=5, code=code, cursor=len(code)))
    docs = await answer_to(asking, "inspect", 5)
    assert docs["found"] is True and "\x1b[" in docs["text"]
    text = plain(docs["text"])
    assert "model.fit(data, epochs=3)" in text and "Fits the model to the data." in text

    # The kernel answers on its subshell while a cell runs.
    running = await room.run_cells(["slow"])
    await asyncio.sleep(0.5)
    assert room.session.state == "busy" and room.session.has_subshell
    code = "model.learn"
    await room.handle(asking, p.CompleteRequest(id=6, code=code, cursor=len(code)))
    await room.handle(asking, p.InspectRequest(id=7, code="model", cursor=5))
    during = await answer_to(asking, "complete", 6)
    assert [match["text"] for match in during["matches"]] == ["learning_rate"]
    assert "Model" in plain((await answer_to(asking, "inspect", 7))["text"])
    assert room.executor.running == "slow"
    await asyncio.gather(*running)

    assert [message for message in drain(other) if message["t"] in ("complete", "inspect")] == []
    await hub.close()

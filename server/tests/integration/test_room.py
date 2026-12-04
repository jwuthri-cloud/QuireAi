"""The Room with a real kernel and fake browser connections."""

import asyncio

import nbformat
import pytest

from quire import protocol as p
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.doc.ops import CellInsert, CellSource
from quire.hub import Connection, Hub, NotebookPathError

from .fakes import PLAIN_OUTPUT, QuietAgent, drain

pytestmark = pytest.mark.kernel


def make_hub(tmp_path, *sources: str) -> Hub:
    cells = [Cell(id=f"c{i}", kind="code", source=source) for i, source in enumerate(sources)]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells, metadata=PLAIN_OUTPUT), None)
    return Hub(tmp_path, lambda room: QuietAgent())


def of(messages: list[dict], kind: str) -> list[dict]:
    return [message for message in messages if message["t"] == kind]


async def test_edits_are_echoed_with_an_ack_and_stale_edits_are_rejected(tmp_path):
    hub = make_hub(tmp_path, "x = 1")
    room = hub.room("nb.ipynb")
    first, second = Connection(), Connection()
    room.join(first)
    room.join(second)
    snapshot = drain(first)[0]
    assert snapshot["t"] == "snapshot" and snapshot["conn"] == first.id and snapshot["rev"] == 0
    assert [cell["source"] for cell in snapshot["cells"]] == ["x = 1"]
    assert snapshot["runtime"]["kernel"]["state"] == "off" and snapshot["agent"]["available"] is False
    drain(second)

    edit = p.EditMessage(id="e1", ops=[CellSource(id="c0", source="x = 2")], base={"c0": 0})
    await room.handle(first, edit)
    for connection in (first, second):
        ops = of(drain(connection), "ops")[0]
        assert (ops["rev"], ops["origin"], ops["actor"], ops["ack"]) == (1, "user", first.id, "e1")
        assert ops["ops"] == [{"type": "cell.source", "id": "c0", "source": "x = 2"}]

    stale = p.EditMessage(id="e2", ops=[CellSource(id="c0", source="x = 3")], base={"c0": 0})
    await room.handle(second, stale)
    reject = of(drain(second), "reject")[0]
    assert reject["id"] == "e2" and "changed since" in reject["reason"]
    assert reject["cells"][0]["source"] == "x = 2" and reject["cells"][0]["rev"] == 1
    assert of(drain(first), "ops") == []

    await room.handle(first, p.LeaseMessage(cell="c0", held=True))
    held = p.EditMessage(id="e3", ops=[CellSource(id="c0", source="x = 4")], base={"c0": 1})
    await room.handle(second, held)
    assert "edited elsewhere" in of(drain(second), "reject")[0]["reason"]
    room.leave(first)  # closing the tab frees the cell
    await room.handle(second, held)
    assert room.store.nb.cell("c0").source == "x = 4"
    await hub.close()


async def test_running_cells_streams_outputs_and_runtime(tmp_path):
    hub = make_hub(tmp_path, "data = [1, 2, 3]\nprint(sum(data))", "total = sum(data)\ntotal")
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    await room.handle(tab, p.ExecMessage(cells=["c0", "c1"]))
    await asyncio.gather(*room._tasks) if room._tasks else None
    while room.executor.running or room.executor.queued or room._tasks:
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.05)
    messages = drain(tab)

    kernel_ops = [
        op for message in of(messages, "ops") if message["origin"] == "kernel" for op in message["ops"]
    ]
    assert {"type": "out.clear", "id": "c0"} in kernel_ops
    assert room.store.nb.cell("c0").outputs[0]["text"] == "6\n"
    assert room.store.nb.cell("c1").outputs[0]["data"]["text/plain"] == "6"

    runtimes = [message["runtime"] for message in of(messages, "runtime")]
    assert any(
        r["kernel"]["state"] == "busy" and r["running"] == "c0" and r["queued"] == ["c1"] for r in runtimes
    )
    last = runtimes[-1]
    assert (
        last["kernel"]["state"] == "idle"
        and last["kernel"]["source"] == "builtin"
        and last["running"] is None
    )
    assert {(v["name"], v["type"], v["cell"]) for v in last["variables"]} == {
        ("data", "list", "c0"),
        ("total", "int", "c1"),
    }
    assert last["stale"] == []

    await room.handle(
        tab, p.EditMessage(id="e", ops=[CellSource(id="c0", source="data = [5]")], base={"c0": 0})
    )
    await room.handle(tab, p.ExecMessage(cells=["c0"]))
    while room.executor.running or room.executor.queued:
        await asyncio.sleep(0.05)
    assert room.runtime().stale == ["c1"]  # c1 read `data` before c0 rebound it

    await room.handle(tab, p.KernelMessage(action="restart"))
    assert room.runtime().variables == [] and room.runtime().stale == []
    await hub.close()


async def test_autosave_external_change_and_reload(tmp_path, monkeypatch):
    monkeypatch.setattr("quire.hub.SAVE_DELAY", 0.05)
    hub = make_hub(tmp_path, "x = 1")
    path = tmp_path / "nb.ipynb"
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    await room.handle(
        tab,
        p.EditMessage(
            id="e1", ops=[CellInsert(index=1, cell=Cell(id="new", kind="markdown", source="# hi"))]
        ),
    )
    assert room.runtime().dirty
    await asyncio.sleep(0.15)
    assert not room.runtime().dirty
    saved = nbformat.read(path, as_version=4)
    nbformat.validate(saved)
    assert [cell.source for cell in saved.cells] == ["x = 1", "# hi"]

    other = nbformat.read(path, as_version=4)  # another program changes the file
    other.cells[0].source = "x = 'from outside'"
    nbformat.write(other, path)
    await room.handle(
        tab, p.EditMessage(id="e2", ops=[CellSource(id="new", source="# mine")], base={"new": 0})
    )
    await asyncio.sleep(0.15)
    assert room.runtime().external_change and room.runtime().dirty
    assert nbformat.read(path, as_version=4).cells[0].source == "x = 'from outside'"  # not overwritten

    drain(tab)
    await room.handle(tab, p.ReloadMessage())
    snapshot = of(drain(tab), "snapshot")[0]
    assert (
        snapshot["cells"][0]["source"] == "x = 'from outside'" and not snapshot["runtime"]["external_change"]
    )

    await room.handle(tab, p.EditMessage(id="e3", ops=[CellSource(id="c0", source="x = 3")], base={"c0": 0}))
    await room.handle(tab, p.SaveMessage(overwrite=True))
    assert nbformat.read(path, as_version=4).cells[0].source == "x = 3"
    await hub.close()


def test_paths_outside_the_root_are_refused(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    hub = make_hub(root, "x = 1")
    ipynb.write(tmp_path / "secret.ipynb", Notebook(cells=[]), None)
    (root / "secret.ipynb").symlink_to(tmp_path / "secret.ipynb")
    (root / "same.ipynb").symlink_to(root / "nb.ipynb")
    bad = ("../secret.ipynb", "/etc/passwd", str(root / "nb.ipynb"), "sub/../nb.ipynb", "secret.ipynb")
    for path in (*bad, "nb.txt", "missing.ipynb", "nb\0.ipynb"):
        with pytest.raises(NotebookPathError):
            hub.room(path)
    # One room per notebook, however the path names it.
    assert hub.room("./nb.ipynb") is hub.room("nb.ipynb") is hub.room("same.ipynb")


async def test_each_notebook_keeps_its_own_kernel_with_no_page_open(tmp_path):
    hub = make_hub(tmp_path, "import os\nname = 'first'\nos.getpid()")
    (tmp_path / "sub").mkdir()
    cells = [Cell(id="d0", kind="code", source="import os\nname = 'second'\nos.getpid()")]
    ipynb.write(tmp_path / "sub" / "other.ipynb", Notebook(cells=cells), None)
    first, second = hub.room("nb.ipynb"), hub.room("sub/other.ipynb")
    assert first is not second and hub.kernels() == {}

    async def run(room, cell_id: str) -> str:
        tab = Connection()
        room.join(tab)
        await asyncio.gather(*await room.run_cells([cell_id]))
        room.leave(tab)  # the tab closes while nothing runs: the room and its kernel stay
        return room.store.nb.cell(cell_id).outputs[0]["data"]["text/plain"]

    pids = {await run(first, "c0"), await run(second, "d0")}
    assert len(pids) == 2  # two kernel processes
    assert hub.kernels() == {"nb.ipynb": "idle", "sub/other.ipynb": "idle"}
    assert hub.room("nb.ipynb") is first and first.connections == {}

    # A page that comes back finds the same kernel, its variables and the outputs.
    tab = Connection()
    first.join(tab)
    snapshot = drain(tab)[0]
    assert snapshot["runtime"]["kernel"]["state"] == "idle"
    assert snapshot["cells"][0]["outputs"][0]["data"]["text/plain"] in pids
    assert await first.session.evaluate("__import__('json').dumps(name)") == "first"

    # Shutting one kernel down leaves the other alone; the next run starts a new kernel.
    await first.handle(tab, p.KernelMessage(action="shutdown"))
    assert first.session is None and first.runtime().kernel.state == "off" and first.runtime().variables == []
    assert hub.kernels() == {"sub/other.ipynb": "idle"}
    assert await second.session.evaluate("__import__('json').dumps(name)") == "second"
    await first.handle(tab, p.KernelMessage(action="shutdown"))  # nothing to shut down: no error
    restarted = await run(first, "c0")
    assert restarted not in pids and hub.kernels()["nb.ipynb"] == "idle"
    await hub.close()

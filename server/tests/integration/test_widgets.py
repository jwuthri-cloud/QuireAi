"""Widgets against a real kernel, through the Room and fake browser connections.

ipywidgets is not installed here. The kernel opens `jupyter.widget` comms by hand with the `comm`
package and sends the messages ipywidgets sends."""

import asyncio
import base64
import json
import signal
from typing import Any

import pytest

from quire import protocol as p
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.hub import Connection, Hub, Room

from .fakes import PLAIN_OUTPUT, QuietAgent

pytestmark = pytest.mark.kernel

# A slider with a binary value, and what ipywidgets 8 does with a front end's update: it echoes it.
SLIDER = """
from comm import create_comm

def widget(state, **binary):
    data = {"state": state, "buffer_paths": [[key] for key in binary]}
    return create_comm(
        target_name="jupyter.widget", data=data, buffers=list(binary.values()), metadata={"version": "2.1.0"}
    )

def update(comm, **state):
    comm.send({"method": "update", "state": state, "buffer_paths": []})

controls = {"_model_module": "@jupyter-widgets/controls", "_model_module_version": "2.0.0"}
state = {**controls, "_model_name": "IntSliderModel", "value": 3, "icon": None}
slider = widget(state, icon=b"\\x00\\x01\\xff")
got = []

def on_message(message):
    data = message["content"]["data"]
    got.append({"data": data, "buffers": [bytes(buffer).decode() for buffer in message["buffers"]]})
    if data["method"] == "update":
        slider.send({"method": "echo_update", "state": data["state"], "buffer_paths": []})

slider.on_msg(on_message)
create_comm(target_name="some.other.library", data={})
slider.comm_id
"""

# What `with out:` does in ipywidgets: the Output model names the request whose output it wants.
CAPTURE = """
import sys
out = widget(
    {"_model_module": "@jupyter-widgets/output", "_model_name": "OutputModel", "msg_id": "", "outputs": []}
)
synced = []
out.on_msg(lambda message: synced.append(message["content"]["data"]))
print("before")
sys.stdout.flush()
update(out, msg_id=get_ipython().kernel.get_parent()["header"]["msg_id"])
print("captured")
display({"text/plain": "shown"}, raw=True)
sys.stdout.flush()
update(out, msg_id="")
print("after")
out.comm_id
"""


class Page:
    """One browser tab: a connection, and every message it got so far."""

    def __init__(self, room: Room) -> None:
        self.connection = Connection()
        self.seen: list[dict[str, Any]] = []
        room.join(self.connection)

    async def next(self, kind: str) -> dict[str, Any]:
        """The next message of this kind, once it has arrived."""
        while True:
            message = json.loads(await asyncio.wait_for(self.connection.outbox.get(), 15))
            self.seen.append(message)
            if message["t"] == kind:
                return message

    def all(self, kind: str) -> list[dict[str, Any]]:
        while not self.connection.outbox.empty():
            self.seen.append(json.loads(self.connection.outbox.get_nowait()))
        return [message for message in self.seen if message["t"] == kind]


def open_room(tmp_path, **sources: str) -> Room:
    cells = [Cell(id=cell_id, kind="code", source=source) for cell_id, source in sources.items()]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells, metadata=PLAIN_OUTPUT), None)
    return Hub(tmp_path, lambda room: QuietAgent()).room("nb.ipynb")


async def run(room: Room, cell_id: str) -> str:
    """Runs a cell and returns its result as text."""
    results = await asyncio.gather(*await room.run_cells([cell_id]))
    assert results[0].status == "ok", room.store.nb.cell(cell_id).outputs
    return room.store.nb.cell(cell_id).outputs[-1]["data"]["text/plain"].strip("'")


async def in_kernel(room: Room, expression: str) -> Any:
    return await room.session.evaluate(f"__import__('json').dumps({expression})")


async def test_a_widget_of_the_kernel_reaches_every_page_and_a_page_reaches_the_kernel(tmp_path):
    room = open_room(tmp_path, make=SLIDER, move="update(slider, value=9)", close="slider.close()")
    first = Page(room)
    slider = await run(room, "make")

    opened = first.all("widget.open")
    assert [message["model"]["id"] for message in opened] == [slider]  # the other library's comm is not one
    model = opened[0]["model"]
    assert model["state"]["value"] == 3 and model["buffer_paths"] == [["icon"]]
    assert base64.b64decode(model["buffers"][0]) == b"\x00\x01\xff"

    second = Page(room)  # a page that opens later starts with the live models
    assert (await second.next("snapshot"))["widgets"] == [model]

    # The user moves the slider on the first page.
    change = p.WidgetStateChange(state={"value": 8})
    await room.handle(first.connection, p.WidgetMessage(id="m1", comm=slider, data=change))
    assert (await first.next("widget.idle"))["id"] == "m1"  # the kernel has handled it
    assert await in_kernel(room, "got") == [
        {"data": {"method": "update", "state": {"value": 8}, "buffer_paths": []}, "buffers": []}
    ]
    for page in (first, second):
        updates = page.all("widget.update")
        assert [(u["comm"], u["state"], u["echo"]) for u in updates] == [(slider, {"value": 8}, "m1")]
    assert second.all("widget.idle") == []
    assert room.session.widgets.models[slider].state["value"] == 8

    # A click, with a binary value: an event, sent to the kernel only.
    click = p.WidgetEvent(content={"event": "click"})
    raw = base64.b64encode(b"raw bytes").decode()
    await room.handle(second.connection, p.WidgetMessage(id="m2", comm=slider, data=click, buffers=[raw]))
    await second.next("widget.idle")
    assert (await in_kernel(room, "got"))[1] == {
        "data": {"method": "custom", "content": {"event": "click"}},
        "buffers": ["raw bytes"],
    }
    assert len(first.all("widget.update")) == 1

    # The kernel moves the slider.
    await run_plain(room, "move")
    for page in (first, second):
        assert [(u["state"], u["echo"]) for u in page.all("widget.update")][-1] == ({"value": 9}, None)
    third = Page(room)
    assert (await third.next("snapshot"))["widgets"][0]["state"]["value"] == 9

    # A message for a model that does not exist is dropped; one over the size limit is refused aloud.
    await room.handle(first.connection, p.WidgetMessage(id="m3", comm="no-such-model", data=click))
    large = base64.b64encode(b"x" * (5 * 1024 * 1024 + 1)).decode()
    await room.handle(first.connection, p.WidgetMessage(id="m4", comm=slider, data=click, buffers=[large]))
    assert "What the widget sent is 5.0 MB" in (await first.next("error"))["message"]
    assert (await first.next("widget.idle"))["id"] == "m4"  # the widget does not wait for the kernel
    assert len(await in_kernel(room, "got")) == 2

    # The kernel closes the model, as tqdm does with a bar that is not kept.
    await run_plain(room, "close")
    for page in (first, second, third):
        assert page.all("widget.close") == [{"t": "widget.close", "comm": slider}]
    late = await Page(room).next("snapshot")
    assert (late["widgets"], late["widgets_closed"]) == ([], [slider])

    await room.handle(first.connection, p.KernelMessage(action="restart"))
    for page in (first, second, third):
        assert page.all("widget.clear") == [{"t": "widget.clear"}]
    assert room.session.widgets.models == {}
    fresh = await Page(room).next("snapshot")
    assert (fresh["widgets"], fresh["widgets_closed"]) == ([], [])
    await room.close()


async def run_plain(room: Room, cell_id: str) -> None:
    results = await asyncio.gather(*await room.run_cells([cell_id]))
    assert results[0].status == "ok", room.store.nb.cell(cell_id).outputs


async def test_an_output_widget_takes_the_output_of_its_request_out_of_the_cell(tmp_path):
    room = open_room(tmp_path, make=SLIDER, capture=CAPTURE)
    page = Page(room)
    await run(room, "make")
    out = await run(room, "capture")

    cell = room.store.nb.cell("capture")
    assert [output.get("text") for output in cell.outputs[:-1]] == ["before\nafter\n"]
    captured = [
        {"output_type": "stream", "name": "stdout", "text": "captured\n"},
        {"output_type": "display_data", "data": {"text/plain": "shown"}, "metadata": {}},
    ]
    assert room.session.widgets.models[out].state["outputs"] == captured
    updates = [message["state"] for message in page.all("widget.update") if message["comm"] == out]
    assert updates == [{"msg_id": updates[0]["msg_id"]}, {"outputs": captured}, {"msg_id": ""}]
    assert updates[0]["msg_id"]  # the id of the request that ran the cell

    # The front end owns `outputs`: the kernel was sent them, once it was free again.
    async with asyncio.timeout(10):
        while not (synced := await in_kernel(room, "synced")):
            await asyncio.sleep(0.05)
    assert synced == [{"method": "update", "state": {"outputs": captured}, "buffer_paths": []}]
    assert (await Page(room).next("snapshot"))["widgets"][-1]["state"]["outputs"] == captured
    await room.close()


# What `anywidget.AnyWidget` opens, with front-end code the size of Plotly's (over 5 MB), and what
# anywidget's `experimental.invoke` gets back from a command: a custom message with a binary value.
ANYWIDGET = """
esm = "export default { render() {} };" + "//" + "x" * (6 * 1024 * 1024)
counter = widget({
    "_model_module": "anywidget", "_model_module_version": "~0.11.*", "_model_name": "AnyModel",
    "_view_module": "anywidget", "_view_module_version": "~0.11.*", "_view_name": "AnyView",
    "_anywidget_id": "__main__.Counter", "_esm": esm, "_css": "", "count": 0,
})
counter.on_msg(lambda message: counter.send(
    {"method": "custom", "content": {"kind": "anywidget-command-response", "response": "pong"}},
    buffers=[b"\\x00\\x01"],
))
counter.comm_id
"""


async def test_an_anywidget_brings_its_front_end_code_over_the_message_limit(tmp_path):
    room = open_room(tmp_path, make=SLIDER, counter=ANYWIDGET)
    page = Page(room)
    await run(room, "make")
    counter = await run(room, "counter")
    opened = [message["model"] for message in page.all("widget.open") if message["model"]["id"] == counter]
    assert len(opened[0]["state"]["_esm"]) > 6 * 1024 * 1024 and page.all("error") == []
    assert (await Page(room).next("snapshot"))["widgets"][-1]["state"]["_esm"] == opened[0]["state"]["_esm"]

    command = p.WidgetEvent(content={"kind": "anywidget-command", "name": "ping", "msg": None})
    await room.handle(page.connection, p.WidgetMessage(id="c1", comm=counter, data=command))
    custom = await page.next("widget.custom")
    assert custom["content"] == {"kind": "anywidget-command-response", "response": "pong"}
    assert base64.b64decode(custom["buffers"][0]) == b"\x00\x01"
    await room.close()


async def test_the_models_go_when_the_kernel_dies(tmp_path):
    room = open_room(tmp_path, make=SLIDER)
    page = Page(room)
    slider = await run(room, "make")
    assert list(room.session.widgets.models) == [slider]

    await room.session._km.signal_kernel(signal.SIGKILL)
    async with asyncio.timeout(10):
        while room.session.state != "dead":
            await asyncio.sleep(0.1)
    assert room.session.widgets.models == {} and page.all("widget.clear") == [{"t": "widget.clear"}]
    change = p.WidgetStateChange(state={"value": 1})
    await room.handle(page.connection, p.WidgetMessage(id="late", comm=slider, data=change))  # dropped
    assert page.all("error") == []
    await room.close()

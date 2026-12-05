"""Debugging a cell through the Room, with a real kernel and Quire's helper (rich output on)."""

import asyncio
import json
from collections.abc import Callable

import pytest
import uvicorn
import websockets

from quire import protocol as p
from quire.agent.prompt import PromptStore
from quire.app import create_app
from quire.auth import Access
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.hub import Connection, Hub, Room
from quire.kernel.debugger import DebugError

from .fakes import QuietAgent, drain
from .test_app import free_port, login

pytestmark = pytest.mark.kernel

DEFINE = "def double(x):\n    y = x * 2\n    return y\n"
USE = "a = 20\nb = double(a)\nprint(b)\nc = a + b\nc\n"


async def until(condition: Callable[[], bool], timeout: float = 20) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.02)


def open_room(tmp_path, *sources: str) -> tuple[Hub, Room, Connection]:
    cells = [Cell(id=f"c{i}", kind="code", source=source) for i, source in enumerate(sources)]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells), None)
    hub = Hub(tmp_path, lambda room: QuietAgent())
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    return hub, room, tab


async def run(room: Room, tab: Connection, *cells: str) -> None:
    await room.handle(tab, p.ExecMessage(cells=list(cells)))
    await until(
        lambda: room.executor is not None and room.executor.running is None and not room.executor.queued
    )


async def debug(room: Room, tab: Connection, cell: str, breakpoints: dict[str, list[int]]) -> None:
    await room.handle(tab, p.DebugStartMessage(cell=cell, breakpoints=breakpoints))


async def paused_at(room: Room, stop: int) -> p.DebugState:
    """Waits for the `stop`-th stop of the session."""
    await until(lambda: room.debugger.state is not None and room.debugger.state.stop >= stop)
    assert room.debugger.state is not None and room.debugger.state.paused
    return room.debugger.state


def places(state: p.DebugState) -> list[tuple[str | None, str, int]]:
    return [(frame.cell, frame.name, frame.line) for frame in state.frames]


async def step(room: Room, tab: Connection, action: str) -> None:
    await room.handle(tab, p.DebugStepMessage(action=action))


async def ended(room: Room) -> None:
    await until(lambda: room.debugger.state is None and room.executor.running is None)


def texts(room: Room, cell: str) -> list[str]:
    return [output.get("text") or output["data"]["text/plain"] for output in room.store.nb.cell(cell).outputs]


async def test_a_cell_stops_at_its_breakpoint_steps_into_another_cell_and_runs_to_its_end(tmp_path):
    hub, room, tab = open_room(tmp_path, DEFINE, USE)
    await run(room, tab, "c0", "c1")
    plain = texts(room, "c1")  # the outputs of a run without the debugger

    await debug(room, tab, "c1", {"c1": [2]})
    state = await paused_at(room, 1)
    assert places(state) == [("c1", "<module>", 2)] and state.reason == "breakpoint"
    runtime = room.runtime()
    assert runtime.kernel.state == "paused" and runtime.running == "c1" and runtime.debug == state
    second = Connection()  # another tab of the notebook sees the same session
    room.join(second)
    assert drain(second)[0]["runtime"]["debug"]["frames"][0]["line"] == 2

    scopes = await room.debugger.variables(state.frames[0].id, None)
    assert [scope.name for scope in scopes] == ["Locals", "Globals"]
    names = {item.name: item for item in await room.debugger.variables(None, scopes[0].ref)}
    assert names["a"].value == "20" and names["a"].type == "int"
    assert (await room.debugger.evaluate(state.frames[0].id, "a * 3")).value == "60"
    with pytest.raises(DebugError, match="NameError: name 'missing_name' is not defined"):
        await room.debugger.evaluate(state.frames[0].id, "missing_name + 1")
    await until(lambda: any(v.name == "a" for v in room.runtime().variables))  # read on a subshell

    await step(room, tab, "stepIn")  # into the function that the first cell defined
    assert places(await paused_at(room, 2)) == [("c0", "double", 2), ("c1", "<module>", 2)]
    await step(room, tab, "stepOut")
    assert places(await paused_at(room, 3)) == [("c1", "<module>", 2)]
    await step(room, tab, "next")
    assert places(await paused_at(room, 4)) == [("c1", "<module>", 3)]
    await step(room, tab, "stepIn")  # `print` is Quire's helper: the step goes over it
    assert places(await paused_at(room, 5)) == [("c1", "<module>", 4)]
    await step(room, tab, "continue")
    await ended(room)
    assert texts(room, "c1") == plain
    assert room.runtime().kernel.state == "idle" and room.runtime().debug is None
    await hub.close()


async def test_a_breakpoint_in_a_function_of_an_earlier_cell_and_one_set_while_paused(tmp_path):
    hub, room, tab = open_room(tmp_path, DEFINE, USE)
    await run(room, tab, "c0")
    await debug(room, tab, "c1", {"c0": [3]})
    state = await paused_at(room, 1)
    assert places(state) == [("c0", "double", 3), ("c1", "<module>", 2)]
    assert state.breakpoints == {"c0": [3]}

    await room.handle(tab, p.DebugBreakpointsMessage(cell="c1", lines=[4]))
    await until(lambda: room.debugger.state is not None and "c1" in room.debugger.state.breakpoints)
    assert room.debugger.state.breakpoints == {"c0": [3], "c1": [4]}
    await step(room, tab, "continue")
    assert places(await paused_at(room, 2)) == [("c1", "<module>", 4)]
    await step(room, tab, "continue")
    await ended(room)
    assert room.store.nb.cell("c1").outputs[-1]["output_type"] == "execute_result"
    await hub.close()


async def test_with_no_breakpoint_the_run_pauses_on_the_first_line_and_runs_after_it_wait(tmp_path):
    hub, room, tab = open_room(tmp_path, "# a comment\n\nx = 1\ny = x + 1\n", "z = 3")
    await debug(room, tab, "c0", {})
    state = await paused_at(room, 1)
    assert places(state) == [("c0", "<module>", 3)] and state.breakpoints == {}

    await room.handle(tab, p.ExecMessage(cells=["c1"]))  # waits in the queue behind the paused run
    await asyncio.sleep(0.3)
    assert room.runtime().queued == ["c1"] and room.store.nb.cell("c1").execution_count is None
    await step(room, tab, "continue")
    await until(lambda: room.store.nb.cell("c1").execution_count is not None)
    await ended(room)
    await until(lambda: {"x", "y", "z"} <= {variable.name for variable in room.runtime().variables})
    await hub.close()


async def test_stop_and_interrupt_end_the_session_and_the_run(tmp_path):
    hub, room, tab = open_room(tmp_path, "for i in range(3):\n    print(i)\nprint('end')\n")
    for action in ("stop", "interrupt"):
        await debug(room, tab, "c0", {"c0": [2]})
        await paused_at(room, 1)
        if action == "stop":
            await step(room, tab, "stop")
        else:
            await room.handle(tab, p.KernelMessage(action="interrupt"))
        await ended(room)
        outputs = room.store.nb.cell("c0").outputs
        assert outputs[-1]["output_type"] == "error" and outputs[-1]["ename"] == "KeyboardInterrupt"
    await run(room, tab, "c0")  # the next run is a normal one
    assert room.store.nb.cell("c0").outputs[-1]["output_type"] == "stream"
    assert "end" in "".join(texts(room, "c0"))
    await hub.close()


async def test_restart_while_paused_ends_the_session_and_a_later_run_is_unchanged(tmp_path):
    hub, room, tab = open_room(tmp_path, DEFINE, USE)
    await run(room, tab, "c0", "c1")
    plain = texts(room, "c1")
    await debug(room, tab, "c1", {"c1": [3]})
    await paused_at(room, 1)
    await room.handle(tab, p.KernelMessage(action="restart"))
    assert room.debugger.state is None
    await until(lambda: room.runtime().kernel.state == "idle")
    assert room.runtime().debug is None

    await run(room, tab, "c0", "c1")
    assert texts(room, "c1") == plain
    await debug(room, tab, "c1", {"c1": [3]})  # the restarted kernel debugs again
    await paused_at(room, 1)
    await step(room, tab, "continue")
    await ended(room)
    await hub.close()


async def test_a_kernel_that_cannot_debug_says_why_and_runs_nothing(tmp_path):
    hub, room, tab = open_room(tmp_path, "x = 1")
    session = await room.ensure_kernel()
    session.no_debugger = "this kernel has no debugger"
    assert room.runtime().kernel.debugger == "this kernel has no debugger"
    drain(tab)
    await debug(room, tab, "c0", {})
    notices = [message["message"] for message in drain(tab) if message["t"] == "error"]
    assert notices == ["Cannot debug: this kernel has no debugger."]
    assert room.executor.running is None and room.store.nb.cell("c0").execution_count is None
    await hub.close()


@pytest.fixture
async def served(tmp_path):
    """The app on a free port, serving one notebook. Yields its address and the session cookie."""
    cells = [Cell(id="d0", kind="code", source=DEFINE), Cell(id="d1", kind="code", source=USE)]
    ipynb.write(tmp_path / "debug.ipynb", Notebook(cells=cells), None)
    port = free_port()
    access = Access(port)
    prompts = PromptStore(tmp_path / ".quire" / "system_prompt.md")
    app = create_app(tmp_path, access, lambda room: QuietAgent(), None, prompts)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    yield f"127.0.0.1:{port}", access
    server.should_exit = True
    await task


async def test_a_page_debugs_through_the_socket(served):
    """The messages as the page sends them, through the app: start, the paused state, a question, continue."""
    base, access = served
    cookie = await login(base, access)
    url = f"ws://{base}/ws?path=debug.ipynb"
    async with websockets.connect(url, additional_headers={"Cookie": cookie}) as ws:

        async def next_where(test: Callable[[dict], bool]) -> dict:
            async with asyncio.timeout(30):
                while True:
                    message = json.loads(await ws.recv())
                    if test(message):
                        return message

        def debug_of(message: dict) -> dict | None:
            return message["runtime"]["debug"] if message["t"] == "runtime" else None

        assert json.loads(await ws.recv())["t"] == "snapshot"
        start = {"t": "debug.start", "cell": "d1", "breakpoints": {"d0": [2]}, "columns": 80}
        await ws.send(json.dumps({"t": "exec", "cells": ["d0"]}))
        await ws.send(json.dumps(start))
        paused = await next_where(lambda m: (debug_of(m) or {}).get("paused") is True)
        assert paused["runtime"]["kernel"]["state"] == "paused"
        frames = paused["runtime"]["debug"]["frames"]
        assert [(f["cell"], f["line"]) for f in frames] == [("d0", 2), ("d1", 2)]

        await ws.send(json.dumps({"t": "debug.vars", "id": 1, "frame": frames[0]["id"], "ref": None}))
        scopes = await next_where(lambda m: m["t"] == "debug.vars")
        locals_ref = scopes["variables"][0]["ref"]
        await ws.send(json.dumps({"t": "debug.vars", "id": 2, "frame": None, "ref": locals_ref}))
        local = await next_where(lambda m: m["t"] == "debug.vars")
        assert {v["name"]: v["value"] for v in local["variables"]}["x"] == "20"
        evaluate = {"t": "debug.eval", "id": 3, "frame": frames[0]["id"], "expression": "x + 1"}
        await ws.send(json.dumps(evaluate))
        assert (await next_where(lambda m: m["t"] == "debug.eval"))["result"]["value"] == "21"

        await ws.send(json.dumps({"t": "debug.step", "action": "continue"}))
        done = await next_where(lambda m: m["t"] == "runtime" and m["runtime"]["debug"] is None)
        assert done["runtime"]["running"] in ("d1", None)
        await next_where(lambda m: m["t"] == "runtime" and m["runtime"]["kernel"]["state"] == "idle")

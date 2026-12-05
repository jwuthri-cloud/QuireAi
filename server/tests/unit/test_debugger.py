"""The Debugger against the messages a real kernel sent (tests/fixtures/debug/session.json, recorded by
spikes/spike_d_debugger.py), without a kernel."""

import asyncio
import json
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

import pytest

from quire import protocol as p
from quire.kernel.debugger import DebugError, Debugger, cell_file, first_line
from quire.kernel.executor import RunResult

RECORDED = json.loads((Path(__file__).parent.parent / "fixtures" / "debug" / "session.json").read_text())
INFO = next(m["content"]["body"] for m in RECORDED["flow"] if m["content"].get("command") == "debugInfo")
NAMES = (INFO["tmpFilePrefix"], INFO["hashSeed"], INFO["tmpFileSuffix"])


def recorded(command: str) -> list[dict[str, Any]]:
    return [m["content"] for m in RECORDED["flow"] if m["content"].get("command") == command]


def events(kind: str) -> list[dict[str, Any]]:
    return [m["content"] for m in RECORDED["flow"] if m["content"].get("event") == kind]


class FakeKernel:
    """Answers DAP requests as the recorded kernel did. dumpCell names the file as ipykernel does."""

    def __init__(self, slow: str | None = None) -> None:
        self.requests: list[dict[str, Any]] = []
        self.replies: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
        for command in ("stackTrace", "scopes", "variables", "evaluate"):
            self.replies[command].extend(recorded(command))
        self.state = "busy"
        self.no_debugger: str | None = None
        self.on_debug_event = None
        self.interrupted = False
        self.slow = slow  # a command that never gets an answer in time

    async def debug_request(self, request: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.requests.append(request)
        command, arguments = request["command"], request["arguments"]
        if command == self.slow:
            raise TimeoutError
        if command == "dumpCell":
            return {"success": True, "body": {"sourcePath": cell_file(*NAMES, arguments["code"])}}
        if command == "debugInfo":
            return {"success": True, "body": INFO}
        if command == "setBreakpoints":
            path = arguments["source"]["path"]
            placed = [
                {"verified": True, "line": b["line"], "source": {"path": path}}
                for b in arguments["breakpoints"]
            ]
            return {"success": True, "body": {"breakpoints": placed}}
        if self.replies[command]:
            return self.replies[command].popleft()
        return {"success": True, "command": command}

    async def interrupt(self) -> None:
        self.interrupted = True

    def send(self, event: dict[str, Any]) -> None:
        assert self.on_debug_event is not None
        self.on_debug_event(event)

    def commands(self) -> list[str]:
        return [request["command"] for request in self.requests]


def make_debugger(**sources: str) -> tuple[Debugger, list[str], list[int]]:
    notices: list[str] = []
    stops: list[int] = []
    debugger = Debugger(lambda: dict(sources), lambda: None, lambda: stops.append(1), notices.append)
    return debugger, notices, stops


async def until(condition, timeout: float = 2) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0)


def test_the_file_of_a_cell_is_named_as_the_kernel_names_it():
    dumped = [reply["body"]["sourcePath"] for reply in recorded("dumpCell")]
    assert dumped == [cell_file(*NAMES, RECORDED["cell_a"]), cell_file(*NAMES, RECORDED["cell_b"])]


def test_a_run_with_no_breakpoint_pauses_on_the_first_line_of_code():
    assert first_line("# setup\n\n   \nx = 1\n") == 4
    assert first_line("x = 1") == 1
    assert first_line("") == 1


async def test_a_session_maps_the_frames_to_cells_and_follows_the_stops():
    debugger, notices, stops = make_debugger(a=RECORDED["cell_a"], b=RECORDED["cell_b"], c="unused = 1")
    kernel = FakeKernel()
    stopped, continued = events("stopped"), events("continued")

    async def cell_run() -> RunResult:
        assert debugger.state == p.DebugState(cell="b", breakpoints={"b": [2], "a": [2]})
        kernel.send(stopped[0])
        await until(lambda: debugger.paused)
        state = debugger.state
        assert [(f.cell, f.name, f.line) for f in state.frames] == [("b", "<module>", 2)]
        assert (state.stop, state.reason) == (1, "breakpoint") and stops == [1]
        scopes = await debugger.variables(state.frames[0].id, None)
        assert [(scope.name, scope.ref > 0) for scope in scopes] == [("Locals", True), ("Globals", True)]
        listed = {item.name: item for item in await debugger.variables(None, scopes[0].ref)}
        assert (listed["a"].value, listed["a"].type, listed["a"].ref) == ("20", "int", 0)
        assert (await debugger.evaluate(state.frames[0].id, "a * 3")).value == "60"

        await debugger.step("stepIn")
        kernel.send(continued[0])
        assert not debugger.paused and debugger.state.frames == []
        await debugger.step("next")  # ignored while the code runs
        kernel.send(stopped[1])
        await until(lambda: debugger.paused)
        assert [(f.cell, f.line) for f in debugger.state.frames] == [("a", 2), ("b", 2)]
        return RunResult(status="ok", cell_id="b")

    result = await debugger.hook(kernel, "b", {"b": [2], "a": [2, 2]})(cell_run)
    assert result.status == "ok" and notices == []
    assert kernel.commands() == [
        "initialize",
        "attach",
        "setDebuggerProperty",
        "debugInfo",
        "dumpCell",
        "setBreakpoints",
        "dumpCell",
        "setBreakpoints",
        "configurationDone",
        "stackTrace",
        "scopes",
        "variables",
        "evaluate",
        "stepIn",
        "stackTrace",
        "disconnect",
    ]
    attach = kernel.requests[1]["arguments"]
    assert attach["justMyCode"] is True
    assert kernel.requests[2]["arguments"]["dontTraceEndPatterns"] == ["_quire_helper"]
    assert debugger.state is None and kernel.on_debug_event is None


async def test_frames_of_the_helper_go_and_a_file_that_is_no_cell_is_named():
    debugger, _, _ = make_debugger(a="x = 1", b="y = 2")
    debugger._names = NAMES
    edited = cell_file(*NAMES, "x = 0")  # the code of cell `a` before an edit
    stack = [
        {"id": 1, "name": "_print", "line": 745, "source": {"path": "/env/lib/site-packages/_quire_helper"}},
        {"id": 2, "name": "helper", "line": 3, "source": {"path": "/work/mine.py"}},
        {"id": 3, "name": "<module>", "line": 1, "source": {"path": edited}},
        {"id": 4, "name": "<module>", "line": 1, "source": {"path": cell_file(*NAMES, "y = 2")}},
    ]
    assert [(f.cell, f.file) for f in debugger._frames(stack)] == [
        (None, "/work/mine.py"),
        (None, edited),
        ("b", None),
    ]


async def test_a_request_that_gets_no_answer_in_time_stops_the_run_with_the_reason():
    debugger, notices, _ = make_debugger(a="x = 1")
    kernel = FakeKernel(slow="initialize")
    ran = []

    async def cell_run() -> RunResult:
        ran.append(True)
        return RunResult(status="ok", cell_id="a")

    result = await debugger.hook(kernel, "a", {})(cell_run)
    assert result.status == "aborted" and ran == []
    reason = "the kernel did not answer `initialize` within 30 s"
    assert notices == [f"The debugger could not start, so the cell did not run: {reason}"]
    assert kernel.no_debugger == f"the debugger did not start: {reason}"
    assert kernel.commands() == ["initialize"]  # it never started: nothing to turn off
    assert debugger.state is None


async def test_stop_interrupts_then_turns_the_debugger_off_once():
    debugger, _, _ = make_debugger(a="x = 1")
    kernel = FakeKernel()

    async def cell_run() -> RunResult:
        await debugger.stop()
        assert kernel.interrupted and debugger.state is None
        return RunResult(status="error", cell_id="a")

    await debugger.hook(kernel, "a", {"a": [1]})(cell_run)
    assert kernel.commands().count("disconnect") == 1


async def test_a_kernel_that_died_is_not_asked_to_turn_its_debugger_off():
    debugger, notices, _ = make_debugger(a="x = 1")
    kernel = FakeKernel()

    async def cell_run() -> RunResult:
        kernel.state = "dead"
        return RunResult(status="aborted", cell_id="a")

    await debugger.hook(kernel, "a", {"a": [1]})(cell_run)
    assert "disconnect" not in kernel.commands() and notices == [] and debugger.state is None


async def test_reading_variables_needs_paused_code():
    debugger, _, _ = make_debugger(a="x = 1")
    with pytest.raises(DebugError, match="not paused"):
        await debugger.variables(None, 3)


def test_the_messages_of_the_page_parse_and_bad_ones_do_not():
    sent = [
        {"t": "debug.start", "cell": "c1", "breakpoints": {"c0": [2, 3]}, "columns": 90},
        {"t": "debug.breakpoints", "cell": "c1", "lines": []},
        {"t": "debug.step", "action": "stepOut"},
        {"t": "debug.vars", "id": 4, "frame": None, "ref": 12},
        {"t": "debug.eval", "id": 5, "frame": 7, "expression": "a * 3"},
    ]
    kinds = [type(p.CLIENT_MESSAGE.validate_json(json.dumps(message))) for message in sent]
    assert kinds == [
        p.DebugStartMessage,
        p.DebugBreakpointsMessage,
        p.DebugStepMessage,
        p.DebugVarsMessage,
        p.DebugEvalMessage,
    ]
    for bad in (
        {"t": "debug.start", "cell": "c1", "breakpoints": {"c0": [0]}},  # lines start at 1
        {"t": "debug.step", "action": "restart"},
        {"t": "debug.eval", "id": 1, "frame": 7, "expression": ""},
    ):
        with pytest.raises(ValueError):
            p.CLIENT_MESSAGE.validate_json(json.dumps(bad))

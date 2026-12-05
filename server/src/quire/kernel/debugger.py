"""The debugger of one notebook: at most one debug session at a time, for one run of one code cell.

It speaks the Jupyter debug protocol (kernel protocol 5.5): Debug Adapter Protocol (DAP) requests in
`debug_request` messages on the control channel, and DAP events in `debug_event` messages on iopub.
ipykernel answers them with debugpy. A session goes like this (recorded by spikes/spike_d_debugger.py,
in server/tests/fixtures/debug/session.json):

  initialize, attach, setDebuggerProperty, debugInfo, then dumpCell and setBreakpoints for each cell
  with breakpoints, configurationDone. The cell then runs as any run does. A breakpoint sends a
  `stopped` event; stackTrace, scopes and variables read the paused code; next, stepIn, stepOut or
  continue send a `continued` event, then the next `stopped`, or the run ends. Then disconnect.

ipykernel names the code of every cell after a hash of its source, under the debugger or not: dumpCell
writes the source to that file and returns its path. So a path in a stack trace leads back to the cell
with that source, also for a function that an earlier cell defined.

The debugger stops only in the user's code: `justMyCode` keeps it out of libraries, IPython, ipykernel
and debugpy, and `dontTraceEndPatterns` keeps it out of Quire's helper (its `print`, its hooks around
each cell), which has no file of its own. Every request has a time limit.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from ipykernel.compiler import murmur2_x86

from .. import protocol as p
from .executor import DebugHook, RunResult
from .session import HELPER_MODULE, KernelDied, KernelSession

REQUEST_SECONDS = 10.0
START_SECONDS = 30.0  # the first `initialize` of a kernel starts debugpy's adapter, a process of its own
VALUE_LENGTH = 1000  # characters of a value that are sent to the page

Step = Literal["continue", "next", "stepIn", "stepOut"]

_INITIALIZE = {
    "clientID": "quire",
    "clientName": "Quire",
    "adapterID": "python",
    "pathFormat": "path",
    "linesStartAt1": True,
    "columnsStartAt1": True,
    "supportsVariableType": True,
    "supportsVariablePaging": False,
    "supportsRunInTerminalRequest": False,
    "locale": "en",
}
_ATTACH = {
    "justMyCode": True,
    # A variable's dunder attributes are not shown; its methods are, in a group of their own.
    "variablePresentation": {"special": "hide", "function": "group", "class": "group", "protected": "inline"},
}


class DebugError(Exception):
    """A debug request failed, or the kernel did not answer it in time. The message says which."""


def cell_file(prefix: str, seed: int, suffix: str, source: str) -> str:
    """The file that ipykernel names the code of a cell after (ipykernel.compiler.get_file_name)."""
    return f"{prefix}{murmur2_x86(source, seed)}{suffix}"


def first_line(source: str) -> int:
    """The first line of a cell with code on it: where a run with no breakpoint pauses."""
    for number, line in enumerate(source.splitlines(), start=1):
        text = line.strip()
        if text and not text.startswith("#"):
            return number
    return 1


def _short(text: str) -> str:
    return text if len(text) <= VALUE_LENGTH else text[: VALUE_LENGTH - 1] + "…"


class Debugger:
    def __init__(
        self,
        sources: Callable[[], dict[str, str]],
        on_change: Callable[[], None],
        on_stop: Callable[[], None],
        notice: Callable[[str], None],
    ) -> None:
        self.state: p.DebugState | None = None
        self._sources = sources  # cell id -> source, for every code cell of the notebook
        self._on_change = on_change
        self._on_stop = on_stop
        self._notice = notice
        self._session: KernelSession | None = None
        self._attached = False  # the kernel's debugger is on: a `disconnect` must turn it off
        self._lock = asyncio.Lock()  # ipykernel takes one DAP request at a time: the next reply is this one's
        self._seq = 0
        self._thread: int | None = None  # the thread that stopped
        self._names: tuple[str, int, str] | None = None  # how the kernel names the files of cells
        self._paths: dict[str, str] = {}  # file path -> cell id
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def paused(self) -> bool:
        return self.state is not None and self.state.paused

    # ---- a session ----
    def hook(self, session: KernelSession, cell_id: str, breakpoints: dict[str, list[int]]) -> DebugHook:
        """What the executor calls to make one run of `cell_id` under the debugger."""

        async def run(cell_run: Callable[[], Awaitable[RunResult]]) -> RunResult:
            try:
                await self._start(session, cell_id, breakpoints)
            except DebugError as error:
                await self._end()
                self._notice(f"The debugger could not start, so the cell did not run: {error}")
                return RunResult(status="aborted", cell_id=cell_id)
            except BaseException:
                self.reset()
                raise
            try:
                return await cell_run()
            finally:
                await self._end()

        return run

    async def _start(self, session: KernelSession, cell_id: str, breakpoints: dict[str, list[int]]) -> None:
        self._session = session
        session.on_debug_event = self._on_event
        try:
            await self._request("initialize", _INITIALIZE, timeout=START_SECONDS)
        except DebugError as error:
            session.no_debugger = f"the debugger did not start: {error}"
            raise
        self._attached = True
        await self._request("attach", _ATTACH)
        await self._request(
            "setDebuggerProperty", {"dontTraceStartPatterns": [], "dontTraceEndPatterns": [HELPER_MODULE]}
        )
        info = await self._request("debugInfo")
        self._names = (info["tmpFilePrefix"], int(info["hashSeed"]), info["tmpFileSuffix"])
        sources = self._sources()
        wanted = {
            cell: sorted(set(lines)) for cell, lines in breakpoints.items() if cell in sources and lines
        }
        placed = {cell: await self._place(cell, sources[cell], lines) for cell, lines in wanted.items()}
        if not wanted:  # nowhere to stop: pause on the cell's first line
            await self._place(cell_id, sources[cell_id], [first_line(sources[cell_id])])
        elif cell_id not in wanted:
            await self._dump(cell_id, sources[cell_id])
        await self._request("configurationDone")
        self.state = p.DebugState(cell=cell_id, breakpoints=placed)
        self._on_change()

    async def _end(self) -> None:
        """Turns the kernel's debugger off, if it is on, and forgets the session. Paused code goes on."""
        attached, self._attached = self._attached, False
        if attached and self._session is not None and self._session.state != "dead":
            try:
                await self._request("disconnect", {"restart": False, "terminateDebuggee": False})
            except DebugError as error:
                self._notice(f"The debugger did not stop cleanly: {error}")
            except KernelDied:
                pass  # the kernel and its debugger are gone together
        self.reset()

    def reset(self) -> None:
        """Forgets the session without a word to the kernel: call it when the kernel restarts or ends."""
        if self._session is not None and self._session.on_debug_event == self._on_event:
            self._session.on_debug_event = None
        self._session = None
        self._attached = False
        self._thread = None
        self._names = None
        self._paths = {}
        for task in self._tasks:
            task.cancel()
        if self.state is not None:
            self.state = None
            self._on_change()

    # ---- what the page asks for ----
    async def set_breakpoints(self, cell_id: str, lines: list[int]) -> None:
        """Replaces the breakpoints of one cell in the running session."""
        sources = self._sources()
        if self.state is None or cell_id not in sources:
            return
        placed = await self._place(cell_id, sources[cell_id], sorted(set(lines)))
        if self.state is not None:
            self.state.breakpoints = {**self.state.breakpoints, cell_id: placed}
            self._on_change()

    async def step(self, action: Step) -> None:
        """Moves the paused code on. Ignored while it runs: a key pressed twice must not fail."""
        if self.paused and self._thread is not None:
            await self._request(action, {"threadId": self._thread})

    async def stop(self) -> None:
        """Ends the session and interrupts the run: the cell stops with KeyboardInterrupt, as on an interrupt.

        A paused kernel takes the interrupt only once it runs again: the debugger is turned off after it."""
        session = self._session
        if self.state is None or session is None:
            return
        await session.interrupt()
        await self._end()

    async def variables(self, frame: int | None, ref: int | None) -> list[p.DebugVariable]:
        """The scopes of a frame, or the children of a scope or a variable."""
        self._require_paused()
        if frame is not None:
            scopes = (await self._request("scopes", {"frameId": frame}))["scopes"]
            return [p.DebugVariable(name=scope["name"], ref=scope["variablesReference"]) for scope in scopes]
        if ref is None:
            raise DebugError("ask for a frame or a variable")
        listed = (await self._request("variables", {"variablesReference": ref}))["variables"]
        return [
            p.DebugVariable(
                name=item["name"],
                value=_short(item.get("value", "")),
                type=item.get("type") or "",
                ref=item.get("variablesReference", 0),
            )
            for item in listed
        ]

    async def evaluate(self, frame: int, expression: str) -> p.DebugVariable:
        """The value of an expression in a frame of the paused code."""
        self._require_paused()
        body = await self._request(
            "evaluate", {"expression": expression, "frameId": frame, "context": "watch"}
        )
        return p.DebugVariable(
            name=expression,
            value=_short(body.get("result", "")),
            type=body.get("type") or "",
            ref=body.get("variablesReference", 0),
        )

    def _require_paused(self) -> None:
        if not self.paused:
            raise DebugError("the code is not paused")

    # ---- the kernel's side ----
    async def _request(
        self, command: str, arguments: dict[str, Any] | None = None, timeout: float = REQUEST_SECONDS
    ) -> dict[str, Any]:
        """Sends one DAP request and returns the body of its reply."""
        session = self._session
        if session is None:
            raise DebugError("no debug session is running")
        async with self._lock:
            self._seq += 1
            request = {"type": "request", "seq": self._seq, "command": command, "arguments": arguments or {}}
            try:
                reply = await session.debug_request(request, timeout)
            except TimeoutError:
                raise DebugError(f"the kernel did not answer `{command}` within {timeout:.0f} s") from None
        if not reply.get("success"):
            raise DebugError(f"`{command}` failed: {reply.get('message') or 'the kernel gave no reason'}")
        return reply.get("body") or {}

    async def _dump(self, cell_id: str, source: str) -> str:
        """Has the kernel write a cell's code to its file. Returns the file's path."""
        path = (await self._request("dumpCell", {"code": source}))["sourcePath"]
        self._paths[path] = cell_id
        return path

    async def _place(self, cell_id: str, source: str, lines: list[int]) -> list[int]:
        """Sets the breakpoints of one cell. Returns their lines, as the kernel set them."""
        path = await self._dump(cell_id, source)
        arguments = {
            "source": {"path": path},
            "breakpoints": [{"line": line} for line in lines],
            "sourceModified": False,
        }
        placed = (await self._request("setBreakpoints", arguments))["breakpoints"]
        return sorted({item["line"] for item in placed if "line" in item})

    def _on_event(self, event: dict[str, Any]) -> None:
        if self.state is None:
            return
        kind = event.get("event")
        body = event.get("body") or {}
        if kind == "stopped":
            self._thread = body.get("threadId")
            self._spawn(self._show_stop(body.get("reason")))
        elif kind == "continued":
            self.state.paused = False
            self.state.frames = []
            self.state.reason = None
            self._on_change()

    async def _show_stop(self, reason: str | None) -> None:
        """Reads where the code stopped, then shows it: the state changes once, with the frames in it."""
        frames: list[p.DebugFrame] = []
        try:
            trace = await self._request("stackTrace", {"threadId": self._thread})
            frames = self._frames(trace["stackFrames"])
        except DebugError as error:
            self._notice(f"The debugger stopped, but could not read where: {error}")
        except KernelDied:
            return
        if self.state is None:
            return
        self.state.paused = True
        self.state.stop += 1
        self.state.reason = reason
        self.state.frames = frames
        self._on_change()
        self._on_stop()

    def _frames(self, stack: list[dict[str, Any]]) -> list[p.DebugFrame]:
        frames = []
        for frame in stack:
            path = (frame.get("source") or {}).get("path")
            if path is None or path.endswith(HELPER_MODULE):
                continue
            cell = self._cell_of(path)
            frames.append(
                p.DebugFrame(
                    id=frame["id"],
                    name=frame["name"],
                    line=frame["line"],
                    cell=cell,
                    file=None if cell is not None else path,
                )
            )
        return frames

    def _cell_of(self, path: str) -> str | None:
        """The cell whose code is in this file. None: a file of its own, or a cell's code before an edit."""
        if path in self._paths:
            return self._paths[path]
        if self._names is None:
            return None
        prefix, seed, suffix = self._names
        if not (path.startswith(prefix) and path.endswith(suffix)):
            return None
        for cell, source in self._sources().items():
            self._paths.setdefault(cell_file(prefix, seed, suffix, source), cell)
        return self._paths.get(path)

    def _spawn(self, coroutine: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

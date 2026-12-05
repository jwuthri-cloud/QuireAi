"""One open notebook (a Room): the document, its kernel, its agent and the browsers looking at it.

The Room is the only place that turns browser messages into document edits, kernel runs and agent
calls, and the only place that sends messages back. It lives until the server stops, so a page reload
finds the same kernel and the same Claude session.
"""

import asyncio
import base64
import contextlib
import uuid
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from . import debugging
from . import protocol as p
from .context.graph import RunGraph, names_bound
from .doc import arms, ipynb
from .doc.model import QUIRE
from .doc.ops import CellKindSet, CellSource, OpError, touched_cell
from .doc.store import Batch, Conflict, NotebookStore
from .files import PathError, inside
from .kernel import code_help
from .kernel.debugger import Debugger
from .kernel.executor import DebugHook, Executor, RunResult
from .kernel.interpreter import KernelUnavailable, choose_interpreter
from .kernel.session import EvaluationError, KernelBusy, KernelDied, KernelSession, KernelState
from .kernel.variable_view import summarise_column, view_variable
from .kernel.widgets import MAX_MESSAGE_BYTES, Values, message_size, too_large

SAVE_DELAY = 1.0  # seconds of quiet before an autosave


class NotebookPathError(PathError):
    """The requested path is not a notebook inside the root folder."""


class Agent(Protocol):
    """What the Room needs from the agent (quire.agent.session.NotebookAgent)."""

    state: p.AgentState
    turns: list[p.Turn]

    @property
    def arm_turns(self) -> list[p.Turn]: ...
    async def decide_arms(self, action: str, group: str, arm: str | None) -> None: ...
    async def halt_arms(self) -> None: ...
    def ask(self, cell_id: str | None, prompt: str, attachments: list[p.Attachment]) -> None: ...
    async def interrupt(self) -> None: ...
    def answer_permission(self, request_id: str, allow: bool, message: str | None) -> None: ...
    def set_mode(self, mode: p.PermissionMode) -> None: ...
    async def set_model(self, model: str | None) -> None: ...
    async def set_backend(self, backend: p.BackendId) -> None: ...
    async def new_chat(self) -> None: ...
    async def open_chat(self, chat_id: str) -> None: ...
    def decide_checkpoint(self, turn_id: str, action: str, cells: list[str] | None, force: bool) -> None: ...
    async def close(self) -> None: ...


class Connection:
    """One browser tab. Messages are queued here and written to the socket by the app."""

    def __init__(self) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.outbox: asyncio.Queue[str] = asyncio.Queue()

    def send(self, message: BaseModel) -> None:
        self.outbox.put_nowait(message.model_dump_json())


class Room:
    def __init__(self, root: Path, relative: str, make_agent: Callable[["Room"], Agent]) -> None:
        self.relative = relative
        self.path = root / relative
        notebook, self._digest = ipynb.read(self.path)
        self.store = NotebookStore(notebook, check=arms.check)
        self.store.subscribe(self._on_batch)
        self.connections: dict[str, Connection] = {}
        self.session: KernelSession | None = None
        self.executor: Executor | None = None
        self.graph = RunGraph()
        self.variables: list[p.Variable] = []
        self.dirty = False
        self.external_change = False
        self._kernel = p.KernelInfo()
        self._columns: int | None = None  # the width of the page that last ran a cell
        self._kernel_lock = asyncio.Lock()
        self._save_timer: asyncio.TimerHandle | None = None
        self._runtime_queued = False
        self._tasks: set[asyncio.Task[None]] = set()
        self.debugger = Debugger(
            sources=lambda: {cell.id: cell.source for cell in self.store.nb.cells if cell.kind == "code"},
            on_change=self.runtime_changed,
            on_stop=lambda: self._spawn(self._refresh_variables()),  # a subshell reads them while paused
            notice=self.notice,
        )
        self.agent = make_agent(self)

    # ---- connections ----
    def join(self, connection: Connection) -> None:
        self.connections[connection.id] = connection
        connection.send(self._snapshot(connection))

    def leave(self, connection: Connection) -> None:
        self.connections.pop(connection.id, None)
        self.store.release_all(connection.id)

    def broadcast(self, message: BaseModel) -> None:
        text = message.model_dump_json()
        for connection in self.connections.values():
            connection.outbox.put_nowait(text)

    def notice(self, message: str) -> None:
        self.broadcast(p.ErrorMessage(message=message))

    def _snapshot(self, connection: Connection) -> p.Snapshot:
        widgets = self.session.widgets if self.session is not None else None
        return p.Snapshot(
            conn=connection.id,
            rev=self.store.rev,
            path=self.relative,
            cells=self.store.nb.cells,
            runtime=self.runtime(),
            agent=self.agent.state,
            turns=self.agent.turns,
            arm_turns=self.agent.arm_turns,
            widgets=widgets.snapshot() if widgets is not None else [],
            widgets_closed=list(widgets.closed) if widgets is not None else [],
        )

    # ---- runtime state ----
    def runtime(self) -> p.Runtime:
        kernel = self._kernel
        if self.session is not None:
            state = "paused" if self.debugger.paused else self.session.state
            update = {"state": state, "rich": self.session.rich, "debugger": self.session.no_debugger}
            kernel = kernel.model_copy(update=update)
        return p.Runtime(
            kernel=kernel,
            variables=self.variables,
            running=self.executor.running if self.executor else None,
            queued=self.executor.queued if self.executor else [],
            arms=sorted(self.executor.arms) if self.executor else [],
            stale=self.graph.stale(self.store.nb),
            dirty=self.dirty,
            external_change=self.external_change,
            debug=self.debugger.state,
        )

    def runtime_changed(self) -> None:
        """Sends the runtime state once per loop turn, however many things changed in it."""
        if not self._runtime_queued:
            self._runtime_queued = True
            asyncio.get_running_loop().call_soon(self._send_runtime)

    def _send_runtime(self) -> None:
        self._runtime_queued = False
        self.broadcast(p.RuntimeMessage(runtime=self.runtime()))

    # ---- browser messages ----
    async def handle(self, connection: Connection, message: p.ClientMessage) -> None:
        match message:
            case p.EditMessage():
                self._edit(connection, message)
            case p.LeaseMessage():
                self._lease(connection, message)
            case p.ExecMessage():
                if message.columns is not None:
                    self._columns = message.columns
                await self.run_cells(message.cells)
            case p.KernelMessage():
                await self._kernel_action(message.action)
            case p.SaveMessage():
                self.save(overwrite=message.overwrite)
            case p.ReloadMessage():
                await self.agent.halt_arms()
                self.reload()
            case p.AskMessage():
                self.agent.ask(message.cell, message.prompt, message.attachments)
            case p.InterruptMessage():
                await self.agent.interrupt()
            case p.PermissionMessage():
                self.agent.answer_permission(message.request, message.allow, message.message)
            case p.ModeMessage():
                self.agent.set_mode(message.mode)
            case p.ModelMessage():
                await self.agent.set_model(message.model)
            case p.BackendMessage():
                await self.agent.set_backend(message.backend)
            case p.NewChatMessage():
                await self.agent.new_chat()
            case p.OpenChatMessage():
                await self.agent.open_chat(message.chat)
            case p.CheckpointMessage():
                self.agent.decide_checkpoint(message.turn, message.action, message.cells, message.force)
            case p.ArmsMessage():
                await self.agent.decide_arms(message.action, message.group, message.arm)
            case p.VarsViewMessage():
                self._spawn(self._view_variable(connection, message))  # the kernel may take a while
            case p.VarsSummaryMessage():
                self._spawn(self._summarise_column(connection, message))
            case p.WidgetMessage():
                self._to_widget(connection, message)
            case p.CompleteRequest() | p.InspectRequest():
                self._spawn(self._code_help(connection, message))  # the kernel may take a while
            case p.DebugStartMessage():
                if message.columns is not None:
                    self._columns = message.columns
                await debugging.start(self, message)
            case p.DebugBreakpointsMessage() | p.DebugStepMessage():
                await debugging.control(self, message)
            case p.DebugVarsMessage() | p.DebugEvalMessage():
                self._spawn(debugging.inspect(self, connection, message))

    def _edit(self, connection: Connection, message: p.EditMessage) -> None:
        try:
            for op in message.ops:
                based = isinstance(op, CellSource | CellKindSet)
                base_rev = message.base.get(op.id) if based else None
                self.store.check_edit(op, holder=connection.id, base_rev=base_rev)
            self.store.apply(list(message.ops), "user", actor=connection.id, ack=message.id)
        except (Conflict, OpError) as error:
            touched = dict.fromkeys(touched_cell(op) for op in message.ops)
            cells = [self.store.nb.cell(cell_id) for cell_id in touched if self.store.nb.has(cell_id)]
            connection.send(p.RejectMessage(id=message.id, reason=str(error), cells=cells))

    def _lease(self, connection: Connection, message: p.LeaseMessage) -> None:
        if not message.held:
            self.store.release(message.cell, connection.id)
            return
        try:
            self.store.acquire(message.cell, connection.id)
        except (Conflict, KeyError) as error:
            connection.send(p.ErrorMessage(message=str(error)))

    # ---- document events ----
    def _on_batch(self, batch: Batch) -> None:
        self.broadcast(
            p.OpsMessage(rev=batch.rev, origin=batch.origin, actor=batch.actor, ack=batch.ack, ops=batch.ops)
        )
        self.dirty = True
        if self._save_timer is not None:
            self._save_timer.cancel()
        self._save_timer = asyncio.get_running_loop().call_later(SAVE_DELAY, self._autosave)
        if batch.origin != "kernel":
            self.runtime_changed()  # an edit can make a cell stale

    def _autosave(self) -> None:
        self._save_timer = None
        if not self.external_change:
            self.save()

    def save(self, *, overwrite: bool = False) -> None:
        try:
            self._digest = ipynb.write(self.path, self.store.nb, self._digest, overwrite=overwrite)
        except ipynb.ExternalChange:
            self.external_change = True
        except OSError as error:
            self.notice(f"Could not save {self.relative}: {error}")
        else:
            self.dirty = False
            self.external_change = False
        self.runtime_changed()

    def reload(self) -> None:
        """Reads the file from disk again and drops what is open. Kernel state stays."""
        notebook, self._digest = ipynb.read(self.path)
        if self._save_timer is not None:
            self._save_timer.cancel()
            self._save_timer = None
        self.store.replace(notebook)
        self.dirty = False
        self.external_change = False
        for connection in self.connections.values():
            connection.send(self._snapshot(connection))

    # ---- kernel ----
    async def ensure_kernel(self) -> KernelSession:
        async with self._kernel_lock:
            if self.session is not None and self.session.state != "dead":
                return self.session
            chosen = self.store.nb.metadata.get(QUIRE, {}).get("python")
            try:
                interpreter = choose_interpreter(self.path.parent, chosen)
                self._kernel = p.KernelInfo(
                    state="starting",
                    python=interpreter.python,
                    label=interpreter.label,
                    source=interpreter.source,
                )
                self.runtime_changed()
                session = KernelSession(
                    interpreter,
                    self.path.parent,
                    self._on_kernel_state,
                    rich_output=self.store.nb.metadata.get(QUIRE, {}).get("rich_output") is not False,
                )
                session.widgets.subscribe(self.broadcast)
                await session.start()
            except KernelUnavailable as error:
                self._kernel = self._kernel.model_copy(update={"state": "off", "error": str(error)})
                self.runtime_changed()
                raise
            self.session = session
            self.executor = Executor(self.store, session, self.runtime_changed)
            self.graph.forget()
            self.variables = []
            self.runtime_changed()
            return session

    def _on_kernel_state(self, state: KernelState) -> None:
        self.runtime_changed()

    async def _kernel_action(self, action: str) -> None:
        if action == "interrupt":
            if self.debugger.state is not None:
                await self.debugger.stop()  # a paused kernel takes an interrupt only once it runs again
            elif self.session is not None:
                await self.session.interrupt()
        elif action == "shutdown":
            await self._shutdown_kernel()
        elif action == "start" or self.session is None or self.session.state == "dead":
            with contextlib.suppress(KernelUnavailable):  # the reason is in the runtime state
                await self.ensure_kernel()
        else:
            assert self.executor is not None
            await self.agent.halt_arms()  # their variables go with the kernel
            self.debugger.reset()
            self.executor.reset()
            await self.session.restart()
            self.graph.forget()
            self.variables = []
            self.runtime_changed()

    async def _shutdown_kernel(self) -> None:
        """Ends the kernel and all that is in it. The next run starts a new one."""
        if self.session is None:
            return
        await self.agent.halt_arms()  # their variables go with the kernel
        async with self._kernel_lock:
            if self.session is None:
                return
            assert self.executor is not None
            self.debugger.reset()
            self.executor.reset()
            await self.session.shutdown()
            self.session = None
            self.executor = None
            self._kernel = p.KernelInfo()
            self.graph.forget()
            self.variables = []
            self.runtime_changed()

    async def run_cells(
        self, cell_ids: list[str], debug: DebugHook | None = None
    ) -> list[asyncio.Future[RunResult]]:
        """Queues code cells. Returns one future per cell; an empty list if the kernel cannot start.
        With `debug`, the one cell given runs under the debugger."""
        try:
            await self.ensure_kernel()
        except KernelUnavailable:
            return []
        assert self.executor is not None and self.session is not None
        if self._columns is not None:
            self.session.columns = self._columns
        try:
            futures = self.executor.submit(cell_ids, debug)
        except (ValueError, KeyError) as error:
            self.notice(str(error))
            return []
        for future in futures:
            future.add_done_callback(self._after_run)
        return futures

    async def run_scratch(self, code: str, arm: str | None = None) -> RunResult:
        await self.ensure_kernel()
        assert self.executor is not None
        result = await self.executor.scratch(code, arm)
        self._spawn(self._refresh_variables())
        return result

    def kept(self, cell_ids: list[str], bound: list[str]) -> None:
        """An arm was kept: its code cells now count as run, and the names it bound as theirs."""
        names = set(bound)
        for cell_id in cell_ids:
            cell = self.store.nb.cell(cell_id)
            if cell.kind != "code":
                continue
            mine = sorted(names & names_bound(cell.source))
            self.graph.record_run(cell.id, cell.rev, mine, [])
            if self.executor is not None:
                self.executor.provenance.update(dict.fromkeys(mine, cell.id))
        self._spawn(self._refresh_variables())
        self.runtime_changed()

    def _after_run(self, future: asyncio.Future[RunResult]) -> None:
        error = future.exception()
        if error is not None:
            self.notice(f"The run failed inside Quire: {type(error).__name__}: {error}")
            return
        result = future.result()
        ran = result.cell_id is not None and result.status != "aborted" and self.store.nb.has(result.cell_id)
        if ran and result.arm is None:  # an arm's run binds nothing in the notebook
            changes = result.changes
            rev = self.store.nb.cell(result.cell_id).rev
            self.graph.record_run(result.cell_id, rev, changes.new + changes.rebound, changes.removed)
        self._spawn(self._refresh_variables())

    async def _refresh_variables(self) -> None:
        if self.session is None or self.executor is None:
            return
        try:
            listed = await self.session.helper("variables()")
        except (KernelBusy, KernelDied, EvaluationError):
            return
        provenance = self.executor.provenance
        self.variables = [
            p.Variable(
                name=item["name"],
                kind=item["kind"],
                type=item["type"],
                shape=item["shape"],
                summary=item["summary"],
                cell=provenance.get(item["name"]),
            )
            for item in listed["variables"]
        ]
        self.runtime_changed()

    async def _view_variable(self, connection: Connection, message: p.VarsViewMessage) -> None:
        connection.send(await view_variable(self.session, message))

    async def _code_help(self, connection: Connection, message: p.CompleteRequest | p.InspectRequest) -> None:
        connection.send(await code_help.answer(self.session, message))

    async def _summarise_column(self, connection: Connection, message: p.VarsSummaryMessage) -> None:
        connection.send(await summarise_column(self.session, message))

    def _to_widget(self, connection: Connection, message: p.WidgetMessage) -> None:
        """A widget on a page talks to its model in the kernel."""
        session = self.session
        if session is None or message.comm not in session.widgets.models:
            return  # the model went with its kernel, and the page was told so
        data = message.data.model_dump()
        buffers = [base64.b64decode(buffer, validate=True) for buffer in message.buffers]
        handled = p.WidgetIdle(id=message.id)
        size = message_size(data, buffers)
        if size > MAX_MESSAGE_BYTES:
            connection.send(p.ErrorMessage(message=too_large("What the widget sent", size)))
            connection.send(handled)  # the kernel never gets it: the widget must not wait for it
            return
        if isinstance(message.data, p.WidgetStateChange):
            session.widgets.from_page(message.comm, Values.of(data, buffers), echo=message.id)
        session.send_comm("comm_msg", message.comm, data, buffers, lambda: connection.send(handled))

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ---- shutdown ----
    async def close(self) -> None:
        await self.agent.close()
        if self._save_timer is not None:
            self._save_timer.cancel()
            self._save_timer = None
        if self.dirty and not self.external_change:
            self.save()
        if self.session is not None:
            self.debugger.reset()
            await self.session.shutdown()


class Hub:
    """All open notebooks of this server, by path relative to the root folder."""

    def __init__(self, root: Path, make_agent: Callable[[Room], Agent]) -> None:
        self.root = root.resolve()
        self._make_agent = make_agent
        self._rooms: dict[str, Room] = {}

    def resolve(self, relative: str) -> Path:
        try:
            path = inside(self.root, relative)
        except PathError as error:
            raise NotebookPathError(str(error)) from None
        if path.suffix != ".ipynb":
            raise NotebookPathError(f"not a notebook inside {self.root}: {relative}")
        return path

    def room(self, relative: str) -> Room:
        path = self.resolve(relative)
        if not path.is_file():
            raise NotebookPathError(f"no such notebook: {relative}")
        key = str(path.relative_to(self.root))
        if key not in self._rooms:
            self._rooms[key] = Room(self.root, key, self._make_agent)
        return self._rooms[key]

    def kernels(self) -> dict[str, KernelState]:
        """The state of each kernel that runs, by notebook path. A room keeps its kernel with no page open."""
        return {
            key: room.session.state
            for key, room in self._rooms.items()
            if room.session is not None and room.session.state != "dead"
        }

    async def close(self) -> None:
        for room in self._rooms.values():
            await room.close()
        self._rooms.clear()

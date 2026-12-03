"""Runs code cells one at a time and writes what the kernel says into the document.

Also tracks variable provenance: after every run, a snapshot of variable identities is compared with
the previous one, which tells which cell created or rebound each name.
"""

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from ..doc.model import Cell, Notebook
from ..doc.ops import Op, apply
from ..doc.store import NotebookStore
from .outputs import CellOutputs, DisplayRegistry, coalesce
from .session import HELPER_MODULE, KernelBusy, KernelDied, KernelSession

FLUSH_SECONDS = 0.03  # output ops are batched this long, so a progress bar is not one op per tick


@dataclass
class VariableChanges:
    new: list[str] = field(default_factory=list)
    rebound: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


@dataclass
class RunResult:
    status: Literal["ok", "error", "aborted"]
    cell_id: str | None = None
    execution_count: int | None = None
    error: dict[str, str] | None = None
    changes: VariableChanges = field(default_factory=VariableChanges)
    seconds: float = 0.0
    outputs: list[dict[str, Any]] = field(default_factory=list)  # scratch runs only


class Executor:
    def __init__(self, store: NotebookStore, session: KernelSession, on_change: Callable[[], None]) -> None:
        self.store = store
        self.session = session
        self.running: str | None = None  # cell id, or "scratch"
        self.provenance: dict[str, str] = {}  # variable name -> id of the cell that last bound it
        self._on_change = on_change
        self._queue: deque[tuple[str, str, asyncio.Future[RunResult]]] = (
            deque()
        )  # (kind, cell id or code, result)
        self._worker: asyncio.Task[None] | None = None
        self._registry = DisplayRegistry()
        self._prints: dict[str, str] | None = None

    @property
    def queued(self) -> list[str]:
        return [target for kind, target, _ in self._queue if kind == "cell"]

    def reset(self) -> None:
        """Call after a kernel restart: all kernel state is gone."""
        self.cancel_queued()
        self.provenance = {}
        self._registry = DisplayRegistry()
        self._prints = None

    def submit(self, cell_ids: list[str]) -> list[asyncio.Future[RunResult]]:
        futures = []
        for cell_id in cell_ids:
            if self.store.nb.cell(cell_id).kind != "code":
                raise ValueError(f"cell {cell_id!r} is not a code cell")
            futures.append(self._enqueue("cell", cell_id))
        return futures

    async def run(self, cell_id: str) -> RunResult:
        return await self.submit([cell_id])[0]

    async def scratch(self, code: str) -> RunResult:
        """Runs code against a copy of the user namespace; its output is returned, not put in the notebook."""
        return await self._enqueue("scratch", code)

    def cancel_queued(self) -> None:
        while self._queue:
            _, _, future = self._queue.popleft()
            future.set_result(RunResult(status="aborted"))
        self._on_change()

    def _enqueue(self, kind: str, target: str) -> asyncio.Future[RunResult]:
        future: asyncio.Future[RunResult] = asyncio.get_running_loop().create_future()
        self._queue.append((kind, target, future))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._drain())
        self._on_change()
        return future

    async def _drain(self) -> None:
        while self._queue:
            kind, target, future = self._queue.popleft()
            self.running = target if kind == "cell" else "scratch"
            self._on_change()
            result: RunResult | None = None
            try:
                result = await (self._run_cell(target) if kind == "cell" else self._run_scratch(target))
            except KernelDied:
                result = RunResult(status="aborted", cell_id=target if kind == "cell" else None)
            except Exception as error:  # a bug in the run path must reach the caller, not leave it waiting
                future.set_exception(error)
            finally:
                self.running = None
            if result is not None:
                future.set_result(result)
            if kind == "cell" and (result is None or result.status != "ok"):
                self.cancel_queued()  # as in Jupyter: an error stops the cells queued behind it
            self._on_change()

    async def _run_cell(self, cell_id: str) -> RunResult:
        if not self.store.nb.has(cell_id):
            return RunResult(status="aborted", cell_id=cell_id)
        reducer = CellOutputs(cell_id, self._registry)
        pending: list[Op] = reducer.start()
        timer: asyncio.TimerHandle | None = None
        loop = asyncio.get_running_loop()

        def flush() -> None:
            nonlocal pending, timer
            timer = None
            ops, pending = coalesce(pending), []
            if ops:
                self.store.apply_outputs(ops)

        def on_iopub(msg_type: str, content: dict[str, Any]) -> None:
            nonlocal timer
            pending.extend(reducer.handle(msg_type, content))
            if pending and timer is None:
                timer = loop.call_later(FLUSH_SECONDS, flush)

        flush()
        started = time.monotonic()
        try:
            reply = await self.session.execute(self.store.nb.cell(cell_id).source, on_iopub=on_iopub)
        finally:
            if timer is not None:
                timer.cancel()
            flush()
        return RunResult(
            status="ok" if reply["status"] == "ok" else "error",
            cell_id=cell_id,
            execution_count=reply.get("execution_count"),
            error=_error_of(reply),
            changes=await self._variable_changes(cell_id),
            seconds=time.monotonic() - started,
        )

    async def _run_scratch(self, code: str) -> RunResult:
        capture = Notebook(cells=[Cell(id="scratch", kind="code")])
        reducer = CellOutputs("scratch", DisplayRegistry())

        def on_iopub(msg_type: str, content: dict[str, Any]) -> None:
            if msg_type == "execute_input":
                return
            for op in reducer.handle(msg_type, content):
                apply(capture, op)

        started = time.monotonic()
        call = f"__import__({HELPER_MODULE!r}).scratch({code!r})"
        reply = await self.session.execute(call, on_iopub=on_iopub, store_history=False)
        return RunResult(
            status="ok" if reply["status"] == "ok" else "error",
            error=_error_of(reply),
            changes=await self._variable_changes(None),
            seconds=time.monotonic() - started,
            outputs=capture.cells[0].outputs,
        )

    async def _variable_changes(self, cell_id: str | None) -> VariableChanges:
        try:
            prints: dict[str, str] = await self.session.helper("fingerprints()")
        except (KernelBusy, KernelDied):
            return VariableChanges()
        previous, self._prints = self._prints, prints
        if previous is None:
            previous = {}
        changes = VariableChanges(
            new=sorted(name for name in prints if name not in previous),
            rebound=sorted(name for name in prints if name in previous and prints[name] != previous[name]),
            removed=sorted(name for name in previous if name not in prints),
        )
        for name in changes.removed:
            self.provenance.pop(name, None)
        if cell_id is not None:
            for name in changes.new + changes.rebound:
                self.provenance[name] = cell_id
        return changes


def _error_of(reply: dict[str, Any]) -> dict[str, str] | None:
    if reply["status"] != "error":
        return None
    return {"ename": reply.get("ename", ""), "evalue": reply.get("evalue", "")}

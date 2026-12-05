"""Runs code cells one at a time and writes what the kernel says into the document.

Also tracks variable provenance: after every run, a snapshot of variable identities is compared with
the previous one, which tells which cell created or rebound each name.

A cell that belongs to an arm (quire.doc.arms) runs with that arm's variables, not the notebook's. All
runs still share this one queue, so the cells of several arms take turns. Each set of variables has its
own snapshot, and an error stops only the runs queued for the same set.
"""

import asyncio
import functools
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import EllipsisType
from typing import Any, Literal

from ..doc.arms import key_of
from ..doc.model import Cell, Notebook
from ..doc.ops import CellTiming, Op, OutAppend, OutClear, apply
from ..doc.store import NotebookStore
from .outputs import CellOutputs, DisplayRegistry, coalesce
from .session import HELPER_MODULE, EvaluationError, KernelBusy, KernelDied, KernelSession

FLUSH_SECONDS = 0.03  # output ops are batched this long, so a progress bar is not one op per tick
ARM_GONE = (
    "This arm's variables are gone: the kernel was restarted since the arm ran. "
    "Keep the arm, then run its cells in the notebook."
)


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
    arm: str | None = None  # the arm whose variables the run used
    leaked: list[str] = field(default_factory=list)  # arm runs: notebook variables that changed anyway


# Runs a cell under the debugger (quire.kernel.debugger): it gets the run, starts a debug session, makes
# the run, and ends the session.
DebugHook = Callable[[Callable[[], Awaitable[RunResult]]], Awaitable[RunResult]]


@dataclass
class _Job:
    kind: Literal["cell", "scratch", "call"]
    target: str  # a cell id, scratch code, or a call of the kernel helper
    arm: str | None  # the variables it runs with; None: the notebook's
    result: asyncio.Future[Any]  # a RunResult; for a call, what the helper returned
    started: asyncio.Event = field(default_factory=asyncio.Event)  # also set when it is cancelled
    debug: DebugHook | None = None  # cells only: run it under the debugger


class Executor:
    def __init__(self, store: NotebookStore, session: KernelSession, on_change: Callable[[], None]) -> None:
        self.store = store
        self.session = session
        self.running: str | None = None  # cell id, or "scratch"
        self.provenance: dict[str, str] = {}  # variable name -> id of the cell that last bound it
        self.arms: set[str] = set()  # the arms whose variables exist in the kernel
        self._on_change = on_change
        self._queue: deque[_Job] = deque()
        self._current: _Job | None = None
        self._worker: asyncio.Task[None] | None = None
        self._registry = DisplayRegistry()
        self._prints: dict[str | None, dict[str, str]] = {}  # per set of variables: its last snapshot
        self._free = asyncio.Event()  # cleared while an interrupt is on its way to the running job
        self._free.set()

    @property
    def queued(self) -> list[str]:
        return [job.target for job in self._queue if job.kind == "cell"]

    def reset(self) -> None:
        """Call after a kernel restart: all kernel state is gone."""
        self.cancel_queued()
        while self._queue:  # helper calls: what they were for no longer exists
            job = self._queue.popleft()
            job.started.set()
            job.result.set_exception(KernelDied("the kernel was restarted"))
        self.provenance = {}
        self.arms = set()
        self._registry = DisplayRegistry()
        self._prints = {}

    def submit(self, cell_ids: list[str], debug: DebugHook | None = None) -> list[asyncio.Future[RunResult]]:
        """Queues code cells. With `debug`, the one cell given runs under the debugger."""
        if debug is not None and len(cell_ids) != 1:
            raise ValueError("the debugger runs one cell at a time")
        futures = []
        for cell_id in cell_ids:
            cell = self.store.nb.cell(cell_id)
            if cell.kind != "code":
                raise ValueError(f"cell {cell_id!r} is not a code cell")
            futures.append(self._enqueue("cell", cell_id, key_of(cell), debug))
        return futures

    async def run(self, cell_id: str) -> RunResult:
        return await self.submit([cell_id])[0]

    async def scratch(self, code: str, arm: str | None = None) -> RunResult:
        """Runs code against a copy of the variables; its output is returned, not put in the notebook."""
        return await self._enqueue("scratch", code, arm)

    async def wait(self, future: asyncio.Future[RunResult], timeout: float) -> RunResult:
        """The result of a queued run. Raises TimeoutError when the run itself takes longer than `timeout`:
        the time it waits in the queue does not count."""
        waiting = (job for job in (self._current, *self._queue) if job is not None and job.result is future)
        job = next(waiting, None)
        if job is not None:
            await job.started.wait()
        return await asyncio.wait_for(asyncio.shield(future), timeout)

    def cancel_queued(self, arm: str | None | EllipsisType = ...) -> None:
        """Drops the runs that wait: all of them, or those of one set of variables (None: the notebook's)."""
        kept: deque[_Job] = deque()
        for job in self._queue:
            if job.kind == "call" or (arm is not ... and job.arm != arm):
                kept.append(job)
                continue
            job.started.set()
            job.result.set_result(
                RunResult(status="aborted", cell_id=job.target if job.kind == "cell" else None, arm=job.arm)
            )
        self._queue = kept
        self._on_change()

    # ---- arms ----
    async def fork(self, arms: list[str]) -> None:
        """Gives each arm its own copy of the notebook's variables as they are now."""
        await self._enqueue("call", f"fork({arms!r})", None)
        self.arms.update(arms)
        for arm in (None, *arms):  # before the arms' first run: their starting point, and the notebook's
            if arm not in self._prints:
                self._prints[arm] = await self._fingerprints(arm) or {}
        self._on_change()

    async def adopt(self, arm: str) -> dict[str, list[str]]:
        """Applies what an arm changed to the notebook's variables. Returns the names bound, removed and
        overwritten (changed in the notebook since the arm started)."""
        changed: dict[str, list[str]] = await self._enqueue("call", f"adopt({arm!r})", None)
        prints = await self._fingerprints(None)
        if prints is not None:  # the next cell run must not be told that it made these changes
            self._prints[None] = prints
        return changed

    async def drop(self, arms: list[str]) -> None:
        """Forgets arms and their variables. Their queued runs are cancelled."""
        for arm in arms:
            self.cancel_queued(arm)
            self._prints.pop(arm, None)
        if self.arms.intersection(arms):
            await self._enqueue("call", f"drop({arms!r})", None)
        self.arms.difference_update(arms)
        self._on_change()

    async def stop_arm(self, arm: str) -> None:
        """Cancels an arm's queued runs and interrupts its run if one is going. No other run is touched."""
        self.cancel_queued(arm)
        job = self._current
        if job is None or job.arm != arm:
            return
        self._free.clear()  # nothing else starts until the interrupt has landed on this run
        try:
            await self.session.interrupt()
            await asyncio.wait([job.result])
        finally:
            self._free.set()

    # ---- the queue ----
    def _enqueue(
        self,
        kind: Literal["cell", "scratch", "call"],
        target: str,
        arm: str | None,
        debug: DebugHook | None = None,
    ) -> Any:
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._queue.append(_Job(kind, target, arm, future, debug=debug))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._drain())
        self._on_change()
        return future

    async def _drain(self) -> None:
        while self._queue:
            await self._free.wait()
            if not self._queue:
                break
            job = self._current = self._queue.popleft()
            self.running = {"cell": job.target, "scratch": "scratch", "call": None}[job.kind]
            job.started.set()
            self._on_change()
            result: Any = None
            failed = True
            try:
                if job.kind == "cell" and job.debug is not None:
                    result = await job.debug(functools.partial(self._run_cell, job.target))
                elif job.kind == "cell":
                    result = await self._run_cell(job.target)
                elif job.kind == "scratch":
                    result = await self._run_scratch(job.target, job.arm)
                else:
                    result = await self.session.helper(job.target, timeout=None, on_main=True)
                failed = job.kind == "cell" and result.status != "ok"
                job.result.set_result(result)
            except KernelDied as error:
                if job.kind == "call":
                    job.result.set_exception(error)
                else:
                    cell_id = job.target if job.kind == "cell" else None
                    job.result.set_result(RunResult(status="aborted", cell_id=cell_id, arm=job.arm))
            except Exception as error:  # a bug in the run path must reach the caller, not leave it waiting
                job.result.set_exception(error)
            finally:
                self.running = self._current = None
            if job.kind == "cell" and failed:
                # As in Jupyter, an error stops the cells queued behind it: those that use the same variables.
                self.cancel_queued(job.arm)
            self._on_change()

    async def _run_cell(self, cell_id: str) -> RunResult:
        if not self.store.nb.has(cell_id):
            return RunResult(status="aborted", cell_id=cell_id)
        cell = self.store.nb.cell(cell_id)
        arm = key_of(cell)
        if arm is not None and arm not in self.arms:
            return self._arm_gone(cell_id, arm)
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
        # The cell keeps when its run started and ended (the time in the queue is not part of it). The
        # end is written whatever stops the run: an error, an interrupt, a kernel that died.
        began = _now()
        self.store.apply_outputs([CellTiming(id=cell_id, started=began)])
        started = time.monotonic()
        try:
            reply = await self.session.execute(cell.source, on_iopub=on_iopub, arm=arm)
        finally:
            if timer is not None:
                timer.cancel()
            flush()
            self.store.apply_outputs([CellTiming(id=cell_id, started=began, ended=_now())])
        changes = await self._variable_changes(arm)
        if arm is None:
            for name in changes.removed:
                self.provenance.pop(name, None)
            for name in changes.new + changes.rebound:
                self.provenance[name] = cell_id
        return RunResult(
            status="ok" if reply["status"] == "ok" else "error",
            cell_id=cell_id,
            execution_count=reply.get("execution_count"),
            error=_error_of(reply),
            changes=changes,
            seconds=time.monotonic() - started,
            arm=arm,
            leaked=await self._leaked(arm),
        )

    def _arm_gone(self, cell_id: str, arm: str) -> RunResult:
        error = {"ename": "ArmVariablesGone", "evalue": ARM_GONE}
        output = {"output_type": "error", **error, "traceback": [ARM_GONE]}
        self.store.apply_outputs([OutClear(id=cell_id), OutAppend(id=cell_id, output=output)])
        return RunResult(status="error", cell_id=cell_id, error=error, arm=arm)

    async def _run_scratch(self, code: str, arm: str | None) -> RunResult:
        if arm is not None and arm not in self.arms:
            return RunResult(status="error", error={"ename": "ArmVariablesGone", "evalue": ARM_GONE}, arm=arm)
        capture = Notebook(cells=[Cell(id="scratch", kind="code")])
        reducer = CellOutputs("scratch", DisplayRegistry())

        def on_iopub(msg_type: str, content: dict[str, Any]) -> None:
            if msg_type == "execute_input":
                return
            for op in reducer.handle(msg_type, content):
                apply(capture, op)

        started = time.monotonic()
        call = f"__import__({HELPER_MODULE!r}).scratch({code!r})"
        reply = await self.session.execute(call, on_iopub=on_iopub, store_history=False, arm=arm)
        return RunResult(
            status="ok" if reply["status"] == "ok" else "error",
            error=_error_of(reply),
            changes=await self._variable_changes(arm),
            seconds=time.monotonic() - started,
            outputs=capture.cells[0].outputs,
            arm=arm,
            leaked=await self._leaked(arm),
        )

    # ---- variables ----
    async def _fingerprints(self, arm: str | None) -> dict[str, str] | None:
        try:
            return await self.session.helper(f"fingerprints({arm!r})")
        except (KernelBusy, KernelDied, EvaluationError):
            return None

    async def _variable_changes(self, arm: str | None) -> VariableChanges:
        """What changed in one set of variables since its last snapshot."""
        prints = await self._fingerprints(arm)
        if prints is None:
            return VariableChanges()
        previous = self._prints.get(arm, {})
        self._prints[arm] = prints
        return VariableChanges(
            new=sorted(name for name in prints if name not in previous),
            rebound=sorted(name for name in prints if name in previous and prints[name] != previous[name]),
            removed=sorted(name for name in previous if name not in prints),
        )

    async def _leaked(self, arm: str | None) -> list[str]:
        """After an arm's run: the notebook variables that differ now. The arm changed them in place."""
        if arm is None or None not in self._prints:
            return []
        return (await self._variable_changes(None)).rebound


def _now() -> str:
    """The time now in UTC, as nbformat writes the times of a run: 2026-12-05T16:43:06.574123Z."""
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _error_of(reply: dict[str, Any]) -> dict[str, str] | None:
    if reply["status"] != "error":
        return None
    return {"ename": reply.get("ename", ""), "evalue": reply.get("evalue", "")}

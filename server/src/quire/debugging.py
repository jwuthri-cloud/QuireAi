"""The room's side of the debugger: the browser's `debug.*` messages, checked, then passed on to the
notebook's Debugger (quire.kernel.debugger).

A cell runs under the debugger in turn with the other runs: it waits in the queue, and while it is
paused, the runs queued behind it (the user's, Claude's) wait too. The Variables pane and Claude's
reads of variables go on, on a kernel subshell.
"""

from typing import TYPE_CHECKING

from . import protocol as p
from .doc.arms import key_of
from .kernel.debugger import DebugError
from .kernel.interpreter import KernelUnavailable
from .kernel.session import KernelDied

if TYPE_CHECKING:
    from .hub import Connection, Room


def _refusal(room: "Room", cell_id: str) -> str | None:
    """Why this cell cannot run under the debugger now, or None."""
    if not room.store.nb.has(cell_id):
        return "That cell no longer exists."
    cell = room.store.nb.cell(cell_id)
    if cell.kind != "code":
        return "Only a code cell can run under the debugger."
    if key_of(cell) is not None:
        return "A cell of an arm cannot run under the debugger: keep the arm first."
    if room.debugger.state is not None:
        return "A cell is already running under the debugger. Stop it first."
    return None


async def start(room: "Room", message: p.DebugStartMessage) -> None:
    refusal = _refusal(room, message.cell)
    if refusal is not None:
        room.notice(refusal)
        return
    try:
        session = await room.ensure_kernel()
    except KernelUnavailable:
        return  # the reason is in the runtime state
    if session.no_debugger is not None:
        room.notice(f"Cannot debug: {session.no_debugger}.")
        return
    breakpoints = {cell: list(lines) for cell, lines in message.breakpoints.items()}
    await room.run_cells([message.cell], debug=room.debugger.hook(session, message.cell, breakpoints))


async def control(room: "Room", message: p.DebugBreakpointsMessage | p.DebugStepMessage) -> None:
    try:
        match message:
            case p.DebugBreakpointsMessage():
                await room.debugger.set_breakpoints(message.cell, list(message.lines))
            case p.DebugStepMessage(action="stop"):
                await room.debugger.stop()
            case p.DebugStepMessage(action="continue" | "next" | "stepIn" | "stepOut" as action):
                await room.debugger.step(action)
    except DebugError as error:
        room.notice(f"The debugger: {error}")
    except KernelDied:
        pass  # the runtime state says the kernel is gone


async def inspect(
    room: "Room", connection: "Connection", message: p.DebugVarsMessage | p.DebugEvalMessage
) -> None:
    """Answers the page that asked: the variables of the paused code, or the value of an expression."""
    try:
        match message:
            case p.DebugVarsMessage():
                variables = await room.debugger.variables(message.frame, message.ref)
                connection.send(p.DebugVars(id=message.id, variables=variables))
            case p.DebugEvalMessage():
                result = await room.debugger.evaluate(message.frame, message.expression)
                connection.send(p.DebugEval(id=message.id, result=result))
    except (DebugError, KernelDied) as error:
        reason = f"The debugger cannot answer: {error}."
        answer = p.DebugVars if isinstance(message, p.DebugVarsMessage) else p.DebugEval
        connection.send(answer(id=message.id, error=reason))

"""The arms of a notebook: starts a block, runs one Claude per arm, and applies the user's decision.

An arm is its own conversation with Claude (a fresh session: the context packet is a valid cold start),
with tools that only change the arm's own cells and use the arm's own copy of the variables. The arms of
a block work at the same time; their cell runs take turns on the one kernel. How a block sits in the
document is in quire.doc.arms; how an arm's variables live in the kernel is in quire.kernel.

The work of an arm is a Turn with `arm` set. It is kept in memory only: after a restart of Quire the
block still shows each arm's cells, outputs and verdict, which are in the notebook file.
"""

import asyncio
import contextlib
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .. import protocol as p
from ..context.ledger import Ledger
from ..context.tokens import clip
from ..doc import arms
from ..doc.checkpoint import TurnCheckpoint
from ..doc.model import QUIRE, Cell
from ..doc.ops import CellDelete, CellInsert, CellMeta, CellSource, OpError
from ..kernel.session import EvaluationError, KernelDied
from .backends.base import Backend, BackendError
from .conversation import Conversation, Verdict, packet_for
from .prompt import ARM_PROMPT
from .tools import ARM_SPECS, Kind, NotebookTools, ToolError

if TYPE_CHECKING:
    from ..hub import Room

LETTERS = "abcd"
VERDICT_TOKENS = 400  # an arm's verdict is cut to this in the block's summary
STOP_SECONDS = 10.0  # how long a stopped arm gets to end by itself


@dataclass
class _Run:
    group: str
    arm: str
    turn: p.Turn
    conversation: Conversation
    task: asyncio.Task[None] | None = None
    stopped: bool = False

    @property
    def working(self) -> bool:
        return self.task is not None and not self.task.done()


class Arms:
    def __init__(
        self,
        room: "Room",
        *,
        backend: Callable[[], Backend],
        model: Callable[[], str | None],
        mode: Callable[[], p.PermissionMode],
        note: Callable[[str | None, str | None, str], None],
    ) -> None:
        self.room = room
        self._backend = backend  # the backend of the chat that starts a block: its arms run on it too
        self._model = model
        self._mode = mode
        self._note = note  # (asking cell, asking turn, text): adds a line to the answer that started a block
        self._runs: dict[str, _Run] = {}  # arm key -> its work, for the blocks started since Quire started
        self._asked_in: dict[str, str | None] = {}  # block id -> the turn that started it

    @property
    def turns(self) -> list[p.Turn]:
        return [run.turn for run in self._runs.values()]

    # ---- starting ----
    async def start(self, goal: str, listed: Any, *, origin: str | None, turn: str | None) -> str:
        """Makes a block below the asking cell and starts its arms. Returns what Claude is told."""
        if any(run.working for run in self._runs.values()):
            raise ToolError(
                "Arms are still working in this notebook. Wait until they end, or the user stops them."
            )
        if not isinstance(listed, list) or not arms.MIN_ARMS <= len(listed) <= arms.MAX_ARMS:
            raise ToolError(f"Give {arms.MIN_ARMS} to {arms.MAX_ARMS} arms.")
        entries = []
        for letter, item in zip(LETTERS, listed, strict=False):
            fields = item if isinstance(item, dict) else {}
            title, instruction = (
                str(fields.get("title", "")).strip(),
                str(fields.get("instruction", "")).strip(),
            )
            if not title or not instruction:
                raise ToolError("Every arm needs a title and an instruction.")
            entries.append(arms.Arm(id=letter, title=title, instruction=instruction))
        await self.room.ensure_kernel()
        executor = self.room.executor
        assert executor is not None
        block = arms.Block(id=uuid.uuid4().hex[:8], goal=str(goal).strip(), origin=origin, arms=entries)
        store = self.room.store
        after = origin is not None and store.nb.has(origin)
        index = arms.end_of(store.nb.cells, store.nb.index_of(origin)) + 1 if after else len(store.nb.cells)
        header = Cell(
            kind="markdown", source=arms.render(block), metadata={QUIRE: {arms.ARMS: block.model_dump()}}
        )
        store.apply([CellInsert(index=index, cell=header)], "agent", actor=turn)
        try:
            await executor.fork([arms.key(block.id, arm.id) for arm in block.arms])
        except (KernelDied, EvaluationError) as error:
            store.apply([CellDelete(id=header.id)], "agent", actor=turn)
            raise ToolError(f"The arms could not start: {error}") from None
        self._asked_in[block.id] = turn
        for arm in block.arms:
            self._launch(block, arm)
        position = next(
            n for n, cell in enumerate(arms.main_view(store.nb.cells), start=1) if cell.id == header.id
        )
        names = ", ".join(f"{arm.id.upper()} · {arm.title}" for arm in block.arms)
        return (
            f"Started {len(block.arms)} arms in block #{position}: {names}.\n"
            "They work on their own from now on, and the block shows each one's result when it ends. "
            "End your turn: tell the user in one line that the arms started."
        )

    def _launch(self, block: arms.Block, arm: arms.Arm) -> None:
        turn = p.Turn(
            id=uuid.uuid4().hex[:10],
            prompt=arm.instruction,
            arm=p.ArmRef(group=block.id, id=arm.id),
            status="running",
            started_at=time.time(),
        )
        tools = NotebookTools(self.room, arm=(block.id, arm.id))
        tools.begin(None, TurnCheckpoint(self.room.store, turn.id, {arms.ARM: arms.tag(block.id, arm.id)}))
        conversation = Conversation(
            self.room,
            tools,
            backend=self._backend(),
            system_prompt=ARM_PROMPT,
            specs=ARM_SPECS,
            policy=self._policy,
            after_change=self._publish,
        )
        conversation.model = self._model()
        run = _Run(block.id, arm.id, turn, conversation)
        self._runs[arms.key(block.id, arm.id)] = run
        self._publish(turn)
        run.task = asyncio.get_running_loop().create_task(self._work(run, block, arm))

    def _policy(self, kind: Kind) -> Verdict:
        """The user approved the block when it started: an arm then works inside it without asking."""
        return "allow" if kind == "read" or self._mode() != "read" else "deny"

    def _publish(self, turn: p.Turn) -> None:
        self.room.broadcast(p.TurnMessage(turn=turn))

    async def _work(self, run: _Run, block: arms.Block, arm: arms.Arm) -> None:
        turn, conversation = run.turn, run.conversation
        started = time.monotonic()
        name = arm.id.upper()
        try:
            packet, report = await packet_for(
                self.room, turn, conversation.tools, Ledger(), arm=f"{name} ({arm.title})"
            )
            turn.context_tokens = report.tokens
            self.room.broadcast(p.ContextMessage(report=report))
            task = (
                f'<arm name="{name}" of="{len(block.arms)}" title="{arm.title}">\n'
                f"Goal of all arms: {block.goal}\nYour approach: {arm.instruction}\n</arm>"
            )
            await conversation.exchange(turn, f"{packet}\n\n{task}")
        except BackendError as error:
            turn.error = conversation.backend.fix(str(error))
        except (OSError, OpError) as error:  # OpError: the block went away meanwhile
            turn.error = conversation.backend.fix(f"{type(error).__name__}: {error}")
        finally:
            stopped = run.stopped or conversation.interrupted
            turn.status = "interrupted" if stopped else "error" if turn.error else "done"
            turn.seconds = time.monotonic() - started
            self._summarize(run)
            self._publish(turn)
            await conversation.drop()

    def _summarize(self, run: _Run) -> None:
        """Writes how an arm ended into its block's header: state, verdict, what it changed in place."""
        store = self.room.store
        try:
            header = store.nb.cells[arms.header_index(store.nb.cells, run.group)]
        except OpError:
            return  # the block was kept or discarded while the arm was ending
        block = arms.block_of(header)
        assert block is not None
        entry = block.arm(run.arm)
        turn = run.turn
        entry.status = "stopped" if turn.status == "interrupted" else "error" if turn.error else "done"
        verdict = turn.answer[run.conversation.verdict_from :].strip() or turn.error or ""
        entry.verdict = clip(verdict, VERDICT_TOKENS, "The arm's tab has all of it.")
        entry.leaked = sorted(run.conversation.tools.leaked)
        ops = [
            CellMeta(id=header.id, patch={arms.ARMS: block.model_dump()}),
            CellSource(id=header.id, source=arms.render(block)),
        ]
        store.apply(ops, "agent", actor=turn.id)

    # ---- the user's decisions ----
    async def decide(self, message: p.ArmsMessage) -> None:
        action, group, arm = message.action, message.group, message.arm
        if action == "stop":
            await self.stop(group, arm)
        elif action == "discard":
            await self._discard(group)
        elif action == "new":
            await self._new(group, message.cell)
        elif action == "add":
            await self._add(group)
        elif action == "rename":
            self._rename(group, arm, (message.title or "").strip())
        elif arm is not None:
            await self._keep(group, arm)

    # ---- blocks the user makes by hand: no agent, so no instruction, verdict or turn ----
    async def _new(self, group: str, below: str | None) -> None:
        """Makes block `group` below cell `below` (after its block, if it is in one): two empty arms."""
        store = self.room.store
        cells = store.nb.cells
        if not group or len(group) > 32 or any(block.id == group for _, block in arms.blocks(cells)):
            self.room.notice("That block of arms could not be made.")
            return
        index = len(cells)
        if below is not None and store.nb.has(below):
            at = store.nb.index_of(below)
            member = arms.member_of(cells[at])
            at = arms.header_index(cells, member[0]) if member is not None else at
            index = arms.end_of(cells, at) + 1
        block = arms.Block(
            id=group, goal="New arms", arms=[_manual(letter) for letter in LETTERS[: arms.MIN_ARMS]]
        )
        header = Cell(
            kind="markdown", source=arms.render(block), metadata={QUIRE: {arms.ARMS: block.model_dump()}}
        )
        made = [header, *(_member(group, arm.id) for arm in block.arms)]
        store.apply([CellInsert(index=index + n, cell=cell) for n, cell in enumerate(made)], "user")
        await self._fork(block.id, [arm.id for arm in block.arms])

    async def _add(self, group: str) -> None:
        block = self._block(group)
        if block is None or len(block.arms) >= arms.MAX_ARMS:
            return
        letter = next(letter for letter in LETTERS if all(arm.id != letter for arm in block.arms))
        block.arms.append(_manual(letter))
        store = self.room.store
        header = store.nb.cells[arms.header_index(store.nb.cells, group)]
        end = arms.end_of(store.nb.cells, arms.header_index(store.nb.cells, group)) + 1
        store.apply(
            [*_header_ops(header.id, block), CellInsert(index=end, cell=_member(group, letter))], "user"
        )
        await self._fork(group, [letter])

    def _rename(self, group: str, arm: str | None, title: str) -> None:
        block = self._block(group)
        if block is None or not title or (arm is not None and all(entry.id != arm for entry in block.arms)):
            return
        if arm is None:
            block.goal = title
        else:
            block.arm(arm).title = title
        store = self.room.store
        store.apply(_header_ops(store.nb.cells[arms.header_index(store.nb.cells, group)].id, block), "user")

    async def _fork(self, group: str, ids: list[str]) -> None:
        """Gives new arms their own copy of the notebook's variables, as they are now."""
        try:
            await self.room.ensure_kernel()
            assert self.room.executor is not None
            await self.room.executor.fork([arms.key(group, arm) for arm in ids])
        except (KernelDied, EvaluationError) as error:
            self.room.notice(f"The arms have no variables of their own: {error}")

    async def stop(self, group: str | None = None, arm: str | None = None) -> None:
        """Stops arms that are working: one arm, the arms of one block, or every arm."""
        runs = [
            run
            for run in self._runs.values()
            if run.working and group in (None, run.group) and arm in (None, run.arm)
        ]
        for run in runs:
            run.stopped = True
            if run.conversation.turn is not None and run.conversation.connected:
                await run.conversation.interrupt()
            elif run.task is not None:
                run.task.cancel()  # it has not reached Claude yet
            if self.room.executor is not None:
                await self.room.executor.stop_arm(arms.key(run.group, run.arm))
        tasks = [run.task for run in runs if run.task is not None]
        if tasks:
            _, late = await asyncio.wait(tasks, timeout=STOP_SECONDS)
            for task in late:
                task.cancel()
            if late:
                await asyncio.wait(late)

    def _block(self, group: str) -> arms.Block | None:
        cells = self.room.store.nb.cells
        try:
            return arms.block_of(cells[arms.header_index(cells, group)])
        except OpError:
            self.room.notice("That block of arms is no longer in the notebook.")
            return None

    async def _keep(self, group: str, arm: str) -> None:
        block = self._block(group)
        if block is None or all(entry.id != arm for entry in block.arms):
            return
        await self.stop(group)
        store, executor = self.room.store, self.room.executor
        key = arms.key(group, arm)
        changed: dict[str, list[str]] | None = None
        if executor is not None and key in executor.arms:
            changed = await executor.adopt(key)
        kept = [cell.id for cell in store.nb.cells if arms.member_of(cell) == (group, arm)]
        store.apply(arms.keep_ops(store.nb.cells, group, arm), "user")
        await self._forget(block)
        self.room.kept(kept, [] if changed is None else changed["bound"])
        name = f"{arm.upper()} · {block.arm(arm).title}"
        self._note(block.origin, self._asked_in.pop(group, None), f"Kept arm {name}.")
        if changed is None:
            self.room.notice(
                f"Kept the cells of arm {name}. Its variables were gone (the kernel was restarted since): "
                "run the cells to make them again."
            )
        elif changed["overwritten"]:
            names = ", ".join(changed["overwritten"])
            self.room.notice(f"Arm {name} replaced variables that changed after the arms started: {names}.")

    async def _discard(self, group: str) -> None:
        block = self._block(group)
        if block is None:
            return
        await self.stop(group)
        store = self.room.store
        store.apply(arms.discard_ops(store.nb.cells, group), "user")
        await self._forget(block)
        self._note(block.origin, self._asked_in.pop(group, None), f"Discarded the {len(block.arms)} arms.")

    async def _forget(self, block: arms.Block) -> None:
        keys = [arms.key(block.id, arm.id) for arm in block.arms]
        if self.room.executor is not None:
            with contextlib.suppress(KernelDied, EvaluationError):  # the variables are gone either way
                await self.room.executor.drop(keys)
        for key in keys:
            self._runs.pop(key, None)

    async def close(self) -> None:
        for run in self._runs.values():
            if run.task is not None:
                run.task.cancel()
            await run.conversation.drop()


def _manual(letter: str) -> arms.Arm:
    return arms.Arm(id=letter, title=f"Arm {letter.upper()}", instruction="", status="done")


def _member(group: str, arm: str) -> Cell:
    return Cell(kind="code", source="", metadata={QUIRE: {arms.ARM: arms.tag(group, arm)}})


def _header_ops(header: str, block: arms.Block) -> list[CellMeta | CellSource]:
    return [
        CellMeta(id=header, patch={arms.ARMS: block.model_dump()}),
        CellSource(id=header, source=arms.render(block)),
    ]

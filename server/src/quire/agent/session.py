"""The notebook's agent: one open chat with Claude, fed by agent cells and the side panel alike.

Turns run one at a time. Each turn sends a context packet plus the prompt, streams the answer, and
records the cell edits it made in a checkpoint the user can keep or undo.

A notebook can have many chats; one is open. Each chat has its own turns and its own Claude session,
so opening an earlier chat brings back its timeline and Claude still knows that conversation.

The Claude session is a cache, not a store: every packet is valid on a cold start, so the session can
be dropped at any time (context nearly full, failed resume, the user asks) without losing anything.

Claude runs through the local `claude` command and its existing login. No API key is read or set here.

The talk with Claude itself (the session, its tool calls and approvals) is a Conversation. The chat that
is open is one; each arm of a block of arms is another, and those run beside the chat (quire.agent.arms).
"""

import asyncio
import time
import uuid
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_agent_sdk import ClaudeSDKClient, ClaudeSDKError

from .. import protocol as p
from ..context.ledger import Ledger
from ..doc.checkpoint import TurnCheckpoint
from ..doc.ops import CellMeta
from .arms import Arms
from .attachments import AttachmentError, to_blocks
from .conversation import Connect, Conversation, Verdict, packet_for
from .prompt import PromptStore, version_of
from .sidecar import SavedChat, SavedLedger, SavedState, Sidecar, new_chat_id, title_of
from .tools import MAIN_SPECS, Kind, NotebookTools

if TYPE_CHECKING:
    from ..hub import Room

ROTATE_AT = 0.6  # start a new Claude session when its context window is this full
NO_CLAUDE = (
    "The `claude` command was not found. Install Claude Code, set up its sign-in, then start Quire again."
)
BUSY = "Claude is working. Interrupt the turn first."


class NotebookAgent:
    def __init__(
        self,
        room: "Room",
        *,
        cli_path: str | None,
        model: str | None,
        folder: Path,
        prompts: PromptStore,
        connect: Connect = ClaudeSDKClient,
    ) -> None:
        self.room = room
        self.state = p.AgentState(available=cli_path is not None, reason=None if cli_path else NO_CLAUDE)
        self.turns: list[p.Turn] = []
        self._prompts = prompts
        self._prompt = prompts.text()  # the system prompt of this chat's Claude session
        self._model = model  # in use: `--model`, else the choice below
        self._picked: str | None = None  # the model chosen in the UI; kept in the sidecar
        self._sidecar = Sidecar(folder)
        self._ledger = Ledger()
        self._arms = Arms(
            room,
            cli_path=cli_path,
            connect=connect,
            model=lambda: self._model,
            mode=lambda: self.state.mode,
            note=self._note,
        )
        self._tools = NotebookTools(room, start_arms=self._start_arms)
        self._chat = Conversation(
            room,
            self._tools,
            cli_path=cli_path,
            connect=connect,
            system_prompt=self._prompt,
            specs=MAIN_SPECS,
            policy=self._policy,
            on_init=self._on_init,
            after_change=self._changed,
        )
        self._queue: deque[p.Turn] = deque()
        self._worker: asyncio.Task[None] | None = None
        self._current: p.Turn | None = None
        self._checkpoints: dict[str, TurnCheckpoint] = {}
        self._attached: dict[str, list[dict[str, Any]]] = {}  # turn id -> its files, until the turn ends
        self._restore()
        self.state.model = self.state.model_choice = self._model

    # ---- chats and saved state ----
    def _restore(self) -> None:
        saved = self._sidecar.load()
        if saved is not None:
            self._picked = saved.model
            if self._model is None:
                self._model = saved.model
            self.state.chats = saved.chats
            chat = None if saved.current is None else self._sidecar.load_chat(saved.current)
            if chat is not None and any(info.id == saved.current for info in saved.chats):
                self._enter(saved.current, chat)
                return
        self._start_chat()

    def _info(self) -> p.ChatInfo:
        return next(info for info in self.state.chats if info.id == self.state.chat)

    def _start_chat(self) -> None:
        """Opens a new, empty chat. It is listed at once, and saved with its first turn."""
        info = p.ChatInfo(id=new_chat_id(), updated_at=time.time())
        self.state.chats.append(info)
        self._enter(info.id, SavedChat(prompt_version=version_of(self._prompts.text())))

    def _enter(self, chat_id: str, chat: SavedChat) -> None:
        for turn in chat.turns:
            if turn.status in ("queued", "running"):
                turn.status = "interrupted"
            if turn.id not in self._checkpoints:  # checkpoints live in memory: after a restart they are final
                for cell in turn.checkpoint.cells:
                    if cell.state in ("open", "conflict"):
                        cell.state = "kept"
        self.turns = chat.turns
        self.state.chat = chat_id
        self.state.context_used = None
        # A session made with another system prompt is not resumed: the chat goes on in a new one.
        self._prompt = self._prompts.text()
        resume = chat.prompt_version == version_of(self._prompt) and chat.session_id is not None
        self._chat.session_id = chat.session_id if resume else None
        self.state.session_turns = chat.session_turns if resume else 0
        ledger = chat.ledger if resume else SavedLedger()
        self._ledger = Ledger(primed=ledger.primed, cells=ledger.cells, variables=ledger.variables)

    async def _leave_chat(self) -> None:
        self._save()
        await self._chat.drop()
        if not self.turns:  # a chat nothing was asked in leaves no trace
            self.state.chats.remove(self._info())

    def _save(self) -> None:
        ledger = self._ledger
        if self.turns:
            self._sidecar.save_chat(
                self._info().id,
                SavedChat(
                    prompt_version=version_of(self._prompt),
                    session_id=self._chat.session_id,
                    session_turns=self.state.session_turns,
                    ledger=SavedLedger(primed=ledger.primed, cells=ledger.cells, variables=ledger.variables),
                    turns=list(self.turns),
                ),
            )
        chats = [info for info in self.state.chats if info.turns]
        self._sidecar.save(SavedState(model=self._picked, current=self.state.chat, chats=chats))

    # ---- what the Room calls ----
    def ask(self, cell_id: str | None, prompt: str, attachments: list[p.Attachment]) -> None:
        if not self.state.available:
            self.room.notice(self.state.reason or NO_CLAUDE)
            return
        if cell_id is not None:
            cell = self.room.store.nb.cell(cell_id)
            if cell.kind != "agent":
                raise ValueError(f"cell {cell_id!r} is not an agent cell")
            prompt = cell.source
        prompt = prompt.strip()
        if not prompt:
            self.room.notice("Write a question for Claude first.")
            return
        try:
            blocks, files = to_blocks([] if cell_id is not None else attachments)
        except AttachmentError as error:
            self.room.notice(str(error))
            return
        turn = p.Turn(
            id=uuid.uuid4().hex[:10], cell=cell_id, prompt=prompt, attachments=files, started_at=time.time()
        )
        if blocks:
            self._attached[turn.id] = blocks
        self.turns.append(turn)
        self._queue.append(turn)
        info = self._info()
        info.title = info.title or title_of(prompt)
        info.turns, info.updated_at = len(self.turns), turn.started_at
        self._publish(turn)
        self._publish_state()
        if self._worker is None or self._worker.done():
            self._worker = asyncio.get_running_loop().create_task(self._drain())

    async def interrupt(self) -> None:
        if self._current is not None:
            await self._chat.interrupt()

    def answer_permission(self, request_id: str, allow: bool, message: str | None) -> None:
        self._chat.answer_permission(request_id, allow, message)

    def set_mode(self, mode: p.PermissionMode) -> None:
        self.state.mode = mode
        self._publish_state()

    async def set_model(self, model: str | None) -> None:
        if self._current is not None or self._queue:
            self.room.notice("Claude is working. Change the model after this turn.")
            return
        if model == self._model:
            return
        self._model = self._picked = model
        self.state.model_choice = model
        self.state.model = model  # the name as chosen, until Claude reports the model id on the next turn
        # A session gets its model when it starts: the next turn resumes this one with the new model.
        await self._chat.drop()
        self._save()
        self._publish_state()

    async def new_chat(self) -> None:
        if self._current is not None or self._queue:
            self.room.notice(BUSY)
            return
        if not self.turns:
            return  # the open chat is new already
        await self._leave_chat()
        self._start_chat()
        self._opened()

    async def open_chat(self, chat_id: str) -> None:
        if self._current is not None or self._queue:
            self.room.notice(BUSY)
            return
        if chat_id == self.state.chat:
            return
        info = next((info for info in self.state.chats if info.id == chat_id), None)
        chat = None if info is None else self._sidecar.load_chat(chat_id)
        if info is None or chat is None:
            if info is not None:
                self.state.chats.remove(info)
                self._publish_state()
            self.room.notice("That chat could not be opened: its saved file is missing or damaged.")
            return
        await self._leave_chat()
        self._enter(chat_id, chat)
        self._opened()

    def _opened(self) -> None:
        self._save()
        self.room.broadcast(p.TurnsMessage(turns=self.turns))
        self._publish_state()

    def decide_checkpoint(self, turn_id: str, action: str, cells: list[str] | None, force: bool) -> None:
        checkpoint = self._checkpoints.get(turn_id)
        turn = next((turn for turn in self.turns if turn.id == turn_id), None)
        if checkpoint is None or turn is None:
            self.room.notice("Those edits can no longer be undone here: Quire was restarted since.")
            return
        if action == "keep":
            checkpoint.keep(cells)
        else:
            checkpoint.undo(cells, force=force)
        self._sync_checkpoint(turn)
        self._publish(turn)
        self._save()

    # ---- arms ----
    @property
    def arm_turns(self) -> list[p.Turn]:
        return self._arms.turns

    async def decide_arms(self, action: str, group: str, arm: str | None) -> None:
        await self._arms.decide(action, group, arm)

    async def halt_arms(self) -> None:
        await self._arms.stop()

    async def _start_arms(self, goal: str, listed: list[dict[str, str]], asking: str | None) -> str:
        turn = None if self._current is None else self._current.id
        return await self._arms.start(goal, listed, origin=asking, turn=turn)

    def _note(self, cell_id: str | None, turn_id: str | None, text: str) -> None:
        """Adds a line to the answer that started a block of arms: what the user decided about it."""
        turn = next((turn for turn in self.turns if turn.id == turn_id), None)
        if turn is not None:
            turn.answer = f"{turn.answer.rstrip()}\n\n{text}".strip()
            self._publish(turn)
            self._save()
        nb = self.room.store.nb
        if cell_id is not None and nb.has(cell_id) and nb.cell(cell_id).kind == "agent":
            answer = f"{str(nb.cell(cell_id).flags.get('answer', '')).rstrip()}\n\n{text}".strip()
            self.room.store.apply([CellMeta(id=cell_id, patch={"answer": answer})], "agent", actor=turn_id)

    async def close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
        await self._arms.close()
        await self._chat.drop()
        self._save()

    # ---- publishing ----
    def _publish(self, turn: p.Turn) -> None:
        self.room.broadcast(p.TurnMessage(turn=turn))

    def _publish_state(self) -> None:
        self.room.broadcast(p.AgentStateMessage(agent=self.state))

    def _sync_checkpoint(self, turn: p.Turn) -> None:
        checkpoint = self._checkpoints[turn.id]
        turn.checkpoint = p.Checkpoint(
            cells=[
                p.CheckpointCell(
                    id=entry.cell_id,
                    change=entry.change,
                    state=entry.state,
                    before=entry.before.source if entry.before is not None else None,
                )
                for entry in checkpoint.tracked.values()
            ],
            kernel=self._tools.effects.model_copy() if turn is self._current else turn.checkpoint.kernel,
        )

    # ---- running turns ----
    async def _drain(self) -> None:
        while self._queue:
            await self._run(self._queue.popleft())

    async def _run(self, turn: p.Turn) -> None:
        self._current = turn
        turn.status = "running"
        self.state.busy = True
        self._checkpoints[turn.id] = TurnCheckpoint(self.room.store, turn.id)
        self._tools.begin(turn.cell, self._checkpoints[turn.id])
        self._publish(turn)
        self._publish_state()
        started = time.monotonic()
        try:
            await self._converse(turn)
        except (ClaudeSDKError, OSError) as error:
            turn.error = f"{type(error).__name__}: {error}"
            self._ledger.reset()  # Claude may not have seen the packet: send a full one next time
            await self._chat.drop()
        finally:
            if self._chat.interrupted:
                turn.status = "interrupted"
            else:
                turn.status = "error" if turn.error else "done"
            turn.seconds = time.monotonic() - started
            turn.permission = None
            self._attached.pop(turn.id, None)
            self._sync_checkpoint(turn)
            self._current = None
            self._info().updated_at = time.time()
            self.state.busy = bool(self._queue)
            if turn.cell is not None and self.room.store.nb.has(turn.cell):
                patch = {"answer": turn.answer, "status": turn.status}
                self.room.store.apply([CellMeta(id=turn.cell, patch=patch)], "agent", actor=turn.id)
            self._publish(turn)
            self._publish_state()
            self._save()

    async def _converse(self, turn: p.Turn) -> None:
        prompt = self._prompts.text()
        if prompt != self._prompt:
            # The user edited the system prompt. A session keeps the prompt it started with, so this chat
            # goes on in a new one.
            if self._chat.session_id is not None:
                self.room.notice(
                    "The system prompt changed: Claude starts a fresh session here. "
                    "It gets the whole notebook again, but not the earlier talk."
                )
            await self._forget_session()
            self._prompt = prompt
        used, limit = self.state.context_used, self.state.context_max
        if used and limit and used / limit >= ROTATE_AT:
            await self._forget_session()
            self.room.notice(
                "Claude's context was getting full: started a fresh session with a full summary."
            )
        resuming = not self._chat.connected and self._chat.session_id is not None
        try:
            await self._exchange(turn)
        except ClaudeSDKError:
            if not resuming:
                raise
            turn.error = "resume failed"
        if resuming and turn.error and not turn.answer and not turn.tools and not self._chat.interrupted:
            self.room.notice("The earlier Claude session could not be resumed: started a new one.")
            turn.error = None
            await self._forget_session()
            await self._exchange(turn)

    async def _exchange(self, turn: p.Turn) -> None:
        packet, report = await packet_for(self.room, turn, self._tools, self._ledger)
        turn.context_tokens = report.tokens
        self.room.broadcast(p.ContextMessage(report=report))
        text = f"{packet}\n\n{turn.prompt}"
        files = self._attached.get(turn.id)
        self._chat.model, self._chat.system_prompt = self._model, self._prompt
        usage = await self._chat.exchange(
            turn, text if not files else [*files, {"type": "text", "text": text}]
        )
        self.state.session_turns += 1
        self.state.context_used, self.state.context_max = usage.get("totalTokens"), usage.get("maxTokens")
        if turn.usage is not None:
            turn.usage.context_used, turn.usage.context_max = self.state.context_used, self.state.context_max

    async def _forget_session(self) -> None:
        await self._chat.drop()
        self._chat.session_id = None
        self._ledger.reset()
        self.state.session_turns = 0
        self.state.context_used = None

    # ---- what the conversation reports ----
    def _on_init(self, data: dict[str, Any]) -> None:
        self.state.model = data.get("model")
        self.state.login = data.get("apiKeySource")
        self._publish_state()

    def _changed(self, turn: p.Turn) -> None:
        """A tool edited the notebook or ran something."""
        self._sync_checkpoint(turn)
        self._publish(turn)

    def _policy(self, kind: Kind) -> Verdict:
        mode = self.state.mode
        if kind == "read" or mode == "auto":
            return "allow"
        if mode == "read":
            return "deny"
        return "allow" if kind == "write" else "ask"  # edits are proposals: the user keeps or undoes them

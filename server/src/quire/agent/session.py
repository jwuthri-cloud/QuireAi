"""The notebook's agent: one open chat with Claude, fed by agent cells and the side panel alike.

Turns run one at a time. Each turn sends a context packet plus the prompt, streams the answer, and
records the cell edits it made in a checkpoint the user can keep or undo.

A notebook can have many chats; one is open. Each chat has its own turns and its own Claude session,
so opening an earlier chat brings back its timeline and Claude still knows that conversation.

The Claude session is a cache, not a store: every packet is valid on a cold start, so the session can
be dropped at any time (context nearly full, failed resume, the user asks) without losing anything.

Claude runs through the local `claude` command and its existing login. No API key is read or set here.
"""

import asyncio
import contextlib
import json
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from .. import protocol as p
from ..context.ledger import Ledger
from ..context.packet import BUDGET, PacketInput, build, mentions
from ..context.variables import format_detail
from ..doc.checkpoint import TurnCheckpoint
from ..doc.ops import CellMeta
from ..kernel.session import EvaluationError, KernelBusy, KernelDied
from .attachments import AttachmentError, to_blocks
from .prompt import PromptStore, version_of
from .sidecar import SavedChat, SavedLedger, SavedState, Sidecar, new_chat_id, title_of
from .tools import KINDS, SERVER, NotebookTools, ToolError, ToolResult, sdk_server

if TYPE_CHECKING:
    from ..hub import Room

ROTATE_AT = 0.6  # start a new Claude session when its context window is this full
TOOL_PREFIX = f"mcp__{SERVER}__"
NO_CLAUDE = (
    "The `claude` command was not found. Install Claude Code, set up its sign-in, then start Quire again."
)
BUSY = "Claude is working. Interrupt the turn first."
READ_ONLY = (
    "The notebook is in read-only mode: you can read cells and variables but not edit or run anything. "
    "Tell the user what you would do; they can switch the mode in the side panel."
)


def _with_fix(error: str) -> str:
    """Adds what to do to an error of the `claude` command that the user can fix."""
    if any(word in error.lower() for word in ("authenticate", "oauth", "log in", "login")):
        return (
            f"{error}\nFix: `claude` on this machine is not signed in. Run `claude` in a terminal and "
            "sign in with /login. On a machine that uses workload identity federation instead of a login, "
            "do not use /login: check that its identity token is fresh. Then ask again."
        )
    return error


async def _user_message(content: str | list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """One user message in the form the SDK streams to `claude`: the only form that can carry images."""
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


class NotebookAgent:
    def __init__(
        self,
        room: "Room",
        *,
        cli_path: str | None,
        model: str | None,
        folder: Path,
        prompts: PromptStore,
        connect: Callable[[ClaudeAgentOptions], Any] = ClaudeSDKClient,
    ) -> None:
        self.room = room
        self.state = p.AgentState(available=cli_path is not None, reason=None if cli_path else NO_CLAUDE)
        self.turns: list[p.Turn] = []
        self._cli_path = cli_path
        self._prompts = prompts
        self._prompt = prompts.text()  # the system prompt of this chat's Claude session
        self._model = model  # in use: `--model`, else the choice below
        self._picked: str | None = None  # the model chosen in the UI; kept in the sidecar
        self._connect = connect
        self._sidecar = Sidecar(folder)
        self._ledger = Ledger()
        self._session_id: str | None = None
        self._client: Any = None
        self._tools = NotebookTools(room)
        self._queue: deque[p.Turn] = deque()
        self._worker: asyncio.Task[None] | None = None
        self._current: p.Turn | None = None
        self._interrupted = False
        self._streamed = False  # text deltas arrived for the assistant message being received
        self._checkpoints: dict[str, TurnCheckpoint] = {}
        self._attached: dict[str, list[dict[str, Any]]] = {}  # turn id -> its files, until the turn ends
        self._permissions: dict[str, asyncio.Future[tuple[bool, str | None]]] = {}
        self._call_ids: dict[str, str] = {}  # tool name + arguments -> tool_use id, from the permission step
        self._denied: set[str] = set()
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
        self._session_id = chat.session_id if resume else None
        self.state.session_turns = chat.session_turns if resume else 0
        ledger = chat.ledger if resume else SavedLedger()
        self._ledger = Ledger(primed=ledger.primed, cells=ledger.cells, variables=ledger.variables)

    async def _leave_chat(self) -> None:
        self._save()
        await self._drop_client()
        if not self.turns:  # a chat nothing was asked in leaves no trace
            self.state.chats.remove(self._info())

    def _save(self) -> None:
        ledger = self._ledger
        if self.turns:
            self._sidecar.save_chat(
                self._info().id,
                SavedChat(
                    prompt_version=version_of(self._prompt),
                    session_id=self._session_id,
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
        if self._current is None or self._client is None:
            return
        self._interrupted = True
        for future in self._permissions.values():
            if not future.done():
                future.set_result((False, "The user interrupted the turn."))
        await self._client.interrupt()

    def answer_permission(self, request_id: str, allow: bool, message: str | None) -> None:
        future = self._permissions.get(request_id)
        if future is not None and not future.done():
            future.set_result((allow, message))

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
        await self._drop_client()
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

    async def close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
        await self._drop_client()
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
        self._current, self._interrupted = turn, False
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
            await self._drop_client()
        finally:
            if self._interrupted:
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
            if self._session_id is not None:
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
        resuming = self._client is None and self._session_id is not None
        try:
            await self._exchange(turn)
        except ClaudeSDKError:
            if not resuming:
                raise
            turn.error = "resume failed"
        if resuming and turn.error and not turn.answer and not turn.tools and not self._interrupted:
            self.room.notice("The earlier Claude session could not be resumed: started a new one.")
            turn.error = None
            await self._forget_session()
            await self._exchange(turn)

    async def _exchange(self, turn: p.Turn) -> None:
        packet, report = await self._packet(turn)
        turn.context_tokens = report.tokens
        self.room.broadcast(p.ContextMessage(report=report))
        client = await self._connected()
        text = f"{packet}\n\n{turn.prompt}"
        files = self._attached.get(turn.id)
        content = text if not files else [*files, {"type": "text", "text": text}]
        await client.query(_user_message(content))
        async for message in client.receive_response():
            self._on_message(turn, message)
        usage = await client.get_context_usage()
        self.state.context_used, self.state.context_max = usage.get("totalTokens"), usage.get("maxTokens")
        if turn.usage is not None:
            turn.usage.context_used, turn.usage.context_max = self.state.context_used, self.state.context_max

    async def _packet(self, turn: p.Turn) -> tuple[str, p.ContextReport]:
        room = self.room
        session = room.session
        alive = session is not None and session.state in ("idle", "busy")
        fingerprints: dict[str, str] | None = None
        inspected: dict[str, str] = {}
        if session is not None and alive:
            try:
                fingerprints = await session.helper("fingerprints()")
                for name in mentions(turn.prompt).variables:
                    inspected[name] = format_detail(await session.helper(f"inspect({name!r})"))
            except (KernelBusy, KernelDied, EvaluationError):
                pass  # the packet then simply carries less; Claude can still ask through its tools
        runtime = room.runtime()
        kernel = runtime.kernel
        inputs = PacketInput(
            name=Path(room.relative).name,
            cells=room.store.nb.cells,
            asking=turn.cell,
            prompt=turn.prompt,
            kernel="not started" if kernel.state == "off" else f"{kernel.state} ({kernel.label})",
            variables=room.variables if alive else None,
            fingerprints=fingerprints,
            graph=room.graph,
            stale=set(runtime.stale),
            running=runtime.running,
            inspected=inspected,
        )
        text, sections, mode = build(inputs, self._ledger)
        tokens = sum(section.tokens for section in sections)
        return text, p.ContextReport(turn=turn.id, mode=mode, sections=sections, tokens=tokens, budget=BUDGET)

    # ---- the Claude session ----
    async def _connected(self) -> Any:
        if self._client is None:
            options = ClaudeAgentOptions(
                cli_path=self._cli_path,
                model=self._model,
                system_prompt=self._prompt,
                tools=[],  # no built-in tools: no files, no shell
                mcp_servers={SERVER: sdk_server(self._call_tool)},
                strict_mcp_config=True,  # none of the user's own MCP servers
                setting_sources=[],  # none of the user's Claude Code settings, hooks or CLAUDE.md
                env={"ENABLE_TOOL_SEARCH": "false"},
                include_partial_messages=True,
                can_use_tool=self._can_use_tool,
                resume=self._session_id,
                cwd=str(self.room.path.parent),
            )
            client = self._connect(options)
            await client.connect()
            self._client = client
        return self._client

    async def _drop_client(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(ClaudeSDKError, OSError):  # it is going away either way
                await client.disconnect()

    async def _forget_session(self) -> None:
        await self._drop_client()
        self._session_id = None
        self._ledger.reset()
        self.state.session_turns = 0
        self.state.context_used = None

    # ---- messages from Claude ----
    def _on_message(self, turn: p.Turn, message: Any) -> None:
        match message:
            case SystemMessage(subtype="init"):
                self.state.model = message.data.get("model")
                self.state.login = message.data.get("apiKeySource")
                self._publish_state()
            case StreamEvent():
                self._on_stream(turn, message.event)
            case AssistantMessage():
                for block in message.content:
                    if isinstance(block, ToolUseBlock):
                        self._call(turn, block.id, block.name, block.input)
                    elif isinstance(block, TextBlock) and not self._streamed:
                        self._append(turn, "answer", block.text)
                self._streamed = False
            case UserMessage():
                blocks = message.content if isinstance(message.content, list) else []
                for block in blocks:
                    if isinstance(block, ToolResultBlock):
                        self._on_tool_result(turn, block)
            case ResultMessage():
                self._session_id = message.session_id
                self.state.session_turns += 1
                usage = message.usage or {}
                turn.usage = p.Usage(
                    input=usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0),
                    cache_read=usage.get("cache_read_input_tokens", 0),
                    output=usage.get("output_tokens", 0),
                )
                if message.is_error and not self._interrupted:
                    error = message.result or "; ".join(message.errors or []) or message.subtype
                    if turn.answer.strip() == error.strip():
                        turn.answer = ""  # the CLI also streamed the error as text: show it once
                    turn.error = _with_fix(error)

    def _on_stream(self, turn: p.Turn, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "content_block_start" and event.get("content_block", {}).get("type") == "text":
            if turn.answer and not turn.answer.endswith("\n\n"):
                self._append(turn, "answer", "\n\n")  # text after a tool call starts a new paragraph
        elif kind == "content_block_delta":
            delta = event.get("delta", {})
            if delta.get("type") == "text_delta":
                self._streamed = True
                self._append(turn, "answer", delta.get("text", ""))
            elif delta.get("type") == "thinking_delta":
                self._append(turn, "thinking", delta.get("thinking", ""))

    def _append(self, turn: p.Turn, field: Literal["answer", "thinking"], text: str) -> None:
        if not text:
            return
        setattr(turn, field, getattr(turn, field) + text)
        self.room.broadcast(p.TurnDelta(turn=turn.id, field=field, text=text))

    def _call(self, turn: p.Turn, call_id: str, name: str, arguments: dict[str, Any]) -> p.ToolCall:
        call = next((call for call in turn.tools if call.id == call_id), None)
        if call is None:
            call = p.ToolCall(id=call_id, name=name.removeprefix(TOOL_PREFIX), input=arguments)
            turn.tools.append(call)
            self.room.broadcast(p.ToolMessage(turn=turn.id, call=call))
        return call

    def _on_tool_result(self, turn: p.Turn, block: ToolResultBlock) -> None:
        call = next((call for call in turn.tools if call.id == block.tool_use_id), None)
        if call is None or call.status not in ("run", "wait"):
            return  # already settled when the tool itself returned
        if block.tool_use_id in self._denied:
            call.status = "denied"
        else:
            call.status = "error" if block.is_error else "done"
        self.room.broadcast(p.ToolMessage(turn=turn.id, call=call))

    # ---- tools and permissions ----
    @staticmethod
    def _key(name: str, arguments: dict[str, Any]) -> str:
        return name + json.dumps(arguments, sort_keys=True, default=str)

    async def _call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        result = await self._tools.call(name, arguments)
        turn = self._current
        if turn is None:
            return result
        call_id = self._call_ids.pop(self._key(name, arguments), None)
        call = next(
            (
                c
                for c in turn.tools
                if c.id == call_id or (call_id is None and c.name == name and c.status == "run")
            ),
            None,
        )
        if call is not None:
            call.status = "error" if result.error else "done"
            call.summary = result.text.splitlines()[0][:200] if result.text else ""
            call.cell = result.cell
            self.room.broadcast(p.ToolMessage(turn=turn.id, call=call))
        if KINDS[name] != "read":
            self._sync_checkpoint(turn)
            self._publish(turn)
        return result

    async def _can_use_tool(
        self, name: str, arguments: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResultAllow | PermissionResultDeny:
        short = name.removeprefix(TOOL_PREFIX)
        turn = self._current
        kind = KINDS.get(short)
        if kind is None or turn is None:
            return PermissionResultDeny(message=f"{name} is not a notebook tool.")
        call_id = context.tool_use_id or uuid.uuid4().hex
        self._call_ids[self._key(short, arguments)] = call_id
        mode = self.state.mode
        if kind == "read" or mode == "auto":
            return PermissionResultAllow()
        if mode == "read":
            self._denied.add(call_id)
            return PermissionResultDeny(message=READ_ONLY)
        if kind == "write":
            return PermissionResultAllow()  # edits are proposals: the user keeps or undoes them afterwards
        allowed, message = await self._ask_user(turn, call_id, short, arguments)
        if allowed:
            return PermissionResultAllow()
        self._denied.add(call_id)
        return PermissionResultDeny(message=message or "The user declined this run.")

    async def _ask_user(
        self, turn: p.Turn, call_id: str, tool: str, arguments: dict[str, Any]
    ) -> tuple[bool, str | None]:
        if tool == "run_cell":
            try:
                position, cell = self._tools.find(arguments.get("cell", ""))
            except ToolError:
                return True, None  # an unknown cell: nothing will run, the tool itself reports it
            title, detail = f"Run cell {position}", cell.source
        else:
            title, detail = "Run scratch code", str(arguments.get("code", ""))
        request = p.PermissionRequest(
            id=uuid.uuid4().hex[:10], tool=tool, title=title, detail=detail, call=call_id
        )
        future: asyncio.Future[tuple[bool, str | None]] = asyncio.get_running_loop().create_future()
        self._permissions[request.id] = future
        call = self._call(turn, call_id, tool, arguments)
        call.status, turn.permission = "wait", request
        self._publish(turn)
        try:
            allowed, message = await future
        finally:
            del self._permissions[request.id]
            turn.permission = None
        call.status = "run" if allowed else "denied"
        self._publish(turn)
        return allowed, message

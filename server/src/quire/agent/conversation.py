"""One conversation with an agent: a session of its CLI, its tools, and the turn it is answering.

The main chat of a notebook is one conversation; every arm (quire.agent.arms) is another, so several
can run at the same time. Each has its own CLI process, its own tools object and its own record of
tool calls: nothing here is shared between conversations.

Which CLI runs is the conversation's backend (quire.agent.backends). The conversation turns the events of
its session into the turn the UI shows, and decides what each tool call may do: the CLIs themselves are
told to call the notebook tools without asking.
"""

import asyncio
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .. import protocol as p
from ..context.ledger import Ledger
from ..context.packet import BUDGET, PacketInput, build, mentions
from ..context.variables import format_detail
from ..kernel.session import EvaluationError, KernelBusy, KernelDied
from .backends.base import (
    Backend,
    Content,
    Ended,
    Event,
    Session,
    SessionSpec,
    Started,
    Text,
    TextStarted,
    ToolEnded,
    ToolStarted,
)
from .tools import KINDS, Kind, NotebookTools, Spec, ToolResult

if TYPE_CHECKING:
    from ..hub import Room

READ_ONLY = (
    "The notebook is in read-only mode: you can read cells and variables but not edit or run anything. "
    "Tell the user what you would do; they can switch the mode in the side panel."
)
DECLINED = "The user declined this."

Verdict = Literal["allow", "ask", "deny"]


async def packet_for(
    room: "Room", turn: p.Turn, tools: NotebookTools, ledger: Ledger, *, arm: str | None = None
) -> tuple[str, p.ContextReport]:
    """The context packet of a turn, built on what the turn's tools can see: the main view, or an arm's
    cells and variables. `arm` is how an arm is named to the agent."""
    session = room.session
    alive = session is not None and session.state in ("idle", "busy")
    variables: list[p.Variable] | None = None
    fingerprints: dict[str, str] | None = None
    inspected: dict[str, str] = {}
    if session is not None and alive:
        try:
            if tools.space is not None:
                listed = await session.helper(f"variables({tools.space!r})")
                variables = [p.Variable.model_validate(item) for item in listed["variables"]]
            fingerprints = await session.helper(f"fingerprints({tools.space!r})")
            for name in mentions(turn.prompt).variables:
                inspected[name] = format_detail(
                    await session.helper(f"inspect({name!r}, 5, {tools.space!r})")
                )
        except (KernelBusy, KernelDied, EvaluationError):
            pass  # the packet then simply carries less; the agent can still ask through its tools
    if alive and tools.space is None:
        variables = room.variables  # the room lists the notebook's variables after every run
    runtime = room.runtime()
    kernel = runtime.kernel
    inputs = PacketInput(
        name=Path(room.relative).name,
        cells=tools.cells,
        asking=turn.cell,
        prompt=turn.prompt,
        kernel="not started" if kernel.state == "off" else f"{kernel.state} ({kernel.label})",
        variables=variables,
        fingerprints=fingerprints,
        graph=room.graph,
        stale=set(runtime.stale),
        running=runtime.running,
        inspected=inspected,
        arm=arm,
    )
    text, sections, mode = build(inputs, ledger)
    tokens = sum(section.tokens for section in sections)
    return text, p.ContextReport(turn=turn.id, mode=mode, sections=sections, tokens=tokens, budget=BUDGET)


class Conversation:
    def __init__(
        self,
        room: "Room",
        tools: NotebookTools,
        *,
        backend: Backend,
        system_prompt: str,
        specs: list[Spec],
        policy: Callable[[Kind], Verdict],
        on_init: Callable[[str | None, str | None], None] | None = None,
        after_change: Callable[[p.Turn], None] | None = None,
    ) -> None:
        self.room = room
        self.tools = tools
        self.backend = backend
        self.model: str | None = None  # a session gets its model when it starts
        self.session_id: str | None = None  # set to resume an earlier session; updated by every turn
        self.turn: p.Turn | None = None  # the turn being answered
        self.interrupted = False
        self.verdict_from = 0  # where in the turn's answer the text after the last tool call begins
        self.system_prompt = system_prompt  # a session keeps the one it started with
        self._specs = specs
        self._policy = policy  # what a tool of a kind may do right now
        self._on_init = on_init  # (model, login), as the CLI reports them
        self._after_change = after_change  # after a tool that edits or runs: the owner publishes
        self._session: Session | None = None
        self._permissions: dict[str, asyncio.Future[tuple[bool, str | None]]] = {}
        self._call_ids: dict[str, str] = {}  # tool name + arguments -> call id, from the permission step
        self._denied: set[str] = set()

    @property
    def connected(self) -> bool:
        return self._session is not None

    async def exchange(self, turn: p.Turn, content: Content) -> tuple[int | None, int | None]:
        """Sends one user message and streams the answer into `turn`. Returns the session's context
        usage: (tokens used, window size), each None when the CLI does not tell."""
        self.turn, self.interrupted, self.verdict_from = turn, False, len(turn.answer)
        context: tuple[int | None, int | None] = (None, None)
        try:
            async for event in self._connected().send(content):
                if isinstance(event, Ended):
                    context = event.context_used, event.context_max
                self._on_event(turn, event)
            return context
        finally:
            self.turn = None

    async def interrupt(self) -> None:
        if self.turn is None or self._session is None:
            return
        self.interrupted = True
        for future in self._permissions.values():
            if not future.done():
                future.set_result((False, "The user interrupted the turn."))
        await self._session.interrupt()

    def answer_permission(self, request_id: str, allow: bool, message: str | None) -> None:
        future = self._permissions.get(request_id)
        if future is not None and not future.done():
            future.set_result((allow, message))

    async def drop(self) -> None:
        """Ends the CLI process. The session can be resumed later through `session_id`."""
        session, self._session = self._session, None
        if session is not None:
            await session.close()

    def _connected(self) -> Session:
        if self._session is None:
            spec = SessionSpec(
                system_prompt=self.system_prompt,
                model=self.model,
                resume=self.session_id,
                cwd=self.room.path.parent,
                specs=self._specs,
                host=self,
            )
            self._session = self.backend.open(spec)
        return self._session

    # ---- what the session reports ----
    def _on_event(self, turn: p.Turn, event: Event) -> None:
        match event:
            case Started():
                if self._on_init is not None:
                    self._on_init(event.model, event.login)
            case TextStarted():
                if turn.answer and not turn.answer.endswith("\n\n"):
                    self._append(turn, "answer", "\n\n")  # text after a tool call starts a new paragraph
            case Text():
                self._append(turn, "thinking" if event.thinking else "answer", event.text)
            case ToolStarted():
                self._call(turn, event.id, event.name, event.input)
            case ToolEnded():
                self._on_tool_result(turn, event)
            case Ended():
                if event.session_id is not None:
                    self.session_id = event.session_id
                if event.usage is not None:
                    turn.usage = event.usage
                if event.error and not self.interrupted:
                    if turn.answer.strip() == event.error.strip():
                        turn.answer = ""  # the CLI also streamed the error as text: show it once
                    turn.error = self.backend.fix(event.error)

    def _append(self, turn: p.Turn, field: Literal["answer", "thinking"], text: str) -> None:
        if not text:
            return
        setattr(turn, field, getattr(turn, field) + text)
        self.room.broadcast(p.TurnDelta(turn=turn.id, field=field, text=text))

    def _call(self, turn: p.Turn, call_id: str, name: str, arguments: dict[str, Any]) -> p.ToolCall:
        call = next((call for call in turn.tools if call.id == call_id), None)
        if call is None:
            call = p.ToolCall(id=call_id, name=name, input=arguments)
            turn.tools.append(call)
            self.verdict_from = len(turn.answer)
            self.room.broadcast(p.ToolMessage(turn=turn.id, call=call))
        return call

    def _on_tool_result(self, turn: p.Turn, ended: ToolEnded) -> None:
        call = next((call for call in turn.tools if call.id == ended.id), None)
        if call is None or call.status not in ("run", "wait"):
            return  # already settled when the tool itself returned
        if ended.id in self._denied:
            call.status = "denied"
        else:
            call.status = "error" if ended.error else "done"
        self.room.broadcast(p.ToolMessage(turn=turn.id, call=call))

    # ---- tools and permissions: the ToolHost of the session ----
    @staticmethod
    def _key(name: str, arguments: dict[str, Any]) -> str:
        return name + json.dumps(arguments, sort_keys=True, default=str)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        result = await self.tools.call(name, arguments)
        turn = self.turn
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
        if KINDS[name] != "read" and self._after_change is not None:
            self._after_change(turn)
        return result

    async def permit(self, name: str, arguments: dict[str, Any], call_id: str) -> tuple[bool, str | None]:
        turn = self.turn
        if turn is None:
            return False, f"{name} cannot run: no turn is running."
        self._call_ids[self._key(name, arguments)] = call_id
        verdict = self._policy(KINDS[name])
        if verdict == "allow":
            return True, None
        if verdict == "deny":
            self._denied.add(call_id)
            return False, READ_ONLY
        allowed, message = await self._ask_user(turn, call_id, name, arguments)
        if allowed:
            return True, None
        self._denied.add(call_id)
        return False, message or DECLINED

    async def serve_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        turn = self.turn
        if turn is None or not any(spec.name == name for spec in self._specs):
            return ToolResult(
                f"{name} cannot run: it is not a notebook tool, or no turn is running.", error=True
            )
        call_id = uuid.uuid4().hex
        call = self._call(turn, call_id, name, arguments)
        allowed, message = await self.permit(name, arguments, call_id)
        if allowed:
            return await self.call_tool(name, arguments)
        self._call_ids.pop(self._key(name, arguments), None)
        text = message or DECLINED
        call.status, call.summary = "denied", text.splitlines()[0][:200]
        self.room.broadcast(p.ToolMessage(turn=turn.id, call=call))
        return ToolResult(text, error=True)

    async def _ask_user(
        self, turn: p.Turn, call_id: str, tool: str, arguments: dict[str, Any]
    ) -> tuple[bool, str | None]:
        card = self.tools.approval(tool, arguments)
        if card is None:
            return True, None  # nothing would run: the tool itself reports why
        request = p.PermissionRequest(
            id=uuid.uuid4().hex[:10], tool=tool, title=card[0], detail=card[1], call=call_id
        )
        future: asyncio.Future[tuple[bool, str | None]] = asyncio.get_running_loop().create_future()
        self._permissions[request.id] = future
        call = self._call(turn, call_id, tool, arguments)
        call.status, turn.permission = "wait", request
        self.room.broadcast(p.TurnMessage(turn=turn))
        try:
            allowed, message = await future
        finally:
            del self._permissions[request.id]
            turn.permission = None
        call.status = "run" if allowed else "denied"
        self.room.broadcast(p.TurnMessage(turn=turn))
        return allowed, message

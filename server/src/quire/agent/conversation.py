"""One conversation with Claude: a Claude session, its tools, and the turn it is answering.

The main chat of a notebook is one conversation; every arm (quire.agent.arms) is another, so several
can run at the same time. Each has its own `claude` process, its own tools object and its own record of
tool calls: nothing here is shared between conversations.

Claude runs through the local `claude` command and its existing login. No API key is read or set here.
"""

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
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
from ..kernel.session import EvaluationError, KernelBusy, KernelDied
from .tools import KINDS, SERVER, Kind, NotebookTools, Spec, ToolResult, sdk_server

if TYPE_CHECKING:
    from ..hub import Room

TOOL_PREFIX = f"mcp__{SERVER}__"
READ_ONLY = (
    "The notebook is in read-only mode: you can read cells and variables but not edit or run anything. "
    "Tell the user what you would do; they can switch the mode in the side panel."
)

Verdict = Literal["allow", "ask", "deny"]
Connect = Callable[[ClaudeAgentOptions], Any]


def with_fix(error: str) -> str:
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


async def packet_for(
    room: "Room", turn: p.Turn, tools: NotebookTools, ledger: Ledger, *, arm: str | None = None
) -> tuple[str, p.ContextReport]:
    """The context packet of a turn, built on what the turn's tools can see: the main view, or an arm's
    cells and variables. `arm` is how an arm is named to Claude."""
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
            pass  # the packet then simply carries less; Claude can still ask through its tools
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
        cli_path: str | None,
        connect: Connect,
        system_prompt: str,
        specs: list[Spec],
        policy: Callable[[Kind], Verdict],
        on_init: Callable[[dict[str, Any]], None] | None = None,
        after_change: Callable[[p.Turn], None] | None = None,
    ) -> None:
        self.room = room
        self.tools = tools
        self.model: str | None = None  # a session gets its model when it starts
        self.session_id: str | None = None  # set to resume an earlier session; updated by every turn
        self.turn: p.Turn | None = None  # the turn being answered
        self.interrupted = False
        self.verdict_from = 0  # where in the turn's answer the text after the last tool call begins
        self._cli_path = cli_path
        self._connect = connect
        self.system_prompt = system_prompt  # a session keeps the one it started with
        self._specs = specs
        self._policy = policy  # what a tool of a kind may do right now
        self._on_init = on_init
        self._after_change = after_change  # after a tool that edits or runs: the owner publishes
        self._client: Any = None
        self._streamed = False  # text deltas arrived for the assistant message being received
        self._permissions: dict[str, asyncio.Future[tuple[bool, str | None]]] = {}
        self._call_ids: dict[str, str] = {}  # tool name + arguments -> tool_use id, from the permission step
        self._denied: set[str] = set()

    @property
    def connected(self) -> bool:
        return self._client is not None

    async def exchange(self, turn: p.Turn, content: str | list[dict[str, Any]]) -> dict[str, Any]:
        """Sends one user message and streams the answer into `turn`. Returns the session's context usage."""
        self.turn, self.interrupted, self.verdict_from = turn, False, len(turn.answer)
        try:
            client = await self._connected()
            await client.query(_user_message(content))
            async for message in client.receive_response():
                self._on_message(turn, message)
            return await client.get_context_usage()
        finally:
            self.turn = None

    async def interrupt(self) -> None:
        if self.turn is None or self._client is None:
            return
        self.interrupted = True
        for future in self._permissions.values():
            if not future.done():
                future.set_result((False, "The user interrupted the turn."))
        await self._client.interrupt()

    def answer_permission(self, request_id: str, allow: bool, message: str | None) -> None:
        future = self._permissions.get(request_id)
        if future is not None and not future.done():
            future.set_result((allow, message))

    async def drop(self) -> None:
        """Ends the `claude` process. The session can be resumed later through `session_id`."""
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(ClaudeSDKError, OSError):  # it is going away either way
                await client.disconnect()

    async def _connected(self) -> Any:
        if self._client is None:
            options = ClaudeAgentOptions(
                cli_path=self._cli_path,
                model=self.model,
                system_prompt=self.system_prompt,
                tools=[],  # no built-in tools: no files, no shell
                mcp_servers={SERVER: sdk_server(self._call_tool, self._specs)},
                strict_mcp_config=True,  # none of the user's own MCP servers
                setting_sources=[],  # none of the user's Claude Code settings, hooks or CLAUDE.md
                env={"ENABLE_TOOL_SEARCH": "false"},
                include_partial_messages=True,
                can_use_tool=self._can_use_tool,
                resume=self.session_id,
                cwd=str(self.room.path.parent),
            )
            client = self._connect(options)
            await client.connect()
            self._client = client
        return self._client

    # ---- messages from Claude ----
    def _on_message(self, turn: p.Turn, message: Any) -> None:
        match message:
            case SystemMessage(subtype="init"):
                if self._on_init is not None:
                    self._on_init(message.data)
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
                self.session_id = message.session_id
                usage = message.usage or {}
                turn.usage = p.Usage(
                    input=usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0),
                    cache_read=usage.get("cache_read_input_tokens", 0),
                    output=usage.get("output_tokens", 0),
                )
                if message.is_error and not self.interrupted:
                    error = message.result or "; ".join(message.errors or []) or message.subtype
                    if turn.answer.strip() == error.strip():
                        turn.answer = ""  # the CLI also streamed the error as text: show it once
                    turn.error = with_fix(error)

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
            self.verdict_from = len(turn.answer)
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

    async def _can_use_tool(
        self, name: str, arguments: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResultAllow | PermissionResultDeny:
        short = name.removeprefix(TOOL_PREFIX)
        turn = self.turn
        if turn is None or not any(spec.name == short for spec in self._specs):
            return PermissionResultDeny(message=f"{name} is not a notebook tool.")
        call_id = context.tool_use_id or uuid.uuid4().hex
        self._call_ids[self._key(short, arguments)] = call_id
        verdict = self._policy(KINDS[short])
        if verdict == "allow":
            return PermissionResultAllow()
        if verdict == "deny":
            self._denied.add(call_id)
            return PermissionResultDeny(message=READ_ONLY)
        allowed, message = await self._ask_user(turn, call_id, short, arguments)
        if allowed:
            return PermissionResultAllow()
        self._denied.add(call_id)
        return PermissionResultDeny(message=message or "The user declined this.")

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

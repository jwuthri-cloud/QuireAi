"""Claude, through `claude-agent-sdk` and the local `claude` command with its existing login.

No API key is read or set here. The notebook tools run in process as an SDK MCP server, and the SDK asks
`can_use_tool` before each call.
"""

import contextlib
import dataclasses
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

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

from ... import protocol as p
from ..tools import SERVER, ToolResult, sdk_server
from .base import (
    BackendError,
    Content,
    Ended,
    Event,
    SessionSpec,
    Started,
    Text,
    TextStarted,
    ToolEnded,
    ToolStarted,
)

TOOL_PREFIX = f"mcp__{SERVER}__"
NO_CLAUDE = (
    "The `claude` command was not found. Install Claude Code, set up its sign-in, then start Quire again."
)
# The names the `claude` command resolves itself; None is the default of the user's Claude Code.
MODELS = [
    p.ModelOption(value=None, label="Default model"),
    p.ModelOption(value="fable", label="Fable"),
    p.ModelOption(value="opus", label="Opus"),
    p.ModelOption(value="sonnet", label="Sonnet"),
    p.ModelOption(value="haiku", label="Haiku"),
]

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


async def _user_message(content: Content) -> AsyncIterator[dict[str, Any]]:
    """One user message in the form the SDK streams to `claude`: the only form that can carry images."""
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


class ClaudeBackend:
    id: p.BackendId = "claude"
    label = "Claude"

    def __init__(self, cli_path: str | None, connect: Connect = ClaudeSDKClient) -> None:
        self._cli_path = cli_path
        self._connect = connect

    @property
    def info(self) -> p.BackendInfo:
        available = self._cli_path is not None
        return p.BackendInfo(
            id=self.id,
            label=self.label,
            available=available,
            reason=None if available else NO_CLAUDE,
            models=MODELS,
        )

    async def refresh(self) -> None:
        """The `claude` command is looked up once, when Quire starts."""

    def open(self, spec: SessionSpec) -> "ClaudeSession":
        return ClaudeSession(spec, self._cli_path, self._connect)

    def fix(self, error: str) -> str:
        return with_fix(error)


class ClaudeSession:
    """One `claude` process, started at the first message and kept until `close`."""

    def __init__(self, spec: SessionSpec, cli_path: str | None, connect: Connect) -> None:
        self._spec = spec
        self._cli_path = cli_path
        self._connect = connect
        self._client: Any = None
        self._streamed = False  # text deltas arrived for the assistant message being received

    async def send(self, content: Content) -> AsyncIterator[Event]:
        try:
            client = await self._connected()
            await client.query(_user_message(content))
            ended: Ended | None = None
            async for message in client.receive_response():
                for event in self._events(message):
                    if isinstance(event, Ended):
                        ended = event  # sent once the context usage is known
                    else:
                        yield event
            usage = await client.get_context_usage()
        except ClaudeSDKError as error:
            raise BackendError(f"{type(error).__name__}: {error}") from error
        if ended is not None:
            yield dataclasses.replace(
                ended, context_used=usage.get("totalTokens"), context_max=usage.get("maxTokens")
            )

    async def interrupt(self) -> None:
        if self._client is not None:
            await self._client.interrupt()

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(ClaudeSDKError, OSError):  # it is going away either way
                await client.disconnect()

    async def _connected(self) -> Any:
        if self._client is None:
            spec = self._spec
            options = ClaudeAgentOptions(
                cli_path=self._cli_path,
                model=spec.model,
                system_prompt=spec.system_prompt,
                tools=[],  # no built-in tools: no files, no shell
                mcp_servers={SERVER: sdk_server(self._call_tool, spec.specs)},
                strict_mcp_config=True,  # none of the user's own MCP servers
                setting_sources=[],  # none of the user's Claude Code settings, hooks or CLAUDE.md
                env={"ENABLE_TOOL_SEARCH": "false"},
                include_partial_messages=True,
                can_use_tool=self._can_use_tool,
                resume=spec.resume,
                cwd=str(spec.cwd),
            )
            client = self._connect(options)
            await client.connect()
            self._client = client
        return self._client

    # ---- what `claude` sends ----
    def _events(self, message: Any) -> list[Event]:
        match message:
            case SystemMessage(subtype="init"):
                return [Started(model=message.data.get("model"), login=message.data.get("apiKeySource"))]
            case StreamEvent():
                return self._from_stream(message.event)
            case AssistantMessage():
                events: list[Event] = []
                for block in message.content:
                    if isinstance(block, ToolUseBlock):
                        events.append(
                            ToolStarted(
                                id=block.id, name=block.name.removeprefix(TOOL_PREFIX), input=block.input
                            )
                        )
                    elif isinstance(block, TextBlock) and not self._streamed:
                        events.append(Text(block.text))
                self._streamed = False
                return events
            case UserMessage():
                blocks = message.content if isinstance(message.content, list) else []
                return [
                    ToolEnded(id=block.tool_use_id, error=bool(block.is_error))
                    for block in blocks
                    if isinstance(block, ToolResultBlock)
                ]
            case ResultMessage():
                usage = message.usage or {}
                error = None
                if message.is_error:
                    error = message.result or "; ".join(message.errors or []) or message.subtype
                return [
                    Ended(
                        session_id=message.session_id,
                        usage=p.Usage(
                            input=usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0),
                            cache_read=usage.get("cache_read_input_tokens", 0),
                            output=usage.get("output_tokens", 0),
                        ),
                        error=error,
                    )
                ]
        return []

    def _from_stream(self, event: dict[str, Any]) -> list[Event]:
        kind = event.get("type")
        if kind == "content_block_start" and event.get("content_block", {}).get("type") == "text":
            return [TextStarted()]
        if kind == "content_block_delta":
            delta = event.get("delta", {})
            if delta.get("type") == "text_delta":
                self._streamed = True
                return [Text(delta.get("text", ""))]
            if delta.get("type") == "thinking_delta":
                return [Text(delta.get("thinking", ""), thinking=True)]
        return []

    # ---- tools and permissions, as the SDK calls them ----
    async def _call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        return await self._spec.host.call_tool(name, arguments)

    async def _can_use_tool(
        self, name: str, arguments: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResultAllow | PermissionResultDeny:
        short = name.removeprefix(TOOL_PREFIX)
        if not any(spec.name == short for spec in self._spec.specs):
            return PermissionResultDeny(message=f"{name} is not a notebook tool.")
        allowed, message = await self._spec.host.permit(
            short, arguments, context.tool_use_id or uuid.uuid4().hex
        )
        return PermissionResultAllow() if allowed else PermissionResultDeny(message=message or "")

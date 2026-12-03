"""Stand-ins used by the integration tests."""

import json
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    CLIConnectionError,
    PermissionResultAllow,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from quire import protocol as p
from quire.hub import Connection


class QuietAgent:
    """An agent that does nothing, for tests of the Room alone."""

    def __init__(self) -> None:
        self.state = p.AgentState(available=False, reason="no agent in this test")
        self.turns: list[p.Turn] = []
        self.asked: list[tuple[str | None, str]] = []

    def ask(self, cell_id: str | None, prompt: str, attachments: list[p.Attachment]) -> None:
        self.asked.append((cell_id, prompt))

    async def interrupt(self) -> None: ...
    def answer_permission(self, request_id: str, allow: bool, message: str | None) -> None: ...
    def set_mode(self, mode: p.PermissionMode) -> None: ...
    async def set_model(self, model: str | None) -> None: ...
    async def new_chat(self) -> None: ...
    async def open_chat(self, chat_id: str) -> None: ...
    def decide_checkpoint(self, turn_id: str, action: str, cells: list[str] | None, force: bool) -> None: ...
    async def close(self) -> None: ...


def drain(connection: Connection) -> list[dict[str, Any]]:
    """Every message queued for a connection so far."""
    messages = []
    while not connection.outbox.empty():
        messages.append(json.loads(connection.outbox.get_nowait()))
    return messages


class FakeClaude:
    """Stands in for ClaudeSDKClient: replays scripted turns and calls tools the way the CLI does.

    A script is one list per turn. Steps: ("text", "..."), ("tool", name, arguments).
    """

    def __init__(self, scripts: list[list[tuple]]) -> None:
        self.scripts = scripts
        self.prompts: list[str] = []  # the text of each user message
        self.contents: list[Any] = []  # its whole content: text, or blocks when files were attached
        self.options: Any = None
        self.agent: Any = None  # set by the test: tool calls go to agent._call_tool
        self.connects = 0
        self.interrupted = False

    def __call__(self, options: Any) -> "FakeClaude":
        self.options = options
        return self

    async def connect(self) -> None:
        self.connects += 1
        if self.options.resume == "gone":
            raise CLIConnectionError("no conversation found with that session id")

    async def query(self, prompt: Any) -> None:
        async for message in prompt:
            content = message["message"]["content"]
            self.contents.append(content)
            self.prompts.append(content if isinstance(content, str) else content[-1]["text"])

    async def receive_response(self):
        yield SystemMessage(subtype="init", data={"model": "fake-model", "apiKeySource": "none"})
        for number, step in enumerate(self.scripts.pop(0)):
            if step[0] == "text":
                event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": step[1]}}
                yield StreamEvent(uuid="u", session_id="session-1", event=event)
                continue
            name, arguments = step[1], step[2]
            call_id, full = f"call-{len(self.prompts)}-{number}", f"mcp__nb__{step[1]}"
            yield AssistantMessage(
                content=[ToolUseBlock(id=call_id, name=full, input=arguments)], model="fake-model"
            )
            verdict = await self.options.can_use_tool(
                full, arguments, ToolPermissionContext(tool_use_id=call_id)
            )
            if isinstance(verdict, PermissionResultAllow):
                result = await self.agent._call_tool(name, arguments)
                block = ToolResultBlock(tool_use_id=call_id, content=result.text, is_error=result.error)
            else:
                block = ToolResultBlock(tool_use_id=call_id, content=verdict.message, is_error=True)
            yield UserMessage(content=[block])
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="session-1",
            usage={"input_tokens": 100, "cache_read_input_tokens": 40, "output_tokens": 7},
        )

    async def get_context_usage(self) -> dict[str, int]:
        return {"totalTokens": 1500 * len(self.prompts), "maxTokens": 200_000}

    async def interrupt(self) -> None:
        self.interrupted = True

    async def disconnect(self) -> None: ...

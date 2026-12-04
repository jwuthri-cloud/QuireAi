"""Stand-ins used by the integration tests."""

import asyncio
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
from quire.agent.prompt import ARM_PROMPT
from quire.hub import Connection

# Notebook metadata for the tests that compare what the kernel wrote character by character: with rich
# output on, a result and a `print` carry colour codes.
PLAIN_OUTPUT = {"quire": {"rich_output": False}}


class QuietAgent:
    """An agent that does nothing, for tests of the Room alone."""

    def __init__(self) -> None:
        self.state = p.AgentState(available=False, reason="no agent in this test")
        self.turns: list[p.Turn] = []
        self.arm_turns: list[p.Turn] = []
        self.asked: list[tuple[str | None, str]] = []

    def ask(self, cell_id: str | None, prompt: str, attachments: list[p.Attachment]) -> None:
        self.asked.append((cell_id, prompt))

    async def interrupt(self) -> None: ...
    def answer_permission(self, request_id: str, allow: bool, message: str | None) -> None: ...
    def set_mode(self, mode: p.PermissionMode) -> None: ...
    async def set_model(self, model: str | None) -> None: ...
    async def set_backend(self, backend: p.BackendId) -> None: ...
    async def new_chat(self) -> None: ...
    async def open_chat(self, chat_id: str) -> None: ...
    def decide_checkpoint(self, turn_id: str, action: str, cells: list[str] | None, force: bool) -> None: ...
    async def decide_arms(self, action: str, group: str, arm: str | None) -> None: ...
    async def halt_arms(self) -> None: ...
    async def close(self) -> None: ...


def drain(connection: Connection) -> list[dict[str, Any]]:
    """Every message queued for a connection so far."""
    messages = []
    while not connection.outbox.empty():
        messages.append(json.loads(connection.outbox.get_nowait()))
    return messages


class FakeClaude:
    """Stands in for ClaudeSDKClient: each call makes one client, which replays a script and calls tools
    the way the CLI does.

    `scripts` holds one script per turn of the chat, in order. `arms` maps the title of an arm to the
    script of that arm. Steps: ("text", "..."), ("tool", name, arguments), and ("hang",), which waits
    until the client is interrupted.
    """

    def __init__(self, scripts: list[list[tuple]], arms: dict[str, list[tuple]] | None = None) -> None:
        self.scripts = scripts
        self.arm_scripts = arms or {}
        self.prompts: list[str] = []  # the text of each user message of the chat
        self.contents: list[Any] = []  # its whole content: text, or blocks when files were attached
        self.arm_prompts: dict[str, str] = {}  # arm title -> the message that arm got
        self.options: Any = None  # of the chat's latest client
        self.connects = 0  # clients of the chat that connected
        self.interrupted = False

    def __call__(self, options: Any) -> "FakeClient":
        return FakeClient(self, options)


class FakeClient:
    def __init__(self, owner: FakeClaude, options: Any) -> None:
        self.owner = owner
        self.options = options
        self.of_arm = options.system_prompt == ARM_PROMPT
        self.conversation = options.can_use_tool.__self__  # tools are called through it, as the CLI does
        self.script: list[tuple] = []
        self.name = "chat"
        self.stopped = asyncio.Event()
        if not self.of_arm:
            owner.options = options

    async def connect(self) -> None:
        if not self.of_arm:
            self.owner.connects += 1
        if self.options.resume == "gone":
            raise CLIConnectionError("no conversation found with that session id")

    async def query(self, prompt: Any) -> None:
        async for message in prompt:
            content = message["message"]["content"]
            text = content if isinstance(content, str) else content[-1]["text"]
            if self.of_arm:
                self.name = next(title for title in self.owner.arm_scripts if f'title="{title}"' in text)
                self.owner.arm_prompts[self.name] = text
                self.script = self.owner.arm_scripts[self.name]
            else:
                self.owner.contents.append(content)
                self.owner.prompts.append(text)
                self.name = f"chat-{len(self.owner.prompts)}"
                self.script = self.owner.scripts.pop(0)

    async def receive_response(self):
        yield SystemMessage(subtype="init", data={"model": "fake-model", "apiKeySource": "none"})
        for number, step in enumerate(self.script):
            if self.stopped.is_set():
                break
            if step[0] == "hang":
                await self.stopped.wait()
                break
            if step[0] == "text":
                event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": step[1]}}
                yield StreamEvent(uuid="u", session_id="session-1", event=event)
                continue
            name, arguments = step[1], step[2]
            call_id, full = f"call-{self.name}-{number}", f"mcp__nb__{step[1]}"
            yield AssistantMessage(
                content=[ToolUseBlock(id=call_id, name=full, input=arguments)], model="fake-model"
            )
            verdict = await self.options.can_use_tool(
                full, arguments, ToolPermissionContext(tool_use_id=call_id)
            )
            if isinstance(verdict, PermissionResultAllow):
                result = await self.conversation._call_tool(name, arguments)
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
        return {"totalTokens": 1500 * len(self.owner.prompts), "maxTokens": 200_000}

    async def interrupt(self) -> None:
        self.owner.interrupted = True
        self.stopped.set()

    async def disconnect(self) -> None: ...

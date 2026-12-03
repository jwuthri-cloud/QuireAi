"""Spike A: can the Claude Agent SDK drive the local `claude` CLI the way Quire needs?

Checks, in one run:
  1. explicit cli_path + existing login (no API key)       -> init message `apiKeySource`
  2. isolation options (no user settings, no other MCP)     -> tools/mcp servers listed at init
  3. in-process tool returning text + a PNG image block     -> model names the colour
  4. partial-message streaming                              -> count of text deltas
  5. can_use_tool is called for a tool not pre-approved     -> recorded calls
  6. a second turn on the same client
  7. resume in a fresh client                               -> model still knows the colour

Run: cd server && uv run python ../spikes/spike_a_agent_sdk.py
"""

import asyncio
import base64
import shutil
import struct
import zlib

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
    tool,
)

MODEL = "haiku"


def solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


@tool("peek_swatch", "Return a colour swatch image. Look at the image to learn its colour.", {"label": str})
async def peek_swatch(args: dict) -> dict:
    image = base64.b64encode(solid_png(64, 64, (220, 30, 30))).decode()
    return {
        "content": [
            {"type": "text", "text": f"swatch {args['label']} attached"},
            {"type": "image", "data": image, "mimeType": "image/png"},
        ]
    }


permission_calls: list[str] = []


async def can_use_tool(name: str, tool_input: dict, context) -> PermissionResultAllow:
    permission_calls.append(name)
    return PermissionResultAllow()


def options(resume: str | None = None) -> ClaudeAgentOptions:
    cli = shutil.which("claude")
    if cli is None:
        raise SystemExit("claude CLI not found on PATH")
    return ClaudeAgentOptions(
        cli_path=cli,
        model=MODEL,
        system_prompt="You are a test fixture. Answer in as few words as possible.",
        tools=[],
        mcp_servers={"nb": create_sdk_mcp_server("nb", tools=[peek_swatch])},
        strict_mcp_config=True,
        setting_sources=[],
        env={"ENABLE_TOOL_SEARCH": "false"},
        include_partial_messages=True,
        can_use_tool=can_use_tool,
        max_turns=4,
        resume=resume,
    )


async def run_turn(client: ClaudeSDKClient, prompt: str) -> dict:
    seen = {"text": "", "deltas": 0, "tool_uses": [], "init": None, "result": None}
    await client.query(prompt)
    async for message in client.receive_response():
        if isinstance(message, SystemMessage) and message.subtype == "init":
            seen["init"] = message.data
        elif isinstance(message, StreamEvent):
            delta = message.event.get("delta", {})
            if message.event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                seen["deltas"] += 1
        elif isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    seen["text"] += block.text
                elif isinstance(block, ToolUseBlock):
                    seen["tool_uses"].append(block.name)
        elif isinstance(message, ResultMessage):
            seen["result"] = message
    return seen


def report(label: str, seen: dict) -> None:
    result: ResultMessage = seen["result"]
    usage = result.usage or {}
    print(f"[{label}] text={seen['text']!r} deltas={seen['deltas']} tools={seen['tool_uses']}")
    print(
        f"[{label}] is_error={result.is_error} turns={result.num_turns} "
        f"in={usage.get('input_tokens')} cache_read={usage.get('cache_read_input_tokens')} "
        f"out={usage.get('output_tokens')} session={result.session_id}"
    )


async def main() -> None:
    async with ClaudeSDKClient(options()) as client:
        first = await run_turn(client, "Call peek_swatch with label 'a'. Then say the image's colour in one word.")
        init = first["init"] or {}
        print(
            "[init] apiKeySource=%r model=%r tools=%r mcp=%r"
            % (init.get("apiKeySource"), init.get("model"), init.get("tools"), init.get("mcp_servers"))
        )
        report("turn1", first)
        second = await run_turn(client, "Repeat that one word in upper case.")
        report("turn2", second)
        usage = await client.get_context_usage()
        print("[context] total=%r max=%r" % (usage.get("totalTokens"), usage.get("maxTokens")))
        session_id = first["result"].session_id

    async with ClaudeSDKClient(options(resume=session_id)) as client:
        resumed = await run_turn(client, "What colour was the swatch? One word.")
        report("resume", resumed)

    print(f"[permissions] can_use_tool calls={permission_calls}")


asyncio.run(main())

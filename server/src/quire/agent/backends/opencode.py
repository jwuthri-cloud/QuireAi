"""opencode, through `opencode acp`: the Agent Client Protocol over stdio, one process per conversation.

ACP is a published protocol, so it changes more slowly than opencode's own HTTP API (`opencode serve`),
and it needs no port and no password: it streams the answer and the tool calls, cancels a turn, and
loads a session again by its id. What ACP cannot carry, the system prompt and the tool rules, goes in a
config that Quire hands to the process in `OPENCODE_CONFIG_CONTENT`; opencode merges it over the user's
own config files, which stay untouched. Shapes are those of opencode 1.19.5, checked against the binary.

The notebook tools reach opencode over MCP (quire.agent.bridge). Every other tool is denied: the
built-in ones (shell, files, web, sub-agents), and the tools of the user's own MCP servers.

opencode runs with the user's own providers and login; no key is read or set here.
"""

import asyncio
import contextlib
import json
import os
from collections.abc import AsyncIterator
from typing import Any

from ... import protocol as p
from ..bridge import Endpoint, ToolBridge
from ..tools import SERVER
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
    prompt_for,
)
from .rpc import RpcClosed, RpcError, RpcProcess

AGENT = "quire"  # the opencode agent Quire defines: its prompt is the system prompt
TOKEN_VARIABLE = "QUIRE_MCP_TOKEN"
TOOL_SECONDS = 3600  # a call waits while the user decides in Ask mode
PROBE_SECONDS = 30.0
ACP_VERSION = 1
ENDED = ("completed", "failed")  # the states of a tool call that has ended
NOT_INSTALLED = "opencode is not installed on this machine: the `opencode` command was not found."
NO_MODEL = (
    "opencode has no model to use: run `opencode auth login` in a terminal to set up a provider, "
    "then choose opencode again."
)
NO_MODEL_FIX = (
    "Fix: opencode on this machine may have no model it can use. Run `opencode auth login` in a terminal, "
    "then ask again."
)
SUBSTITUTED = ("{env:", "{file:")  # opencode fills these in inside its config


def config(endpoint: Endpoint, system_prompt: str) -> dict[str, Any]:
    """The config of one Quire conversation, merged over the user's own opencode config.

    Checked with `opencode debug agent quire` (1.19.5): with these rules every built-in tool of the agent
    is off (bash, read, glob, grep, edit, write, task, webfetch, websearch, todowrite, question, skill).
    """
    rules = {"*": "deny", f"{SERVER}_*": "allow"}  # the last rule that matches wins
    return {
        "$schema": "https://opencode.ai/config.json",
        "default_agent": AGENT,
        "share": "disabled",
        "autoupdate": False,
        "permission": rules,
        "agent": {
            AGENT: {
                "mode": "primary",
                "description": "Quire's notebook agent",
                "prompt": system_prompt,
                "permission": rules,
            }
        },
        "mcp": {
            SERVER: {
                "type": "remote",
                "url": endpoint.url,
                "headers": {"Authorization": f"Bearer {{env:{TOKEN_VARIABLE}}}"},
                "oauth": False,
                "timeout": TOOL_SECONDS * 1000,  # also the time limit of one tool call
            }
        },
    }


def models_of(listed: str) -> list[p.ModelOption]:
    """The picker's models from `opencode models`: one `provider/model` per line."""
    names = [line.strip() for line in listed.splitlines() if "/" in line and " " not in line.strip()]
    return [p.ModelOption(value=None, label="Default model")] + [
        p.ModelOption(value=name, label=name) for name in names
    ]


def with_fix(error: str) -> str:
    if "service failure" in error.lower() or "no providers" in error.lower():
        return f"{error}\n{NO_MODEL_FIX}"
    return error


class OpencodeBackend:
    id: p.BackendId = "opencode"
    label = "opencode"

    def __init__(self, cli_path: str | None, bridge: ToolBridge) -> None:
        self._cli_path = cli_path
        self._bridge = bridge
        self._info = p.BackendInfo(
            id=self.id,
            label=self.label,
            available=False,
            reason=NOT_INSTALLED if cli_path is None else "Checking opencode…",
        )

    @property
    def info(self) -> p.BackendInfo:
        return self._info

    async def refresh(self) -> None:
        """Lists the models opencode can use. None means it has no provider set up."""
        if self._cli_path is None:
            return
        try:
            process = await asyncio.create_subprocess_exec(
                self._cli_path,
                "models",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            async with asyncio.timeout(PROBE_SECONDS):
                out, err = await process.communicate()
        except (OSError, TimeoutError) as error:
            reason = f"opencode did not start: {str(error) or type(error).__name__}"
            self._info = self._info.model_copy(update={"available": False, "reason": reason})
            return
        models = models_of(out.decode(errors="replace"))
        if process.returncode != 0 or len(models) == 1:
            detail = err.decode(errors="replace").strip()
            reason = NO_MODEL if process.returncode == 0 or not detail else f"{NO_MODEL} ({detail[-300:]})"
            self._info = self._info.model_copy(update={"available": False, "reason": reason, "models": []})
            return
        self._info = self._info.model_copy(update={"available": True, "reason": None, "models": models})

    def open(self, spec: SessionSpec) -> "OpencodeSession":
        if self._cli_path is None:
            raise BackendError(NOT_INSTALLED)
        return OpencodeSession(spec, self._cli_path, self._bridge)

    def fix(self, error: str) -> str:
        return with_fix(error)


class OpencodeSession:
    """One `opencode acp` process with one ACP session, started at the first message."""

    def __init__(self, spec: SessionSpec, cli_path: str, bridge: ToolBridge) -> None:
        self._spec = spec
        self._cli_path = cli_path
        self._bridge = bridge
        self._process: RpcProcess | None = None
        self._endpoint: Endpoint | None = None
        self._session: str | None = None
        self._model: str | None = None
        self._events: asyncio.Queue[Event | BaseException] = asyncio.Queue()
        self._in_text = False  # the last thing streamed was answer text
        self._ours: set[str] = set()  # tool calls of the notebook tools: Quire traces those itself
        self._context: tuple[int | None, int | None] = (None, None)
        self._cancelled = False

    async def send(self, content: Content) -> AsyncIterator[Event]:
        started = self._session is None
        await self._connected()
        if started:
            yield Started(model=self._model, login=None)
        assert self._process is not None
        self._events = asyncio.Queue()
        self._in_text, self._cancelled = False, False
        prompt = asyncio.ensure_future(
            self._process.request("session/prompt", {"sessionId": self._session, "prompt": _blocks(content)})
        )
        try:
            while True:
                getter = asyncio.ensure_future(self._events.get())
                done, _ = await asyncio.wait({getter, prompt}, return_when=asyncio.FIRST_COMPLETED)
                if getter not in done:
                    getter.cancel()
                    break
                yield self._checked(getter.result())
            while not self._events.empty():  # updates sent before the answer
                yield self._checked(self._events.get_nowait())
        finally:
            if not prompt.done():
                prompt.cancel()
        yield self._ended(prompt)

    async def interrupt(self) -> None:
        if self._process is not None and self._session is not None:
            self._cancelled = True
            with contextlib.suppress(RpcClosed):
                await self._process.notify("session/cancel", {"sessionId": self._session})

    async def close(self) -> None:
        if self._endpoint is not None:
            self._bridge.close(self._endpoint)
        if self._process is not None:
            await self._process.close()
        self._process = self._endpoint = None

    # ---- starting ----
    async def _connected(self) -> None:
        if self._session is not None:
            return
        spec = self._spec
        if any(marker in spec.system_prompt for marker in SUBSTITUTED):
            raise BackendError(
                "The system prompt holds `{env:` or `{file:`, which opencode would replace with an "
                "environment variable or a file. Remove them from the prompt to use opencode."
            )
        self._endpoint = await self._bridge.open(spec.specs, spec.host.serve_tool)
        env = {
            **os.environ,
            TOKEN_VARIABLE: self._endpoint.token,
            "OPENCODE_CONFIG_CONTENT": json.dumps(
                config(self._endpoint, prompt_for(OpencodeBackend.label, spec.system_prompt))
            ),
            "OPENCODE_DISABLE_CLAUDE_CODE": "1",  # no CLAUDE.md and no skills from ~/.claude
        }
        self._process = RpcProcess(self._on_notify, self._on_request, self._on_exit)
        try:
            await self._process.start([self._cli_path, "acp", "--cwd", str(spec.cwd)], env=env, cwd=spec.cwd)
            await self._process.request(
                "initialize",
                {
                    "protocolVersion": ACP_VERSION,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "quire", "version": "1"},
                },
            )
            where = {"cwd": str(spec.cwd), "mcpServers": []}  # the notebook tools come from the config
            if spec.resume is not None:
                answer = await self._process.request("session/load", {**where, "sessionId": spec.resume})
                session = spec.resume
            else:
                answer = await self._process.request("session/new", where)
                session = answer["sessionId"]
            options = {option.get("id"): option for option in (answer or {}).get("configOptions") or []}
            model = options.get("model") or {}
            if spec.model is not None:
                await self._process.request(
                    "session/set_config_option",
                    {"sessionId": session, "configId": "model", "value": spec.model},
                )
        except (OSError, RpcError, RpcClosed) as error:
            await self.close()
            raise BackendError(f"opencode did not start: {error}") from error
        self._session = session
        self._model = spec.model or model.get("currentValue")

    # ---- what opencode sends ----
    def _on_exit(self, stderr: str) -> None:
        self._events.put_nowait(RpcClosed(stderr))

    async def _on_request(self, method: str, params: dict[str, Any]) -> Any:
        """opencode asks before a tool runs only if its rules say `ask`: Quire's say allow or deny, so this
        answers the notebook tools yes (Quire decides inside each call) and anything else no."""
        if method != "session/request_permission":
            raise RpcError(-32601, f"Quire does not handle {method}.")
        if self._cancelled:
            return {"outcome": {"outcome": "cancelled"}}
        call = params.get("toolCall") or {}
        wanted = "allow_once" if self._is_ours(call) else "reject_once"
        option = next((o for o in params.get("options") or [] if o.get("kind") == wanted), None)
        if option is None:
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}

    def _on_notify(self, method: str, params: dict[str, Any]) -> None:
        if method != "session/update" or params.get("sessionId") != self._session:
            return
        for event in self._translate(params.get("update") or {}):
            self._events.put_nowait(event)

    def _translate(self, update: dict[str, Any]) -> list[Event]:
        kind = update.get("sessionUpdate")
        content = update.get("content") or {}
        if kind == "agent_message_chunk" and content.get("type") == "text":
            events: list[Event] = [] if self._in_text else [TextStarted()]
            self._in_text = True
            return [*events, Text(content.get("text", ""))]
        if kind == "agent_thought_chunk" and content.get("type") == "text":
            return [Text(content.get("text", ""), thinking=True)]
        if kind == "tool_call":
            self._in_text = False
            if self._is_ours(update):
                self._ours.add(update.get("toolCallId", ""))
                return []
            raw = update.get("rawInput")
            name = str(update.get("title") or update.get("kind") or "tool")
            return [
                ToolStarted(id=update["toolCallId"], name=name, input=raw if isinstance(raw, dict) else {})
            ]
        status = update.get("status")
        if kind == "tool_call_update" and update.get("toolCallId") not in self._ours and status in ENDED:
            return [ToolEnded(id=update["toolCallId"], error=status == "failed")]
        if kind == "usage_update":
            self._context = update.get("used"), update.get("size")
        return []

    @staticmethod
    def _is_ours(call: dict[str, Any]) -> bool:
        """A call of a notebook tool: opencode names MCP tools `<server>_<tool>`."""
        names = (call.get("title"), call.get("name"))
        return any(isinstance(name, str) and name.startswith(f"{SERVER}_") for name in names)

    @staticmethod
    def _checked(event: Event | BaseException) -> Event:
        if isinstance(event, BaseException):
            raise BackendError(f"opencode stopped: {event}") from event
        return event

    def _ended(self, prompt: asyncio.Future[Any]) -> Ended:
        error = None
        answer: dict[str, Any] = {}
        try:
            answer = prompt.result() or {}
        except RpcError as failure:
            error = str(failure)
        except RpcClosed as failure:
            raise BackendError(f"opencode stopped: {failure}") from failure
        usage = None
        if isinstance(answer.get("usage"), dict):  # an unstable part of ACP: only when the CLI sends it
            counts = answer["usage"]
            cached = int(counts.get("cachedReadTokens") or 0)
            usage = p.Usage(
                input=int(counts.get("inputTokens") or 0) - cached,
                cache_read=cached,
                output=int(counts.get("outputTokens") or 0),
            )
        if answer.get("stopReason") == "refusal":
            error = "opencode's model refused to answer."
        used, size = self._context
        return Ended(session_id=self._session, usage=usage, error=error, context_used=used, context_max=size)


def _blocks(content: Content) -> list[dict[str, Any]]:
    """A user message as ACP content blocks. opencode 1.19.5 says it takes images."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    blocks = []
    for block in content:
        if block["type"] == "image":
            source = block["source"]
            blocks.append({"type": "image", "data": source["data"], "mimeType": source["media_type"]})
        else:
            blocks.append({"type": "text", "text": block["text"]})
    return blocks

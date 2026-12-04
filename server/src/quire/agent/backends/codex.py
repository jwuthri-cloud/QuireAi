"""Codex, through `codex app-server`: JSON-RPC over stdio, one process per conversation.

The app server (unlike `codex exec`) streams the answer as it is written, stops a turn without ending
the process, resumes a thread by its id, and takes the system prompt and config overrides per thread.
Shapes are those of codex-cli 0.166.0 (`codex app-server generate-json-schema`).

The notebook tools reach Codex over MCP (quire.agent.bridge); the token is in the environment of the
process. Codex is told to call them without asking: Quire decides inside each call. Its own tools are
turned off as far as its config allows; what stays on is listed at OVERRIDES.

Codex runs with the user's own login and config (~/.codex); no key is read or set here.
"""

import asyncio
import base64
import contextlib
import os
import shutil
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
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
)
from .rpc import RpcClosed, RpcError, RpcProcess

TOKEN_VARIABLE = "QUIRE_MCP_TOKEN"
TOOL_SECONDS = 3600  # a call waits while the user decides in Ask mode
PROBE_SECONDS = 30.0
NOT_INSTALLED = "Codex is not installed on this machine: the `codex` command was not found."
NOT_LOGGED_IN = "Codex is not logged in: run `codex login` in a terminal, then choose Codex again."
LOGIN_FIX = "Fix: Codex on this machine is not logged in. Run `codex login` in a terminal, then ask again."
CLIENT = {"name": "quire", "title": "Quire", "version": "1"}
# The kinds of thread items that are Codex's own tool calls (an MCP call of the notebook tools is not one).
TOOL_ITEMS = {
    "commandExecution": "shell",
    "fileChange": "file change",
    "webSearch": "web search",
    "imageView": "view image",
    "imageGeneration": "image generation",
    "dynamicToolCall": "tool",
    "collabAgentToolCall": "sub-agent",
}


def overrides(endpoint: Endpoint) -> dict[str, Any]:
    """The config of a Quire thread, on top of the user's ~/.codex/config.toml.

    Checked with `codex debug prompt-input` (0.166.0): with these, the model still sees `exec` (a
    JavaScript sandbox that calls the other tools), `wait`, `request_user_input` and, inside `exec`,
    `apply_patch` and the MCP resource readers. `apply_patch` cannot write: the sandbox is read-only and
    nothing is ever approved. `request_user_input` gets an error from Quire.
    """
    return {
        f"mcp_servers.{SERVER}.url": endpoint.url,
        f"mcp_servers.{SERVER}.bearer_token_env_var": TOKEN_VARIABLE,
        f"mcp_servers.{SERVER}.tool_timeout_sec": TOOL_SECONDS,
        f"mcp_servers.{SERVER}.startup_timeout_sec": 30,
        f"mcp_servers.{SERVER}.required": True,
        f"mcp_servers.{SERVER}.default_tools_approval_mode": "approve",
        "features.shell_tool": False,
        "features.unified_exec": False,
        "features.view_image": False,
        "features.apps": False,
        "features.plugins": False,
        "features.hooks": False,
        "features.multi_agent": False,
        "features.image_generation": False,
        "features.browser_use": False,
        "features.computer_use": False,
        "features.in_app_browser": False,
        "features.goals": False,
        "features.sleep_tool": False,
        "features.tool_suggest": False,
        "features.skill_search": False,
        "agents.enabled": False,
        "web_search": "disabled",
        "project_doc_max_bytes": 0,  # no AGENTS.md from the notebook's folder
        "skills.bundled.enabled": False,
        "skills.include_instructions": False,
    }


def with_fix(error: str) -> str:
    """Adds what to do to a Codex error the user can fix."""
    lowered = error.lower()
    if "401" in lowered or "unauthorized" in lowered or "not logged in" in lowered:
        return f"{error}\n{LOGIN_FIX}"
    return error


def models_of(listed: list[dict[str, Any]]) -> list[p.ModelOption]:
    """The picker's models: Codex's default, then each model `model/list` shows to users."""
    return [p.ModelOption(value=None, label="Default model")] + [
        p.ModelOption(value=model["model"], label=model.get("displayName") or model["model"])
        for model in listed
        if not model.get("hidden")
    ]


class CodexBackend:
    id: p.BackendId = "codex"
    label = "Codex"

    def __init__(self, cli_path: str | None, bridge: ToolBridge) -> None:
        self._cli_path = cli_path
        self._bridge = bridge
        self._info = p.BackendInfo(
            id=self.id,
            label=self.label,
            available=False,
            reason=NOT_INSTALLED if cli_path is None else "Checking Codex…",
        )
        self._login: str | None = None

    @property
    def info(self) -> p.BackendInfo:
        return self._info

    async def refresh(self) -> None:
        """Asks a short-lived app server whether Codex is logged in, and which models it lists."""
        if self._cli_path is None:
            return
        process = RpcProcess(lambda method, params: None, _refuse, lambda stderr: None)
        try:
            await process.start([self._cli_path, "app-server"], env=dict(os.environ), cwd=Path.home())
            async with asyncio.timeout(PROBE_SECONDS):
                await process.request("initialize", {"clientInfo": CLIENT})
                await process.notify("initialized", {})
                account = await process.request("account/read", {"refreshToken": False})
                listed = await process.request("model/list", {})
        except (OSError, RpcError, RpcClosed, TimeoutError) as error:
            reason = f"Codex did not start: {str(error) or type(error).__name__}"
            self._info = self._info.model_copy(update={"available": False, "reason": reason})
            return
        finally:
            await process.close()
        if account.get("account") is None and account.get("requiresOpenaiAuth"):
            self._info = self._info.model_copy(update={"available": False, "reason": NOT_LOGGED_IN})
            return
        self._login = (account.get("account") or {}).get("type")
        self._info = self._info.model_copy(
            update={"available": True, "reason": None, "models": models_of(listed.get("data", []))}
        )

    def open(self, spec: SessionSpec) -> "CodexSession":
        if self._cli_path is None:
            raise BackendError(NOT_INSTALLED)
        return CodexSession(spec, self._cli_path, self._bridge, self._login)

    def fix(self, error: str) -> str:
        return with_fix(error)


async def _refuse(method: str, params: dict[str, Any]) -> Any:
    raise RpcError(-32601, f"Quire does not handle {method}.")


class CodexSession:
    """One `codex app-server` process with one thread, started at the first message."""

    def __init__(self, spec: SessionSpec, cli_path: str, bridge: ToolBridge, login: str | None) -> None:
        self._spec = spec
        self._cli_path = cli_path
        self._bridge = bridge
        self._login = login
        self._process: RpcProcess | None = None
        self._endpoint: Endpoint | None = None
        self._thread: str | None = None
        self._model: str | None = None  # as the thread reports it
        self._turn: str | None = None  # the turn being answered
        self._stop = False  # interrupt asked before the turn had an id
        self._events: asyncio.Queue[Event | BaseException] = asyncio.Queue()
        self._streamed: set[str] = set()  # agent messages whose text arrived as deltas
        self._usage: dict[str, Any] = {}  # the thread's latest token usage
        self._total_before: dict[str, int] = {}  # the thread's total usage when this turn began
        self._failure: str | None = None  # the last error Codex will not retry
        self._files: Path | None = None  # attached images, written for `localImage`

    async def send(self, content: Content) -> AsyncIterator[Event]:
        started = self._thread is None
        await self._connected()
        if started:
            yield Started(model=self._model, login=self._login)
        assert self._process is not None and self._thread is not None
        self._events = asyncio.Queue()
        self._streamed.clear()
        self._failure, self._stop = None, False
        self._total_before = dict(self._usage.get("total") or {})
        try:
            answer = await self._process.request(
                "turn/start", {"threadId": self._thread, "input": self._inputs(content)}
            )
        except (RpcError, RpcClosed) as error:
            raise BackendError(f"Codex did not take the message: {error}") from error
        self._turn = answer["turn"]["id"]
        if self._stop:
            await self.interrupt()
        while True:
            event = await self._events.get()
            if isinstance(event, BaseException):
                raise BackendError(f"Codex stopped: {event}") from event
            yield event
            if isinstance(event, Ended):
                self._turn = None
                return

    async def interrupt(self) -> None:
        if self._process is None or self._thread is None:
            return
        if self._turn is None:
            self._stop = True
            return
        with contextlib.suppress(RpcError, RpcClosed):  # the turn may have ended meanwhile
            await self._process.request("turn/interrupt", {"threadId": self._thread, "turnId": self._turn})

    async def close(self) -> None:
        if self._endpoint is not None:
            self._bridge.close(self._endpoint)
        if self._process is not None:
            await self._process.close()
        if self._files is not None:
            shutil.rmtree(self._files, ignore_errors=True)
        self._process = self._endpoint = self._files = None

    # ---- starting ----
    async def _connected(self) -> None:
        if self._thread is not None:
            return
        spec = self._spec
        self._endpoint = await self._bridge.open(spec.specs, spec.host.serve_tool)
        self._process = RpcProcess(self._on_notify, self._on_request, self._on_exit)
        env = {**os.environ, TOKEN_VARIABLE: self._endpoint.token}
        try:
            await self._process.start([self._cli_path, "app-server"], env=env, cwd=spec.cwd)
            await self._process.request("initialize", {"clientInfo": CLIENT})
            await self._process.notify("initialized", {})
            params: dict[str, Any] = {
                "cwd": str(spec.cwd),
                "approvalPolicy": "never",
                "sandbox": "read-only",
                "baseInstructions": spec.system_prompt,
                "config": overrides(self._endpoint),
            }
            if spec.model is not None:
                params["model"] = spec.model
            if spec.resume is not None:
                answer = await self._process.request("thread/resume", {**params, "threadId": spec.resume})
            else:
                answer = await self._process.request("thread/start", params)
        except (OSError, RpcError, RpcClosed) as error:
            await self.close()
            raise BackendError(f"Codex did not start: {error}") from error
        self._thread = answer["thread"]["id"]
        self._model = answer.get("model")

    def _inputs(self, content: Content) -> list[dict[str, Any]]:
        if isinstance(content, str):
            return [{"type": "text", "text": content}]
        inputs = []
        for block in content:
            if block["type"] == "image":
                inputs.append({"type": "localImage", "path": str(self._image(block["source"]))})
            else:
                inputs.append({"type": "text", "text": block["text"]})
        return inputs

    def _image(self, source: dict[str, str]) -> Path:
        """Writes an attached image to a private folder: Codex takes images as files."""
        if self._files is None:
            self._files = Path(tempfile.mkdtemp(prefix="quire-codex-"))
        suffix = source["media_type"].split("/")[-1]
        file = self._files / f"{len(list(self._files.iterdir()))}.{suffix}"
        file.write_bytes(base64.b64decode(source["data"]))
        return file

    # ---- what Codex sends ----
    def _on_exit(self, stderr: str) -> None:
        self._events.put_nowait(RpcClosed(stderr))

    async def _on_request(self, method: str, params: dict[str, Any]) -> Any:
        """Codex asks the client. Its own approvals are always declined: its tools stay unused. The
        notebook tools never ask here, since Quire decides inside each call."""
        if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            return {"decision": "decline"}
        if method == "mcpServer/elicitation/request":
            return {"action": "accept" if params.get("serverName") == SERVER else "decline", "content": None}
        raise RpcError(-32601, f"Quire does not handle {method}.")

    def _on_notify(self, method: str, params: dict[str, Any]) -> None:
        if params.get("threadId") not in (None, self._thread):
            return
        for event in self._translate(method, params):
            self._events.put_nowait(event)

    def _translate(self, method: str, params: dict[str, Any]) -> list[Event]:
        item = params.get("item") or {}
        kind = item.get("type")
        if method == "item/started" and kind == "agentMessage":
            return [TextStarted()]
        if method == "item/agentMessage/delta":
            self._streamed.add(params.get("itemId", ""))
            return [Text(params.get("delta", ""))]
        if method == "item/completed" and kind == "agentMessage" and item.get("id") not in self._streamed:
            return [Text(item.get("text", ""))]
        if method == "item/reasoning/summaryTextDelta":
            return [Text(params.get("delta", ""), thinking=True)]
        if method in ("item/started", "item/completed") and self._is_own_tool(item):
            if method == "item/started":
                return [ToolStarted(id=item["id"], name=self._tool_name(item), input=self._tool_input(item))]
            failed = item.get("status") in ("failed", "declined") or bool(item.get("error"))
            return [ToolEnded(id=item["id"], error=failed)]
        if method == "thread/tokenUsage/updated":
            self._usage = params.get("tokenUsage") or {}
            return []
        if method == "error" and not params.get("willRetry"):
            self._failure = (params.get("error") or {}).get("message")
            return []
        if method == "turn/completed":
            return [self._ended(params.get("turn") or {})]
        return []

    @staticmethod
    def _is_own_tool(item: dict[str, Any]) -> bool:
        if item.get("type") == "mcpToolCall":
            return item.get("server") != SERVER  # the notebook tools are traced by Quire itself
        return item.get("type") in TOOL_ITEMS

    @staticmethod
    def _tool_name(item: dict[str, Any]) -> str:
        if item.get("type") == "mcpToolCall":
            return f"{item.get('server')}.{item.get('tool')}"
        return TOOL_ITEMS[item["type"]]

    @staticmethod
    def _tool_input(item: dict[str, Any]) -> dict[str, Any]:
        if item.get("type") == "mcpToolCall" and isinstance(item.get("arguments"), dict):
            return item["arguments"]
        if item.get("type") == "commandExecution":
            return {"command": item.get("command")}
        if item.get("type") == "webSearch":
            return {"query": item.get("query")}
        return {}

    def _ended(self, turn: dict[str, Any]) -> Ended:
        error = None
        if turn.get("status") == "failed":
            error = (turn.get("error") or {}).get("message") or self._failure or "The turn failed."
        last = self._usage.get("last") or {}
        total = self._usage.get("total") or {}

        def spent(key: str) -> int:
            return int(total.get(key, 0)) - int(self._total_before.get(key, 0))

        usage = None
        if total:
            usage = p.Usage(
                input=spent("inputTokens") - spent("cachedInputTokens"),
                cache_read=spent("cachedInputTokens"),
                output=spent("outputTokens"),
            )
        return Ended(
            session_id=self._thread,
            usage=usage,
            error=error,
            context_used=last.get("totalTokens"),
            context_max=self._usage.get("modelContextWindow"),
        )

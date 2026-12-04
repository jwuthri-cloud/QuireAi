"""JSON-RPC 2.0 with an agent CLI over its stdin and stdout, one message per line.

Codex's app server and opencode's ACP server both speak it. Either side sends requests: the CLI asks the
client for approvals and the like, and gets an answer from `on_request`.
"""

import asyncio
import contextlib
import json
import os
import signal
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

LINE_LIMIT = 64 * 1024 * 1024  # one message: a model list or a long tool output is large
CLOSE_SECONDS = 5.0  # how long the CLI gets to end by itself once its stdin is closed
STDERR_LINES = 40

OnNotify = Callable[[str, dict[str, Any]], None]
OnRequest = Callable[[str, dict[str, Any]], Awaitable[Any]]


class RpcError(Exception):
    """The other side answered a request with an error."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code, self.data = code, data


class RpcClosed(Exception):
    """The CLI ended. The message holds the last lines it wrote to stderr."""


class RpcProcess:
    def __init__(self, on_notify: OnNotify, on_request: OnRequest, on_exit: Callable[[str], None]) -> None:
        self._on_notify = on_notify
        self._on_request = on_request
        self._on_exit = on_exit  # (the last lines of stderr), once the CLI has ended
        self._process: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 0
        self._writing = asyncio.Lock()
        self._stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self._tasks: set[asyncio.Task[Any]] = set()
        self._exited: str | None = None  # why it ended, once it has

    async def start(self, command: list[str], *, env: dict[str, str], cwd: Path) -> None:
        self._process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
            limit=LINE_LIMIT,
            start_new_session=True,  # its own process group: `close` ends the helpers it starts too
        )
        self._spawn(self._read())
        self._spawn(self._read_stderr())

    @property
    def stderr(self) -> str:
        return "\n".join(self._stderr)

    async def request(self, method: str, params: dict[str, Any]) -> Any:
        if self._exited is not None:
            raise RpcClosed(self._exited)
        self._next_id += 1
        number = self._next_id
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[number] = future
        try:
            await self._send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
            return await future
        finally:
            self._pending.pop(number, None)

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def close(self) -> None:
        process = self._process
        if process is None:
            return
        if process.returncode is None:
            with contextlib.suppress(OSError):
                if process.stdin is not None:
                    process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), CLOSE_SECONDS)
            except TimeoutError:
                for sent in (signal.SIGTERM, signal.SIGKILL):
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, sent)
                    try:
                        await asyncio.wait_for(process.wait(), CLOSE_SECONDS)
                        break
                    except TimeoutError:
                        continue
        for task in list(self._tasks):
            task.cancel()

    # ---- inside ----
    def _spawn(self, work: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(self, message: dict[str, Any]) -> None:
        assert self._process is not None and self._process.stdin is not None
        line = json.dumps(message, ensure_ascii=False) + "\n"
        async with self._writing:
            try:
                self._process.stdin.write(line.encode())
                await self._process.stdin.drain()
            except (ConnectionError, RuntimeError) as error:  # RuntimeError: the pipe is already closed
                raise RpcClosed(self._exited or self.stderr or str(error)) from error

    async def _read(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        while line := await self._process.stdout.readline():
            try:
                message = json.loads(line)
            except ValueError:
                continue  # not a message: a CLI may print other things to stdout
            if isinstance(message, dict):
                self._dispatch(message)
        await self._process.wait()
        self._exited = self.stderr or f"the CLI ended with exit code {self._process.returncode}"
        for future in self._pending.values():
            if not future.done():
                future.set_exception(RpcClosed(self._exited))
        self._on_exit(self._exited)

    async def _read_stderr(self) -> None:
        assert self._process is not None and self._process.stderr is not None
        while line := await self._process.stderr.readline():
            self._stderr.append(line.decode(errors="replace").rstrip())

    def _dispatch(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method is None:  # an answer to one of our requests
            future = self._pending.get(message.get("id"))  # type: ignore[arg-type]
            if future is None or future.done():
                return
            if "error" in message:
                error = message["error"] or {}
                future.set_exception(
                    RpcError(error.get("code", 0), error.get("message", ""), error.get("data"))
                )
            else:
                future.set_result(message.get("result"))
        elif "id" in message:
            self._spawn(self._answer(message["id"], method, message.get("params") or {}))
        else:
            self._on_notify(method, message.get("params") or {})

    async def _answer(self, number: Any, method: str, params: dict[str, Any]) -> None:
        try:
            reply = {"jsonrpc": "2.0", "id": number, "result": await self._on_request(method, params)}
        except RpcError as error:
            reply = {"jsonrpc": "2.0", "id": number, "error": {"code": error.code, "message": str(error)}}
        with contextlib.suppress(RpcClosed):
            await self._send(reply)

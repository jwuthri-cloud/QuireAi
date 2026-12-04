"""The notebook tools over MCP, for agent CLIs that run outside Quire (Codex, opencode).

One small HTTP server on 127.0.0.1, on a port the system picks, started when a conversation first needs
it. It speaks MCP's streamable HTTP transport in its simplest form: each request is one JSON-RPC message
in a POST, and each answer is one JSON body; there is no event stream and no MCP session.

Each conversation gets its own token. A request whose bearer token is not a live one gets 401, so only
the CLI that Quire started for that conversation can call its tools: the token reaches the CLI in its
environment, never on a command line. A request with an `Origin` header (a web page) or another `Host`
is refused as well.
"""

import asyncio
import contextlib
import json
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import h11

from .tools import Spec, ToolResult

PATH = "/mcp"
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")  # the MCP versions this server speaks, newest first
MAX_BODY = 16 * 1024 * 1024
READ_SIZE = 65536

Serve = Callable[[str, dict[str, Any]], Awaitable[ToolResult]]
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Endpoint:
    url: str
    token: str


@dataclass(frozen=True)
class _Route:
    specs: list[Spec]
    serve: Serve


@dataclass(frozen=True)
class _Reply:
    status: int
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = ()


def tool_list(specs: list[Spec]) -> list[dict[str, Any]]:
    return [
        {
            "name": spec.name,
            "description": spec.description,
            "inputSchema": spec.schema,
            # Edits are proposals the user can undo; runs change the kernel for good.
            "annotations": {"readOnlyHint": spec.kind == "read", "destructiveHint": spec.kind == "execute"},
        }
        for spec in specs
    ]


def tool_content(result: ToolResult) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": result.text}]
    content += [{"type": "image", "data": data, "mimeType": mime} for mime, data in result.images]
    return {"content": content, "isError": result.error}


class ToolBridge:
    def __init__(self) -> None:
        self._server: asyncio.Server | None = None
        self._port = 0
        self._routes: dict[str, _Route] = {}  # token -> the tools of one conversation
        self._starting = asyncio.Lock()

    async def open(self, specs: list[Spec], serve: Serve) -> Endpoint:
        """An endpoint for one conversation: its tools, served by `serve` until `close`."""
        async with self._starting:
            if self._server is None:
                self._server = await asyncio.start_server(self._connection, "127.0.0.1", 0)
                self._port = self._server.sockets[0].getsockname()[1]
        token = secrets.token_urlsafe(32)
        self._routes[token] = _Route(specs, serve)
        return Endpoint(url=f"http://127.0.0.1:{self._port}{PATH}", token=token)

    def close(self, endpoint: Endpoint) -> None:
        self._routes.pop(endpoint.token, None)

    async def stop(self) -> None:
        self._routes.clear()
        server, self._server = self._server, None
        if server is not None:
            server.close()
            server.close_clients()
            await server.wait_closed()

    # ---- MCP ----
    @staticmethod
    async def _answer(route: _Route, message: dict[str, Any]) -> dict[str, Any] | None:
        """The JSON-RPC answer to one message, or None for a notification or a response."""
        if "method" not in message or "id" not in message:
            return None  # notifications (initialized, cancelled) need nothing
        method, params = message["method"], message.get("params") or {}

        def result(value: dict[str, Any]) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": message["id"], "result": value}

        def error(code: int, text: str) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": code, "message": text}}

        if method == "initialize":
            asked = params.get("protocolVersion")
            return result(
                {
                    "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "quire", "version": "1"},
                }
            )
        if method == "ping":
            return result({})
        if method == "tools/list":
            return result({"tools": tool_list(route.specs)})
        if method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments") or {}
            if not any(spec.name == name for spec in route.specs) or not isinstance(arguments, dict):
                return result(tool_content(ToolResult(f"There is no tool {name!r} here.", error=True)))
            try:
                return result(tool_content(await route.serve(name, arguments)))
            except Exception as failure:  # a bug in a tool: the agent is told, the log has the trace
                log.exception("notebook tool %s failed", name)
                return error(-32603, f"{name} failed inside Quire: {type(failure).__name__}: {failure}")
        return error(-32601, f"Method not found: {method}")

    async def _reply(self, request: h11.Request, body: bytes) -> _Reply:
        headers = {name.decode().lower(): value.decode("latin-1") for name, value in request.headers}
        if request.target.decode("latin-1").split("?")[0] != PATH:
            return _Reply(404)
        hosts = (f"127.0.0.1:{self._port}", f"localhost:{self._port}")
        if "origin" in headers or headers.get("host") not in hosts:
            return _Reply(403)
        if request.method != b"POST":
            return _Reply(405, headers=(("Allow", "POST"),))
        scheme, _, token = headers.get("authorization", "").partition(" ")
        route = self._routes.get(token) if scheme.lower() == "bearer" else None
        if route is None:
            return _Reply(401, headers=(("WWW-Authenticate", "Bearer"),))
        try:
            message = json.loads(body)
        except ValueError:
            return _Reply(400)
        if not isinstance(message, dict):
            return _Reply(400)  # a batch: MCP no longer has them
        answer = await self._answer(route, message)
        if answer is None:
            return _Reply(202)
        return _Reply(200, json.dumps(answer).encode(), (("Content-Type", "application/json"),))

    # ---- HTTP ----
    async def _connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One HTTP/1.1 connection: requests one after the other, until the client closes it."""
        connection = h11.Connection(h11.SERVER)

        async def next_event() -> Any:
            while (event := connection.next_event()) is h11.NEED_DATA:
                connection.receive_data(await reader.read(READ_SIZE))
            return event

        async def send(reply: _Reply) -> None:
            fields = [("Content-Length", str(len(reply.body))), *reply.headers]
            writer.write(connection.send(h11.Response(status_code=reply.status, headers=fields)) or b"")
            if reply.body:
                writer.write(connection.send(h11.Data(data=reply.body)) or b"")
            writer.write(connection.send(h11.EndOfMessage()) or b"")
            await writer.drain()

        try:
            while isinstance(request := await next_event(), h11.Request):
                body = bytearray()
                while not isinstance(event := await next_event(), h11.EndOfMessage):
                    if isinstance(event, h11.ConnectionClosed):
                        return
                    body += event.data
                    if len(body) > MAX_BODY:
                        await send(_Reply(413))
                        return
                await send(await self._reply(request, bytes(body)))
                if connection.our_state is h11.MUST_CLOSE:
                    return
                connection.start_next_cycle()
        except h11.RemoteProtocolError:
            with contextlib.suppress(h11.LocalProtocolError, ConnectionError):
                await send(_Reply(400))
        except ConnectionError:
            pass  # the CLI went away, for example after an interrupt
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

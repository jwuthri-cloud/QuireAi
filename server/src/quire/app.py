"""The HTTP and WebSocket surface: login, the served folder, one socket per open notebook, the web app."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from urllib.parse import quote

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import protocol as p
from .agent.backends.base import Backend
from .agent.commit_message import CommitWriter
from .agent.prompt import SYSTEM_PROMPT, PromptStore
from .auth import Access
from .doc import ipynb
from .doc.model import Cell, Notebook
from .file_api import file_routes
from .files import FolderListing, PathError, inside, list_folder, normal
from .git_api import git_routes
from .hub import Agent, Connection, Hub, NotebookPathError, Room
from .terminal import Terminals

log = logging.getLogger("quire")

TERMINAL_BACKLOG_BYTES = 1024 * 1024  # output waiting for one page; above this the terminal stops reading


class HostCheck:
    """Rejects every request whose Host header is not this server."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        self.app = app
        self.access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = {key.decode("latin-1"): value.decode("latin-1") for key, value in scope["headers"]}
            if not self.access.host_ok(headers):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 4403})
                else:
                    await PlainTextResponse("unknown host", status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(
    root: Path,
    access: Access,
    make_agent: Callable[[Room], Agent],
    web_dist: Path | None,
    prompts: PromptStore,
    backends: Sequence[Backend] = (),  # the agent CLIs, for what is not a chat: a commit message
) -> Starlette:
    hub = Hub(root, make_agent)
    terminals = Terminals()

    def refused(request: Request) -> Response | None:
        if not access.origin_ok(request.headers):
            return PlainTextResponse("request from another site", status_code=403)
        if not access.logged_in(request.cookies):
            return PlainTextResponse("open the link that `quire` printed", status_code=401)
        return None

    async def login(request: Request) -> Response:
        session = access.login(request.query_params.get("token", ""))
        if session is None:
            return PlainTextResponse("this link is no longer valid: start `quire` again", status_code=401)
        notebook = request.query_params.get("path")
        response = RedirectResponse("/" if notebook is None else f"/?path={quote(notebook, safe='')}")
        response.set_cookie(access.cookie, session, httponly=True, samesite="strict")
        return response

    async def files(request: Request) -> Response:
        """GET ?folder=<path>: the folders and files right in that folder; without it, in the root."""
        denied = refused(request)
        if denied is not None:
            return denied
        relative = request.query_params.get("folder", "")
        try:
            folder = inside(hub.root, relative)
        except PathError as error:
            return PlainTextResponse(str(error), status_code=400)
        if not folder.is_dir():
            return PlainTextResponse(f"no such folder: {relative}", status_code=404)
        entries = await asyncio.to_thread(list_folder, hub.root, relative, hub.kernels())
        listing = FolderListing(root=str(hub.root), folder=normal(relative), entries=entries)
        return Response(listing.model_dump_json(), media_type="application/json")

    async def create_notebook(request: Request) -> Response:
        denied = refused(request)
        if denied is not None:
            return denied
        try:
            relative = (await request.json())["path"]
            path = hub.resolve(relative)
        except (ValueError, KeyError, TypeError) as error:
            return PlainTextResponse(str(error), status_code=400)
        if path.exists():
            return PlainTextResponse(f"{relative} already exists", status_code=409)
        path.parent.mkdir(parents=True, exist_ok=True)
        ipynb.write(path, Notebook(cells=[Cell(kind="code")]), None)
        return JSONResponse({"path": str(path.relative_to(hub.root))}, status_code=201)

    async def system_prompt(request: Request) -> Response:
        """GET: the system prompt in use, and the built-in one. PUT {"text"}: keep the user's own text."""
        denied = refused(request)
        if denied is not None:
            return denied
        if request.method == "PUT":
            try:
                text = (await request.json())["text"]
                if not isinstance(text, str):
                    raise ValueError('"text" must be a string.')
                prompts.save(text)
            except (ValueError, KeyError, TypeError) as error:  # ValueError: bad JSON, or a refused prompt
                return PlainTextResponse(str(error), status_code=400)
        return JSONResponse({"text": prompts.text(), "custom": prompts.custom, "builtin": SYSTEM_PROMPT})

    async def socket(websocket: WebSocket) -> None:
        if not (access.origin_ok(websocket.headers) and access.logged_in(websocket.cookies)):
            await websocket.close(code=4401, reason="not logged in")
            return
        try:
            room = hub.room(websocket.query_params.get("path", ""))
        except (NotebookPathError, OSError, ValueError) as error:  # ValueError: not a valid notebook file
            await websocket.close(code=4404, reason=str(error)[:120])
            return
        await websocket.accept()
        connection = Connection()
        room.join(connection)

        async def write() -> None:
            while True:
                await websocket.send_text(await connection.outbox.get())

        writer = asyncio.create_task(write())
        try:
            while True:
                text = await websocket.receive_text()
                try:
                    message = p.CLIENT_MESSAGE.validate_json(text)
                except ValidationError as error:
                    connection.send(
                        p.ErrorMessage(message=f"Message not understood: {error.errors()[0]['msg']}")
                    )
                    continue
                try:
                    await room.handle(connection, message)
                except Exception as error:  # one bad message must not end the session; show it and go on
                    log.exception("handling %s failed", message.t)
                    connection.send(p.ErrorMessage(message=f"{type(error).__name__}: {error}"))
        except WebSocketDisconnect:
            pass
        finally:
            writer.cancel()
            room.leave(connection)

    async def terminal(websocket: WebSocket) -> None:
        """The shell of a notebook. See quire.terminal and the terminal messages in quire.protocol."""
        if not (access.origin_ok(websocket.headers) and access.logged_in(websocket.cookies)):
            await websocket.close(code=4401, reason="not logged in")
            return
        try:
            notebook = hub.resolve(websocket.query_params.get("path", ""))
        except NotebookPathError as error:
            await websocket.close(code=4404, reason=str(error)[:120])
            return
        await websocket.accept()
        shell = await terminals.of(notebook)
        outbox: asyncio.Queue[bytes | None] = asyncio.Queue()
        waiting = 0  # bytes in the outbox
        held = False

        def on_output(data: bytes | None) -> None:
            nonlocal waiting, held
            outbox.put_nowait(data)
            waiting += len(data or b"")
            if waiting > TERMINAL_BACKLOG_BYTES and not held:
                held = True
                shell.hold()

        def caught_up() -> None:
            nonlocal held
            if held:
                held = False
                shell.release()

        async def write() -> None:
            nonlocal waiting
            while True:
                data = await outbox.get()
                if data is None:
                    await websocket.send_text(p.TerminalExit(code=shell.exit_code).model_dump_json())
                    continue
                await websocket.send_bytes(data)
                waiting -= len(data)
                if waiting == 0:
                    caught_up()

        await websocket.send_bytes(shell.attach(on_output))
        writer = asyncio.create_task(write())
        try:
            while True:
                message = p.TERMINAL_MESSAGE.validate_json(await websocket.receive_text())
                match message:
                    case p.TerminalInput():
                        shell.write(message.data.encode())
                    case p.TerminalSize():
                        shell.resize(message.cols, message.rows)
                    case p.TerminalEnd():
                        await shell.end()
        except WebSocketDisconnect:
            pass
        except ValidationError:
            await websocket.close(code=4400, reason="message not understood")
        finally:
            writer.cancel()
            shell.detach(on_output)
            caught_up()

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        yield
        await terminals.close()
        await hub.close()

    routes = [
        Route("/api/login", login),
        Route("/api/files", files),
        Route("/api/notebooks", create_notebook, methods=["POST"]),
        Route("/api/prompt", system_prompt, methods=["GET", "PUT"]),
        *git_routes(hub.root, refused, CommitWriter(backends)),
        *file_routes(hub.root, refused),
        WebSocketRoute("/ws", socket),
        WebSocketRoute("/terminal", terminal),
    ]
    if web_dist is not None:
        routes.append(Mount("/", StaticFiles(directory=web_dist, html=True)))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(HostCheck, access=access)
    app.state.hub = hub
    return app

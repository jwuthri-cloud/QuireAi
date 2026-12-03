"""The HTTP and WebSocket surface: login, the notebook list, one socket per open notebook, the web app."""

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Callable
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
from .auth import COOKIE, Access
from .doc import ipynb
from .doc.model import Cell, Notebook
from .hub import Agent, Connection, Hub, NotebookPathError, Room

log = logging.getLogger("quire")

SKIPPED_FOLDERS = {"node_modules", "__pycache__", "site-packages"}
MAX_LISTED = 500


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


def list_notebooks(root: Path) -> list[dict[str, object]]:
    found = []
    for folder, subfolders, files in os.walk(root):
        subfolders[:] = [name for name in subfolders if name[0] != "." and name not in SKIPPED_FOLDERS]
        for name in files:
            if name.endswith(".ipynb"):
                path = Path(folder) / name
                found.append({"path": str(path.relative_to(root)), "modified": path.stat().st_mtime})
    found.sort(key=lambda entry: entry["modified"], reverse=True)
    return found[:MAX_LISTED]


def create_app(
    root: Path, access: Access, make_agent: Callable[[Room], Agent], web_dist: Path | None
) -> Starlette:
    hub = Hub(root, make_agent)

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
        response.set_cookie(COOKIE, session, httponly=True, samesite="strict")
        return response

    async def files(request: Request) -> Response:
        return refused(request) or JSONResponse(
            {"root": str(hub.root), "files": await asyncio.to_thread(list_notebooks, hub.root)}
        )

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

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        yield
        await hub.close()

    routes = [
        Route("/api/login", login),
        Route("/api/files", files),
        Route("/api/notebooks", create_notebook, methods=["POST"]),
        WebSocketRoute("/ws", socket),
    ]
    if web_dist is not None:
        routes.append(Mount("/", StaticFiles(directory=web_dist, html=True)))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(HostCheck, access=access)
    app.state.hub = hub
    return app

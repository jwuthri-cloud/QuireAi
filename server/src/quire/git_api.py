"""The HTTP routes of the Git view. See quire.git for what they ask git, and how.

Outside a repository (or without git) each route answers {"repo": false}, and the page shows no Git
parts. A path outside the served folder or a bad ref is a 400; a git failure is a 500 with git's reason.
"""

import asyncio
from collections.abc import Callable
from pathlib import Path

import nbformat
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from . import git
from .doc import ipynb
from .doc.model import Cell
from .files import PathError

NOT_A_REPOSITORY = {"repo": False}


class CommittedNotebook(BaseModel):
    """GET /api/git/notebook: a notebook as it is in a commit, in the same cell model as the live one."""

    repo: bool = True
    ref: str
    cells: list[Cell] | None  # None: the notebook is not in that commit
    strips_outputs: bool  # Quire's clean filter applies to it: its commits have no outputs


def _json(model: BaseModel) -> Response:
    return Response(model.model_dump_json(), media_type="application/json")


def git_routes(root: Path, refused: Callable[[Request], Response | None]) -> list[Route]:
    """The routes, for the served folder `root`. `refused` is the app's login and origin check."""

    async def run(answer: Callable[[], Response]) -> Response:
        """Runs `answer` (which calls git) off the event loop, and turns its errors into answers."""
        try:
            return await asyncio.to_thread(answer)
        except (PathError, git.RefError) as error:
            return PlainTextResponse(str(error), status_code=400)
        except git.GitError as error:
            return PlainTextResponse(str(error), status_code=500)

    async def status(request: Request) -> Response:
        """GET ?folder=<path>: the branch, and the changed and untracked files under that folder."""

        if (denied := refused(request)) is not None:
            return denied

        def answer() -> Response:
            found = git.status(root, request.query_params.get("folder", ""))
            return JSONResponse(NOT_A_REPOSITORY) if found is None else _json(found)

        return await run(answer)

    async def notebook(request: Request) -> Response:
        """GET ?path=<notebook>&ref=<commit, HEAD by default>: the notebook's cells in that commit."""

        if (denied := refused(request)) is not None:
            return denied

        def answer() -> Response:
            path = request.query_params.get("path", "")
            ref = git.check_ref(request.query_params.get("ref", "HEAD"))
            if git.repository(root) is None:
                return JSONResponse(NOT_A_REPOSITORY)
            data = git.show(root, path, ref)
            try:
                cells = None if data is None else ipynb.loads(data).cells
            except (ValueError, nbformat.ValidationError) as error:  # ValueError: not UTF-8 or not JSON
                return PlainTextResponse(f"{path} at {ref} is not a valid notebook: {error}", status_code=422)
            strips = git.strips_outputs(root, path)
            return _json(CommittedNotebook(ref=ref, cells=cells, strips_outputs=strips))

        return await run(answer)

    async def output_filter(request: Request) -> Response:
        """GET: whether outputs are kept out of Git, and what turning it on writes. PUT {"on": bool}: turn
        it on or off. The page sends the PUT only on the user's click."""
        if (denied := refused(request)) is not None:
            return denied
        on: bool | None = None
        if request.method == "PUT":
            try:
                on = (await request.json())["on"]
            except (ValueError, KeyError, TypeError) as error:
                return PlainTextResponse(f"expected {{'on': true or false}}: {error}", status_code=400)
            if not isinstance(on, bool):
                return PlainTextResponse('"on" must be true or false', status_code=400)

        def answer() -> Response:
            if git.repository(root) is None:
                return JSONResponse(NOT_A_REPOSITORY)
            return _json(git.filter_state(root) if on is None else git.set_filter(root, on))

        return await run(answer)

    return [
        Route("/api/git/status", status),
        Route("/api/git/notebook", notebook),
        Route("/api/git/filter", output_filter, methods=["GET", "PUT"]),
    ]

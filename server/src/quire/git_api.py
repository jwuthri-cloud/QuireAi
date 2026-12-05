"""The HTTP routes of the Git view. See quire.git for what they ask git, and how.

Outside a repository (or without git) each route answers {"repo": false}, and the page shows no Git
parts. A path outside the served folder, a bad ref or a bad body is a 400; a git failure is a 500 with
git's reason. A commit that git refuses (a hook said no, nothing is staged) is an answer, not a failure.
"""

import asyncio
from collections.abc import Callable
from pathlib import Path

import nbformat
from pydantic import BaseModel, ConfigDict, Field, ValidationError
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


class StageRequest(BaseModel):
    """POST /api/git/stage. `path` says which repository: the one that holds it (the open notebook)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    path: str = ""
    paths: list[str] = Field(min_length=1, max_length=5000)
    staged: bool


class CommitRequest(BaseModel):
    """POST /api/git/commit. `path` says which repository, as in StageRequest."""

    model_config = ConfigDict(strict=True, extra="forbid")

    path: str = ""
    message: str = Field(max_length=100_000)


def _json(model: BaseModel) -> Response:
    return Response(model.model_dump_json(), media_type="application/json")


def git_routes(root: Path, refused: Callable[[Request], Response | None]) -> list[Route]:
    """The routes, for the served folder `root`. `refused` is the app's login and origin check."""

    async def run(answer: Callable[[], Response]) -> Response:
        """Runs `answer` (which calls git) off the event loop, and turns its errors into answers."""
        try:
            return await asyncio.to_thread(answer)
        except (PathError, git.RefError, ValidationError) as error:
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
            if git.place(root, path) is None:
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

    async def changes(request: Request) -> Response:
        """GET ?path=<a file or folder>: the repository that holds it, and what a commit there would
        take. Without a path, the repository of the served folder."""
        if (denied := refused(request)) is not None:
            return denied

        def answer() -> Response:
            found = git.changes(root, request.query_params.get("path", ""))
            return JSONResponse(NOT_A_REPOSITORY) if found is None else _json(found)

        return await run(answer)

    async def stage(request: Request) -> Response:
        """POST {"path", "paths", "staged"}: put the files into the next commit, or take them out of
        it. Answers the changes as they are after it."""
        if (denied := refused(request)) is not None:
            return denied
        body = await request.body()

        def answer() -> Response:
            asked = StageRequest.model_validate_json(body)
            if git.place(root, asked.path) is None:
                return JSONResponse(NOT_A_REPOSITORY)
            git.stage(root, asked.path, asked.paths, asked.staged)
            found = git.changes(root, asked.path)
            return JSONResponse(NOT_A_REPOSITORY) if found is None else _json(found)

        return await run(answer)

    async def commit(request: Request) -> Response:
        """POST {"path", "message"}: commit what is staged. The page sends it only on the user's click."""
        if (denied := refused(request)) is not None:
            return denied
        body = await request.body()

        def answer() -> Response:
            asked = CommitRequest.model_validate_json(body)
            if asked.message.strip() == "":
                return PlainTextResponse("the commit message is empty", status_code=400)
            if git.place(root, asked.path) is None:
                return JSONResponse(NOT_A_REPOSITORY)
            return _json(git.commit(root, asked.path, asked.message))

        return await run(answer)

    return [
        Route("/api/git/status", status),
        Route("/api/git/notebook", notebook),
        Route("/api/git/filter", output_filter, methods=["GET", "PUT"]),
        Route("/api/git/changes", changes),
        Route("/api/git/stage", stage, methods=["POST"]),
        Route("/api/git/commit", commit, methods=["POST"]),
    ]

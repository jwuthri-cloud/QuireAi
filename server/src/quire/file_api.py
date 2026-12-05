"""The HTTP routes of the files that are not notebooks: read one, see an image, save a text file.

Every path goes through `inside`, so it stays in the served folder. A text file is shown and edited as
text only; an image is served with headers that keep it from running scripts; any other file is only
described. Notebooks have their own save path: these routes never write a `.ipynb`.
"""

import asyncio
import contextlib
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Route

from .files import PathError, inside, normal

TEXT_LIMIT = 2 * 1024 * 1024  # bytes: a larger file is not shown as text, and a larger text is not saved

IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".ico": "image/vnd.microsoft.icon",
}

# The served folder can hold files from someone else, and an SVG (or a file the browser would sniff as
# HTML) opened at /api/file/raw must never run scripts in Quire's origin, where they could call the API
# with the user's cookie. So the browser must take the declared type as it is (nosniff), and treat the
# answer as a sandboxed page that loads and runs nothing (CSP). An <img> never runs scripts anyway.
RAW_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'",
    "Cache-Control": "no-store",
}


class FileError(Exception):
    """A request about a file that cannot be met, with the HTTP status that says why."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class FileInfo(BaseModel):
    """GET /api/file?path=<path>: what the file is, and its text when it is a text file."""

    path: str
    kind: Literal["text", "image", "other"]
    size: int  # bytes
    version: str  # changes whenever the file changes on disk
    text: str | None = None  # kind "text" only
    media_type: str | None = None  # kind "image" only
    too_large: bool = False  # kind "other" only: larger than TEXT_LIMIT, so not read


class FileWrite(BaseModel):
    """PUT /api/file: the new text of a text file, and the version it was read at."""

    path: str
    text: str
    version: str
    overwrite: bool = False  # write even when the file changed on disk since `version`


class FileSaved(BaseModel):
    """The answer to PUT /api/file."""

    path: str
    version: str
    size: int


def _version(status: os.stat_result) -> str:
    return f"{status.st_mtime_ns}-{status.st_size}"


def _file(root: Path, relative: str) -> Path:
    """The existing regular file `relative` in `root`. A path out of the root is a 400, no file a 404."""
    try:
        path = inside(root, relative)
    except PathError as error:
        raise FileError(400, str(error)) from error
    if not path.is_file():
        raise FileError(404, f"no such file: {relative}")
    return path


def _as_text(data: bytes) -> str | None:
    """`data` as text: it decodes as UTF-8 and holds no NUL byte. None when it is not text."""
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def describe(root: Path, relative: str) -> FileInfo:
    """What the file `relative` is: a text file with its text, an image, or another file."""
    path = _file(root, relative)
    name = normal(relative)
    media_type = IMAGE_TYPES.get(path.suffix.lower())
    if media_type is not None:
        status = path.stat()
        return FileInfo(
            path=name, kind="image", size=status.st_size, version=_version(status), media_type=media_type
        )
    with path.open("rb") as file:
        status = os.fstat(file.fileno())
        if status.st_size > TEXT_LIMIT:
            return FileInfo(
                path=name, kind="other", size=status.st_size, version=_version(status), too_large=True
            )
        text = _as_text(file.read())
    kind: Literal["text", "other"] = "other" if text is None else "text"
    return FileInfo(path=name, kind=kind, size=status.st_size, version=_version(status), text=text)


def image(root: Path, relative: str) -> tuple[Path, str]:
    """The image file `relative`, and its media type. Another kind of file is a 415."""
    path = _file(root, relative)
    media_type = IMAGE_TYPES.get(path.suffix.lower())
    if media_type is None:
        raise FileError(415, f"not an image: {relative}")
    return path, media_type


def write(root: Path, request: FileWrite) -> FileSaved:
    """Writes the new text of an existing text file, atomically: a temp file in the same folder, with
    the file's mode, then a replace. Refuses a notebook, a new file, a file that is not text, and a
    file that changed on disk since the version the page read (409), unless `overwrite` is set."""
    relative = request.path
    if PurePosixPath(relative).suffix.lower() == ".ipynb":
        raise FileError(400, f"{relative} is a notebook: notebooks are saved from their own page")
    path = _file(root, relative)  # never a new file: 404 when there is none
    data = request.text.encode("utf-8")
    if len(data) > TEXT_LIMIT:
        raise FileError(413, f"the text is larger than {TEXT_LIMIT // (1024 * 1024)} MB: not saved")
    if b"\0" in data:
        raise FileError(400, "the text holds a NUL byte: not saved")
    current = describe(root, relative)
    if current.kind != "text":
        raise FileError(400, f"{relative} is not a text file: not saved")
    if current.version != request.version and not request.overwrite:
        raise FileError(409, f"{relative} changed on disk since it was read")
    mode = stat.S_IMODE(path.stat().st_mode)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".quire-tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp)
        raise
    status = path.stat()
    return FileSaved(path=normal(relative), version=_version(status), size=status.st_size)


def _json(model: BaseModel) -> Response:
    return Response(model.model_dump_json(), media_type="application/json")


def file_routes(root: Path, refused: Callable[[Request], Response | None]) -> list[Route]:
    """The routes, for the served folder `root`. `refused` is the app's login and origin check."""

    async def run(answer: Callable[[], Response]) -> Response:
        """Runs `answer` (which reads or writes the disk) off the event loop, and turns its errors into
        answers: a FileError with its status, another OS error as a 500 with its reason."""
        try:
            return await asyncio.to_thread(answer)
        except FileError as error:
            return PlainTextResponse(str(error), status_code=error.status)
        except OSError as error:
            return PlainTextResponse(f"{type(error).__name__}: {error}", status_code=500)

    async def file(request: Request) -> Response:
        """GET ?path=<path>: what the file is (FileInfo). PUT FileWrite: save a text file (FileSaved)."""
        if (denied := refused(request)) is not None:
            return denied
        if request.method == "GET":
            relative = request.query_params.get("path", "")
            return await run(lambda: _json(describe(root, relative)))
        try:
            change = FileWrite.model_validate_json(await request.body())
        except ValidationError as error:
            return PlainTextResponse(f"not a file write: {error.errors()[0]['msg']}", status_code=400)
        return await run(lambda: _json(write(root, change)))

    async def raw(request: Request) -> Response:
        """GET ?path=<image>: the bytes of an image, with its media type. Other files are refused."""
        if (denied := refused(request)) is not None:
            return denied

        def answer() -> Response:
            path, media_type = image(root, request.query_params.get("path", ""))
            return FileResponse(path, media_type=media_type, headers=RAW_HEADERS)

        return await run(answer)

    return [
        Route("/api/file", file, methods=["GET", "PUT"]),
        Route("/api/file/raw", raw),
    ]

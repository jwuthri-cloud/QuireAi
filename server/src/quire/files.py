"""The served folder: paths that come from the page, and what one folder holds."""

import os
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel

from .kernel.session import KernelState

# Folders of tools, not of the user's work. Hidden folders (.venv, .git, ...) are left out too.
SKIPPED_FOLDERS = {"node_modules", "__pycache__", "site-packages"}


class PathError(ValueError):
    """A path from the page that is not inside the root folder, or not what was asked for."""


class FolderEntry(BaseModel):
    name: str
    path: str  # relative to the root, with "/" between the parts
    kind: Literal["folder", "notebook", "file"]  # "file": any other file
    kernel: KernelState | None = None  # the state of the notebook's kernel, while one runs


class FolderListing(BaseModel):
    """GET /api/files?folder=<path>: the folders and files right in one folder."""

    root: str
    folder: str
    entries: list[FolderEntry]


def inside(root: Path, relative: str) -> Path:
    """`relative`, a path from the page, as a resolved path in `root` (which must be resolved itself).

    Refuses an absolute path, any `..`, and a symlink that leads out of `root`. "" is `root` itself.
    """
    parts = PurePosixPath(relative)
    if "\0" in relative or parts.is_absolute() or ".." in parts.parts:
        raise PathError(f"not a path inside {root}: {relative}")
    path = (root / parts).resolve()
    if not path.is_relative_to(root):
        raise PathError(f"not a path inside {root}: {relative}")
    return path


def normal(relative: str) -> str:
    """A relative path as the page names it: "" for the root, no "./", no "/" at the end."""
    path = PurePosixPath(relative)
    return "" if path == PurePosixPath(".") else path.as_posix()


def _is_virtual_env(folder: Path) -> bool:
    return (folder / "pyvenv.cfg").is_file()


def list_folder(root: Path, relative: str, kernels: dict[str, KernelState]) -> list[FolderEntry]:
    """The folders and files right in the folder `relative` (checked with `inside` first), folders
    first, each group by name. The paths of the entries start with `relative`, as the page asked.

    Leaves out hidden entries, folders of tools (see SKIPPED_FOLDERS, and virtual environments) and
    symlinks that lead out of `root`. `kernels`: the state of each running kernel, by notebook path.
    """
    prefix = PurePosixPath(normal(relative))
    entries = []
    with os.scandir(root / prefix) as found:
        for item in found:
            if item.name.startswith("."):
                continue
            if item.is_dir():
                if item.name in SKIPPED_FOLDERS or _is_virtual_env(Path(item.path)):
                    continue
                kind: Literal["folder", "notebook", "file"] = "folder"
            elif item.is_file():
                kind = "notebook" if item.name.endswith(".ipynb") else "file"
            else:
                continue  # a broken symlink, a socket, a pipe
            if not Path(item.path).resolve().is_relative_to(root):
                continue
            path = (prefix / item.name).as_posix()
            entries.append(FolderEntry(name=item.name, path=path, kind=kind, kernel=kernels.get(path)))
    entries.sort(key=lambda entry: (entry.kind != "folder", entry.name.casefold(), entry.name))
    return entries

"""What changed in a file since a commit, line by line: the file on disk against its committed text.

The committed text comes from `git.show` (a blob read with `cat-file`), and the lines are compared here
with difflib. Quire runs no `git diff`: a repository's config can name an external diff or textconv
program for it (see the top of quire.git).
"""

import difflib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import git
from .files import inside

CONTEXT_LINES = 3  # unchanged lines shown around each change
MAX_BYTES = 2 * 1024 * 1024  # of each side: the same limit as the text a file tab opens
MAX_LINES = 20_000  # of each side: difflib takes long on more

State = Literal["changed", "same", "new", "deleted", "endings", "binary", "large"]


class DiffLine(BaseModel):
    kind: Literal["same", "add", "del"]
    text: str


class Hunk(BaseModel):
    """A run of changed lines with the unchanged lines around it."""

    old_start: int  # the number of its first line in the commit, from 1
    new_start: int  # the number of its first line on disk, from 1
    lines: list[DiffLine]


class FileDiff(BaseModel):
    """GET /api/git/diff: the file on disk against a commit.

    `state` says what the hunks are: "changed" (some lines differ), "new" (not in the commit: every line
    is added), "deleted" (not on disk: every line is removed). The other states have no hunks: "same",
    "endings" (only line endings or the last newline differ), "binary" (a side is not UTF-8 text) and
    "large" (a side is over the limit)."""

    repo: Literal[True] = True
    ref: str
    state: State
    hunks: list[Hunk] = []
    added: int = 0
    removed: int = 0
    old_lines: int = 0  # lines of the file in the commit
    new_lines: int = 0  # lines of the file on disk


def _lines(data: bytes) -> list[str] | None:
    """The lines of a text file, without their ends; None when it is not UTF-8 text."""
    if b"\0" in data:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = text.replace("\r\n", "\n").split("\n")
    return lines[:-1] if lines[-1] == "" else lines  # the newline that ends the file starts no line


def hunks_of(before: list[str], after: list[str]) -> list[Hunk]:
    """The changes that turn `before` into `after`, each with CONTEXT_LINES unchanged lines around it."""
    matcher = difflib.SequenceMatcher(None, before, after)
    hunks: list[Hunk] = []
    for group in matcher.get_grouped_opcodes(CONTEXT_LINES):
        lines: list[DiffLine] = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                lines += [DiffLine(kind="same", text=text) for text in before[i1:i2]]
                continue
            lines += [DiffLine(kind="del", text=text) for text in before[i1:i2]]
            lines += [DiffLine(kind="add", text=text) for text in after[j1:j2]]
        hunks.append(Hunk(old_start=group[0][1] + 1, new_start=group[0][3] + 1, lines=lines))
    return hunks


def file_diff(root: Path, relative: str, ref: str = "HEAD", old: str | None = None) -> FileDiff | None:
    """The file `relative` on disk against the commit `ref`. `old` is where the file was in that commit,
    for a file that was renamed since. Both paths come from the page and are checked with `inside`.
    None when the file is neither on disk nor in the commit. Raises as `git.show` does."""
    before = git.show(root, relative if old is None else old, ref)
    path = inside(root, relative)
    on_disk = path.is_file()
    if not on_disk and before is None:
        return None
    if (on_disk and path.stat().st_size > MAX_BYTES) or (before is not None and len(before) > MAX_BYTES):
        return FileDiff(ref=ref, state="large")  # not read
    after = path.read_bytes() if on_disk else None
    if before == after:
        return FileDiff(ref=ref, state="same")
    old_lines = [] if before is None else _lines(before)
    new_lines = [] if after is None else _lines(after)
    if old_lines is None or new_lines is None:
        return FileDiff(ref=ref, state="binary")
    if max(len(old_lines), len(new_lines)) > MAX_LINES:
        return FileDiff(ref=ref, state="large")
    counts = {"old_lines": len(old_lines), "new_lines": len(new_lines)}
    if old_lines == new_lines:
        # Also an empty file that is new or deleted: it has no line to show.
        state: State = "new" if before is None else "deleted" if after is None else "endings"
        return FileDiff(ref=ref, state=state, **counts)
    hunks = hunks_of(old_lines, new_lines)
    kinds = [line.kind for hunk in hunks for line in hunk.lines]
    state = "new" if before is None else "deleted" if after is None else "changed"
    return FileDiff(
        ref=ref, state=state, hunks=hunks, added=kinds.count("add"), removed=kinds.count("del"), **counts
    )

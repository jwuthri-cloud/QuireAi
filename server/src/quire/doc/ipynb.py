"""Reading and writing .ipynb files (nbformat 4.5).

Round-trip rule: a notebook that Quire loads and saves without edits keeps its cells, outputs and
metadata. Agent cells are stored as markdown cells whose source shows the prompt and the answer, so
Jupyter and GitHub render them; the structured copy lives in `metadata.quire`.
"""

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

import nbformat
from nbformat import v4

from . import arms
from .model import QUIRE, Cell, Notebook

AGENT_MARK = "✦"


class ExternalChange(Exception):
    """The file on disk is not the one Quire last read or wrote."""


def _plain(value: Any) -> Any:
    """NotebookNode -> plain dicts and lists."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def render_agent_cell(prompt: str, answer: str) -> str:
    quoted = "\n".join(f"> {line}" if line else ">" for line in prompt.splitlines()) or ">"
    return f"**{AGENT_MARK} Asked Claude**\n\n{quoted}\n\n{answer}".rstrip() + "\n"


def from_nbformat(node: nbformat.NotebookNode) -> Notebook:
    cells = []
    for raw in node.cells:
        metadata = _plain(raw.get("metadata", {}))
        flags = metadata.get(QUIRE, {})
        if raw.cell_type == "markdown" and flags.get("kind") == "agent":
            flags = dict(flags)  # `kind` and `prompt` live in the model as Cell.kind and Cell.source
            del flags["kind"]
            source = flags.pop("prompt", "")
            if flags:
                metadata[QUIRE] = flags
            else:
                del metadata[QUIRE]
            kind = "agent"
        else:
            source = raw.source
            kind = raw.cell_type
        cells.append(
            Cell(
                id=raw.id,
                kind=kind,
                source=source,
                outputs=_plain(raw.get("outputs", [])),
                execution_count=raw.get("execution_count"),
                metadata=metadata,
                attachments=_plain(raw["attachments"]) if "attachments" in raw else None,
            )
        )
    return Notebook(cells=cells, metadata=_plain(node.metadata), nbformat_minor=node.nbformat_minor)


def to_nbformat(nb: Notebook) -> nbformat.NotebookNode:
    cells = []
    for cell in nb.cells:
        metadata = _plain(cell.metadata)
        raw: dict[str, Any] = {"id": cell.id, "metadata": metadata}
        if cell.kind == "agent":
            flags = {**metadata.get(QUIRE, {}), "kind": "agent", "prompt": cell.source}
            metadata[QUIRE] = flags
            raw["cell_type"] = "markdown"
            raw["source"] = render_agent_cell(cell.source, flags.get("answer", ""))
        else:
            raw["cell_type"] = cell.kind
            raw["source"] = cell.source
        if cell.kind == "code":
            raw["outputs"] = _plain(cell.outputs)
            raw["execution_count"] = cell.execution_count
        if cell.attachments is not None and cell.kind in ("markdown", "raw"):
            raw["attachments"] = _plain(cell.attachments)
        cells.append(raw)
    return nbformat.from_dict(
        {"cells": cells, "metadata": _plain(nb.metadata), "nbformat": 4, "nbformat_minor": nb.nbformat_minor}
    )


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def loads(data: bytes) -> Notebook:
    """A notebook from the bytes of an .ipynb file. Raises ValueError or an nbformat error otherwise."""
    node = nbformat.reads(data.decode("utf-8"), as_version=4)
    if node.nbformat_minor < 5:
        # nbformat 4.5 introduced cell ids, which every Quire op relies on.
        node = v4.upgrade(node, from_version=4, from_minor=node.nbformat_minor)
    nbformat.validate(node)
    notebook = from_nbformat(node)
    arms.repair(notebook)  # another program may have moved or removed cells of a block of arms
    return notebook


def read(path: Path) -> tuple[Notebook, str]:
    """Loads a notebook. Returns it with the digest of the file as read."""
    data = path.read_bytes()
    return loads(data), _digest(data)


def write(path: Path, nb: Notebook, expected_digest: str | None, *, overwrite: bool = False) -> str:
    """Saves atomically. `expected_digest` is what `read` or the last `write` returned (None: new file).

    Raises ExternalChange when the file on disk differs from that, so another program's edits are
    never overwritten silently. `overwrite=True` is the user's explicit choice to replace them.
    """
    on_disk = _digest(path.read_bytes()) if path.exists() else None
    if on_disk != expected_digest and not overwrite:
        raise ExternalChange(f"{path} changed on disk since Quire last read it")
    node = to_nbformat(nb)
    nbformat.validate(node)
    data = nbformat.writes(node).encode("utf-8")
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as temp:
            temp.write(data)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return _digest(data)

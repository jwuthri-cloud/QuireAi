"""`quire strip`: a notebook without its outputs, for Git's clean filter.

Git runs the clean filter on each notebook it reads from the working tree (`git add`, `git status`, `git
diff`), so the outputs never reach a commit while the file on disk keeps them. The result is written
with the same JSON layout as Quire's own save (nbformat's writer: sorted keys, one space of indent, lines
of text split), and the same input always gives the same bytes: a notebook that Quire saved without
outputs passes through unchanged.
"""

import json
import sys
from typing import Any

from nbformat import v4

# Cell metadata that describes a run, not the cell: Jupyter's run times.
TRANSIENT_CELL_METADATA = ("execution", "ExecuteTime")
# Notebook metadata that describes a run: the saved state of the widgets, which belongs to their outputs.
TRANSIENT_NOTEBOOK_METADATA = ("widgets",)


def _is_notebook(raw: Any) -> bool:
    return isinstance(raw, dict) and raw.get("nbformat") == 4 and isinstance(raw.get("cells"), list)


def strip(data: bytes) -> bytes:
    """`data`, an .ipynb file, without outputs, execution counts and transient metadata.

    Input that is not an nbformat 4 notebook comes back unchanged. A clean filter must never lose a
    file: Git stores what the filter prints, so an error here would put an empty or broken file in the
    commit. Passing the bytes through stores the file as it is, which the user can still see and fix.
    """
    try:
        raw = json.loads(data.decode("utf-8"))
        if not _is_notebook(raw):
            return data
        # The same reader and writer that nbformat.reads and nbformat.writes use, without their
        # validation: validation gives new random ids to cells that lack one, so the bytes would change
        # from one run to the next.
        node = v4.nbjson.to_notebook(raw)
        for cell in node.cells:
            if cell.get("cell_type") == "code":
                cell["outputs"] = []
                cell["execution_count"] = None
            metadata = cell.get("metadata")
            if isinstance(metadata, dict):
                for key in TRANSIENT_CELL_METADATA:
                    metadata.pop(key, None)
        for key in TRANSIENT_NOTEBOOK_METADATA:
            node.metadata.pop(key, None)
        return v4.writes_json(node).encode("utf-8")
    except (ValueError, TypeError, KeyError, AttributeError):
        # ValueError: not UTF-8 or not JSON. The others: JSON that has the notebook keys but not their
        # shapes (a cell that is not an object, a source that is not text).
        return data


def main() -> None:
    """Reads a notebook on stdin and writes it on stdout without outputs. Always exits 0."""
    sys.stdout.buffer.write(strip(sys.stdin.buffer.read()))
    sys.stdout.buffer.flush()

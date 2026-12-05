"""`quire strip`: no outputs, stable bytes, Quire's own layout, and bad input passed through."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from quire.doc import ipynb
from quire.doc.model import QUIRE, Cell, Notebook
from quire.doc.strip import strip

OUTPUT = {"output_type": "execute_result", "execution_count": 3, "data": {"text/plain": "3"}, "metadata": {}}


def saved(path: Path, nb: Notebook) -> bytes:
    """The bytes of Quire's own save."""
    ipynb.write(path, nb, None, overwrite=True)
    return path.read_bytes()


def with_outputs() -> Notebook:
    return Notebook(
        cells=[
            Cell(id="md", kind="markdown", source="# Title\n\nsome *text*"),
            Cell(
                id="code",
                kind="code",
                source="x = 1\nx + 2",
                outputs=[OUTPUT, {"output_type": "stream", "name": "stdout", "text": "a\nb\n"}],
                execution_count=3,
                metadata={
                    "tags": ["keep"],
                    "execution": {"iopub.status.idle": "2026-01-01"},
                    "ExecuteTime": {},
                },
            ),
            Cell(id="ask", kind="agent", source="what is x?", metadata={QUIRE: {"answer": "x is 1"}}),
        ],
        metadata={
            "kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
            "widgets": {},
        },
    )


def without_outputs() -> Notebook:
    nb = with_outputs()
    code = nb.cells[1]
    code.outputs, code.execution_count, code.metadata = [], None, {"tags": ["keep"]}
    del nb.metadata["widgets"]
    return nb


def test_strip_removes_outputs_counts_and_run_metadata_and_keeps_the_rest(tmp_path):
    stripped = json.loads(strip(saved(tmp_path / "a.ipynb", with_outputs())))
    markdown, code, agent = stripped["cells"]
    assert code["outputs"] == [] and code["execution_count"] is None
    assert code["metadata"] == {"tags": ["keep"]}
    assert code["source"] == ["x = 1\n", "x + 2"]
    assert markdown["source"] == ["# Title\n", "\n", "some *text*"]
    assert (
        agent["metadata"][QUIRE]["answer"] == "x is 1" and agent["metadata"][QUIRE]["prompt"] == "what is x?"
    )
    assert stripped["metadata"] == {
        "kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}
    }


def test_strip_gives_the_bytes_of_quires_own_save(tmp_path):
    stripped = strip(saved(tmp_path / "a.ipynb", with_outputs()))
    clean = saved(tmp_path / "b.ipynb", without_outputs())
    assert stripped == clean  # same layout: no noise in a diff
    assert strip(clean) == clean  # a notebook without outputs passes through unchanged
    assert strip(stripped) == stripped  # stable


def test_a_stripped_notebook_survives_a_round_trip_through_quires_save(tmp_path):
    stripped = strip(saved(tmp_path / "a.ipynb", with_outputs()))
    (tmp_path / "s.ipynb").write_bytes(stripped)
    nb, digest = ipynb.read(tmp_path / "s.ipynb")
    ipynb.write(tmp_path / "s.ipynb", nb, digest)
    assert (tmp_path / "s.ipynb").read_bytes() == stripped


def test_strip_keeps_cells_without_ids_as_they_are():
    """nbformat's validation would give each cell a new random id, so the bytes would change every run."""
    raw = {
        "cells": [{"cell_type": "code", "source": "1", "metadata": {}, "outputs": [], "execution_count": 1}],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    once = strip(json.dumps(raw).encode())
    assert strip(once) == once and "id" not in json.loads(once)["cells"][0]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not json at all",
        b"\xff\xfe broken utf-8",
        b"[1, 2]",
        b'{"nbformat": 3, "worksheets": []}',
        b'{"nbformat": 4, "cells": "nope"}',
        b'{"nbformat": 4, "cells": [1, 2]}',
        b'{"nbformat": 4, "cells": [{"cell_type": "code", "source": 5}], "metadata": {}}',
    ],
)
def test_bad_input_passes_through_unchanged(data):
    assert strip(data) == data


@pytest.mark.parametrize("module", ["quire", "quire.cli"])
def test_the_command_reads_stdin_and_always_exits_0(tmp_path, module):
    """`python -m quire strip` is what the filter runs; `quire strip` (quire.cli) is the same command."""
    notebook = saved(tmp_path / "a.ipynb", with_outputs())
    command = [sys.executable, "-c", "from quire.cli import main; main()", "strip"]
    if module == "quire":
        command = [sys.executable, "-m", "quire", "strip"]
    done = subprocess.run(command, input=notebook, capture_output=True, check=False)
    assert (done.returncode, done.stdout) == (0, strip(notebook))
    bad = subprocess.run(command, input=b"{oops", capture_output=True, check=False)
    assert (bad.returncode, bad.stdout) == (0, b"{oops")

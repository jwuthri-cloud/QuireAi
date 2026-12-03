import json

import nbformat
import pytest
from nbformat import v4

from quire.doc import ipynb
from quire.doc.model import Cell, Notebook

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQAY3Y2wAAAAAElFTkSuQmCC"


def rich_notebook() -> nbformat.NotebookNode:
    nb = v4.new_notebook()
    nb.metadata = {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "version": "3.13.1"},
        "custom_tool": {"keep": [1, 2, {"deep": True}]},
    }
    markdown = v4.new_markdown_cell("# Title\n\n![img](attachment:a.png)")
    markdown["attachments"] = {"a.png": {"image/png": PNG}}
    code = v4.new_code_cell(
        "import pandas as pd\ndf = pd.DataFrame()\ndf",
        execution_count=4,
        metadata={"tags": ["parameters"], "collapsed": False},
        outputs=[
            v4.new_output("stream", name="stdout", text="line 1\nline 2\n"),
            v4.new_output("stream", name="stderr", text="warn\n"),
            v4.new_output(
                "execute_result",
                data={"text/plain": "Empty DataFrame", "text/html": "<div>\n<table></table>\n</div>"},
                execution_count=4,
            ),
            v4.new_output(
                "display_data",
                data={"image/png": PNG, "text/plain": "<Figure>"},
                metadata={"image/png": {"width": 1}},
            ),
            v4.new_output(
                "error",
                ename="ZeroDivisionError",
                evalue="division by zero",
                traceback=["\u001b[31mTrace\u001b[0m", "line"],
            ),
        ],
    )
    raw = v4.new_raw_cell("raw text", metadata={"raw_mimetype": "text/latex"})
    empty = v4.new_code_cell("")
    nb.cells = [markdown, code, raw, empty]
    return nb


def test_round_trip_keeps_everything():
    original = rich_notebook()
    restored = ipynb.to_nbformat(ipynb.from_nbformat(original))
    assert json.loads(nbformat.writes(restored)) == json.loads(nbformat.writes(original))


def test_old_notebook_without_cell_ids_is_upgraded(tmp_path):
    old = {
        "nbformat": 4,
        "nbformat_minor": 2,
        "metadata": {},
        "cells": [
            {
                "cell_type": "code",
                "source": ["x = 1\n", "x"],
                "metadata": {},
                "outputs": [],
                "execution_count": None,
            },
            {"cell_type": "markdown", "source": "text", "metadata": {}},
        ],
    }
    path = tmp_path / "old.ipynb"
    path.write_text(json.dumps(old))
    nb, _ = ipynb.read(path)
    assert nb.nbformat_minor == 5
    assert [cell.source for cell in nb.cells] == ["x = 1\nx", "text"]
    assert len({cell.id for cell in nb.cells}) == 2 and all(cell.id for cell in nb.cells)


def test_agent_cell_is_stored_as_readable_markdown():
    nb = Notebook(
        cells=[
            Cell(
                id="q1",
                kind="agent",
                source="Why is val loss flat?\nSecond line",
                metadata={"quire": {"kind": "agent", "answer": "The LR is 0.", "status": "done"}},
            )
        ]
    )
    node = ipynb.to_nbformat(nb)
    stored = node.cells[0]
    assert stored.cell_type == "markdown"
    assert stored.source == "**✦ Asked Claude**\n\n> Why is val loss flat?\n> Second line\n\nThe LR is 0.\n"
    assert stored.metadata["quire"]["prompt"] == "Why is val loss flat?\nSecond line"

    back = ipynb.from_nbformat(node).cells[0]
    assert (back.kind, back.source) == ("agent", "Why is val loss flat?\nSecond line")
    assert back.flags == {"answer": "The LR is 0.", "status": "done"}  # kind and prompt are not flags


def test_write_is_atomic_and_refuses_to_overwrite_foreign_changes(tmp_path):
    path = tmp_path / "nb.ipynb"
    nb = ipynb.from_nbformat(rich_notebook())

    digest = ipynb.write(path, nb, expected_digest=None)
    loaded, read_digest = ipynb.read(path)
    assert read_digest == digest
    assert loaded.model_dump() == nb.model_dump()
    assert [p.name for p in tmp_path.iterdir()] == ["nb.ipynb"]

    path.write_text(path.read_text().replace("line 1", "edited elsewhere"))
    with pytest.raises(ipynb.ExternalChange):
        ipynb.write(path, nb, expected_digest=digest)
    assert "edited elsewhere" in path.read_text()

    with pytest.raises(ipynb.ExternalChange):
        ipynb.write(tmp_path / "exists.ipynb", nb, expected_digest="not-a-new-file")

from quire.context.graph import RunGraph, names_bound, names_used
from quire.context.inventory import SVG_TOKENS, describe_output, output_text
from quire.context.ledger import Ledger
from quire.context.packet import BUDGET, PacketInput, build, mentions
from quire.context.tokens import clip, estimate
from quire.doc.model import Cell, Notebook
from quire.protocol import Variable


def cells() -> list[Cell]:
    return [
        Cell(id="intro", kind="markdown", source="# Sales analysis\nNotes."),
        Cell(
            id="load",
            kind="code",
            source="import pandas as pd\ndf = pd.read_csv('sales.csv')\ndf.head()",
            execution_count=1,
            outputs=[
                {"output_type": "execute_result", "data": {"text/plain": "   a  b\n0  1  2"}, "metadata": {}}
            ],
        ),
        Cell(id="total", kind="code", source="total = df['a'].sum()\nprint(total)", execution_count=2),
        Cell(id="ask", kind="agent", source="why is total so low? see @2 and $df"),
    ]


def packet_input(notebook: list[Cell], **changes) -> PacketInput:
    values = {
        "name": "sales.ipynb",
        "cells": notebook,
        "asking": "ask",
        "prompt": "what next?",
        "kernel": "idle (.venv)",
        "variables": [
            Variable(name="df", type="DataFrame", shape="3 x 2", summary="columns a: int64", cell="load")
        ],
        "fingerprints": {"df": "DataFrame:1:3 x 2"},
        "graph": RunGraph(),
    }
    return PacketInput(**{**values, **changes})


def test_names_read_and_bound_by_code():
    source = "\n".join(
        [
            "%matplotlib inline",
            "import numpy as np",
            "from os import path as p",
            "def f(a):",
            "    return a + g",
            "x, y = f(1), z",
        ]
    )
    assert names_used(source) == {"f", "z", "a", "g"}
    assert names_bound(source) == {"np", "p", "f", "x", "y"}
    assert names_used("this is ( not python") == set()


def test_stale_cells_and_providers():
    nb = Notebook(cells=cells())
    graph = RunGraph()
    graph.record_run("load", nb.cell("load").rev, ["pd", "df"], [])
    graph.record_run("total", nb.cell("total").rev, ["total"], [])
    assert graph.stale(nb) == []
    assert graph.providers_of(nb.cells, "total") == ["load"]

    graph.record_run("load", nb.cell("load").rev, ["df"], [])  # df was rebound after `total` ran
    assert graph.stale(nb) == ["total"]
    nb.cell("load").rev += 1  # and then `load` was edited
    assert graph.stale(nb) == ["load", "total"]
    graph.forget()
    assert graph.stale(nb) == []
    assert graph.providers_of(nb.cells, "total") == ["load"]  # from the code alone


def test_clip_says_what_was_cut():
    text = "x" * 4000
    cut = clip(text, 100, "read_cell returns more.")
    assert estimate(cut) < 140 and "characters cut here" in cut and "read_cell returns more." in cut
    assert clip("short", 100, "unused") == "short"


def test_mentions_are_found_once_and_emails_are_not():
    named = mentions("compare @2 with @10, $df and $df2; mail a@3.com costs $5, @2 again")
    assert (named.cells, named.variables, named.above) == ([2, 10], ["df", "df2"], False)
    assert mentions("use @above please").above
    assert not mentions("an @aboveboard deal, me@above.com").above


def mentioned(notebook: list[Cell], **changes) -> str:
    _, sections, _ = build(packet_input(notebook, **changes), Ledger())
    return next(section.text for section in sections if section.key == "mentions")


def test_above_gives_the_cells_above_the_asking_cell_in_full():
    notebook = [*cells(), Cell(id="after", kind="code", source="later = 1")]
    text = mentioned(notebook, prompt="explain @above")
    assert text.startswith("@above: 3 cells above cell #4, all in full.\n\n#1 intro markdown\n")
    assert "#2 load code [1]\n```python\nimport pandas as pd" in text and "Output:\n   a  b" in text
    assert "#3 total code [2]" in text
    assert "why is total so low" not in text and "later = 1" not in text  # not the asking cell, not below

    notebook[0].metadata = {"quire": {"hidden": True}}
    text = mentioned(notebook, prompt="explain @above and @2")
    assert text.count("import pandas as pd") == 1  # @2 is not repeated by @above
    assert "@above: 1 other cell above cell #4, all in full." in text and "Sales analysis" not in text

    assert mentioned(notebook, prompt="@above", asking=None).startswith("@above: 4 cells in the notebook")
    first = [Cell(id="ask", kind="agent", source="@above")]
    assert mentioned(first, prompt="@above") == "@above: there are no cells above cell #1."


def test_above_keeps_the_nearest_cells_when_not_all_fit():
    notebook = [Cell(id=f"c{i:02d}", kind="code", source=f"value_{i} = {'x' * 600}") for i in range(30)]
    notebook.append(Cell(id="ask", kind="agent", source="@above"))
    _, sections, _ = build(packet_input(notebook, prompt="@above", variables=[], fingerprints={}), Ledger())
    section = next(section for section in sections if section.key == "mentions")
    assert section.tokens <= int(BUDGET * 0.3)
    kept = section.text.count("```python")
    assert 0 < kept < 30
    assert f"@above: 30 cells above cell #31; only the last {kept} fit here in full." in section.text
    assert f"Cells #1 to #{30 - kept} are left out: read_cell returns each." in section.text
    assert "#30 c29 code" in section.text and "#1 c00 code" not in section.text


def test_first_packet_is_full():
    text, sections, mode = build(
        packet_input(cells(), prompt="why? see @2 and $df", inspected={"df": "df: DataFrame"}), Ledger()
    )
    assert mode == "full" and [s.key for s in sections] == ["notes", "cells", "variables", "mentions"]
    assert text.startswith('<notebook-context mode="full">') and text.endswith("</notebook-context>")
    assert "#2 load code [1] | import pandas as pd (+2 lines) -> result a  b (+1 lines)" in text
    assert ">> #4 ask agent | why is total so low? see @2 and $df" in text
    assert "You are asked from agent cell #4 (ask)" in text
    assert "df  DataFrame  (3 x 2)  columns a: int64  <- #2" in text
    assert "```python\nimport pandas as pd" in text and "$df: df: DataFrame" in text
    assert all(section.tokens == estimate(section.text) for section in sections)


def test_next_packet_holds_exactly_what_changed():
    notebook = cells()
    ledger = Ledger()
    build(packet_input(notebook), ledger)

    text, sections, mode = build(packet_input(notebook), ledger)
    assert mode == "delta" and "Nothing changed in the notebook." in text
    assert "import pandas" not in text  # nothing is repeated

    notebook[2].source = "total = df['b'].sum()\nprint(total)"
    notebook[2].rev += 1
    text, sections, mode = build(
        packet_input(notebook, fingerprints={"df": "DataFrame:2:3 x 2", "total": "int:9:None"}), ledger
    )
    delta = next(section for section in sections if section.key == "delta")
    assert delta.text == (
        "edited:\n#3 total code [2]\n```python\ntotal = df['b'].sum()\nprint(total)\n```\n"
        "new variables: total\nrebound variables: df"
    )
    assert [s.key for s in sections] == ["notes", "delta"]


def test_delta_lists_added_ran_deleted_and_reordered_cells():
    notebook = cells()
    ledger = Ledger()
    build(packet_input(notebook), ledger)
    notebook[1].out_rev += 1
    removed = notebook.pop(0)
    notebook.insert(1, Cell(id="fresh", kind="code", source="z = 1"))
    notebook[2], notebook[3] = notebook[3], notebook[2]
    text, _, _ = build(packet_input(notebook), ledger)
    assert "added:\n#2 fresh code\n```python\nz = 1\n```" in text
    assert "ran: #1 load code [1]" in text and f"deleted: cell {removed.id}" in text
    assert "Cells were reordered" in text


def test_hidden_cells_are_left_out_and_pinned_cells_are_in_full():
    notebook = cells()
    notebook[0].metadata = {"quire": {"hidden": True}}
    notebook[2].metadata = {"quire": {"pinned": True}}
    text, _, _ = build(packet_input(notebook), Ledger())
    assert "Sales analysis" not in text and "1 cells are hidden from you" in text
    assert "Pinned by the user, in full:\n#3 total code [2]\n```python\ntotal = df['a'].sum()" in text


def test_a_long_notebook_stays_inside_the_budget():
    notebook = [
        Cell(id=f"c{i:03d}", kind="code", source=f"value_{i} = compute_something({i}) + {'x' * 80}")
        for i in range(400)
    ]
    notebook.append(Cell(id="ask", kind="agent", source="?"))
    text, sections, _ = build(packet_input(notebook, variables=[], fingerprints={}), Ledger(), budget=3000)
    assert estimate(text) <= 3000
    assert ">> #401 ask agent" in text and "cells not listed here: call list_cells" in text
    assert "#400 c399" in text and "#1 c000" not in text  # the cells nearest the asking cell are kept


def test_without_a_kernel_the_packet_says_so():
    text, _, _ = build(
        packet_input(cells(), variables=None, fingerprints=None, kernel="not started"), Ledger()
    )
    assert "Kernel: not started." in text and "The kernel is not running, so there are no variables." in text


def test_an_image_that_is_only_svg_is_given_as_its_source_where_asked():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect width="2" height="2"/></svg>'
    output = {
        "output_type": "display_data",
        "data": {"image/svg+xml": svg, "text/plain": "<SVG>"},
        "metadata": {},
    }
    assert output_text(output) == "<SVG>\n[image/svg+xml: call read_output to look at it]"
    assert output_text(output, svg_source=True) == (
        f"<SVG>\n[image/svg+xml, as its source: you cannot look at it]\n{svg}"
    )
    # nbformat may store the source as a list of lines
    lines = {
        "output_type": "display_data",
        "data": {"image/svg+xml": ["<svg>\n", "</svg>\n"]},
        "metadata": {},
    }
    assert output_text(lines, svg_source=True).endswith("]\n<svg>\n</svg>")
    # with a PNG of the same image, Claude looks at the PNG
    both = {
        "output_type": "display_data",
        "data": {"image/png": "AAAA", "image/svg+xml": svg},
        "metadata": {},
    }
    assert output_text(both, svg_source=True) == "[image/png, image/svg+xml: call read_output to look at it]"


def test_a_long_svg_source_is_cut():
    svg = "<svg>" + '<path d="M0 0L1 1"/>' * 2000 + "</svg>"
    output = {"output_type": "display_data", "data": {"image/svg+xml": svg}, "metadata": {}}
    text = output_text(output, svg_source=True)
    assert estimate(text) < SVG_TOKENS + 100
    assert "display it as PNG as well" in text and text.endswith("</svg>")


def test_claude_reads_a_coloured_result_without_its_colour_codes():
    coloured = "\x1b[1m[\x1b[0m\x1b[1;36m1\x1b[0m, \x1b[1;36m2\x1b[0m\x1b[1m]\x1b[0m"
    result = {"output_type": "execute_result", "data": {"text/plain": coloured}, "metadata": {}}
    assert output_text(result) == "[1, 2]"
    assert describe_output(result) == "result [1, 2]"

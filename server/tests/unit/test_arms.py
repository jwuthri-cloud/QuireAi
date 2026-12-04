"""Blocks of arms in the flat cell list: views, the shape rule, repair, Keep and Discard."""

import nbformat
import pytest

from quire.doc import arms, ipynb
from quire.doc.checkpoint import TurnCheckpoint
from quire.doc.model import Cell, Notebook
from quire.doc.ops import CellDelete, CellInsert, CellKindSet, CellMove, OpError
from quire.doc.store import NotebookStore

BLOCK = arms.Block(
    id="g1",
    goal="filter the outliers",
    origin="ask",
    arms=[
        arms.Arm(
            id="a", title="z-score", instruction="use a z-score", status="done", verdict="Kept 97 rows."
        ),
        arms.Arm(id="b", title="IQR", instruction="use the IQR"),
    ],
)


def member(cell_id: str, arm: str, source: str = "") -> Cell:
    return Cell(id=cell_id, kind="code", source=source, metadata={"quire": {"arm": arms.tag("g1", arm)}})


def header() -> Cell:
    flags = {"arms": BLOCK.model_dump()}
    return Cell(id="head", kind="markdown", source=arms.render(BLOCK), metadata={"quire": flags})


def notebook() -> Notebook:
    return Notebook(
        cells=[
            Cell(id="load", kind="code", source="rows = [1, 2, 300]"),
            Cell(id="ask", kind="agent", source="try 2 ways to filter the outliers"),
            header(),
            member("a1", "a", "z = 1"),
            member("a2", "a", "z"),
            member("b1", "b", "iqr = 1"),
            Cell(id="tail", kind="code", source="len(rows)"),
        ]
    )


def ids(cells: list[Cell]) -> list[str]:
    return [cell.id for cell in cells]


def test_views_count_a_block_as_one_cell_and_number_an_arm_as_if_it_were_kept():
    cells = notebook().cells
    assert ids(arms.main_view(cells)) == ["load", "ask", "head", "tail"]
    assert ids(arms.arm_view(cells, "g1", "a")) == ["load", "ask", "a1", "a2"]
    assert ids(arms.arm_view(cells, "g1", "b")) == ["load", "ask", "b1"]
    assert arms.key_of(cells[3]) == "g1/a" and arms.key_of(cells[0]) is None
    assert arms.block_of(cells[2]) == BLOCK and arms.block_of(cells[3]) is None


def test_segments_say_where_the_cells_of_an_arm_are_or_go():
    cells = notebook().cells
    assert arms.segment(cells, "g1", "a") == (3, 5)
    assert arms.segment(cells, "g1", "b") == (5, 6)
    assert arms.end_of(cells, 2) == 5 and arms.end_of(cells, 0) == 0
    assert arms.outside(cells, 4) == 6 and arms.outside(cells, 2) == 2
    empty = [cell for cell in cells if arms.member_of(cell) != ("g1", "a")]
    assert arms.segment(empty, "g1", "a") == (3, 3)  # its first cell goes right after the header


def test_the_store_refuses_edits_that_break_a_block():
    store = NotebookStore(notebook(), check=arms.check)
    for ops in (
        [CellDelete(id="head")],  # the members would have no block
        [CellMove(id="tail", index=4)],  # a plain cell between the members
        [CellMove(id="b1", index=3)],  # arm b before arm a
        [CellMove(id="a1", index=0)],  # a member outside its block
        [CellInsert(index=4, cell=Cell(id="new", kind="code"))],  # an untagged cell inside
        [CellInsert(index=1, cell=header().model_copy(update={"id": "twin"}))],  # the same block twice
        [CellKindSet(id="head", kind="code")],  # the header is the block's summary text
        [CellKindSet(id="a1", kind="agent")],  # no question for Claude inside an arm
    ):
        with pytest.raises(OpError):
            store.apply(ops, "user")
        assert ids(store.nb.cells) == ids(notebook().cells)  # rolled back

    store.apply([CellInsert(index=5, cell=member("a3", "a"))], "agent")  # at the end of arm a
    store.apply([CellMove(id="a3", index=3)], "user")  # within arm a
    store.apply([CellInsert(index=7, cell=Cell(id="after", kind="code"))], "user")  # right after the block
    assert ids(store.nb.cells) == ["load", "ask", "head", "a3", "a1", "a2", "b1", "after", "tail"]


def test_keep_makes_one_arm_plain_cells_and_discard_removes_the_block():
    store = NotebookStore(notebook(), check=arms.check)
    store.apply(arms.keep_ops(store.nb.cells, "g1", "a"), "user")
    assert ids(store.nb.cells) == ["load", "ask", "a1", "a2", "tail"]
    assert all(arms.member_of(cell) is None and "quire" not in cell.metadata for cell in store.nb.cells[2:4])

    store = NotebookStore(notebook(), check=arms.check)
    store.apply(arms.discard_ops(store.nb.cells, "g1"), "user")
    assert ids(store.nb.cells) == ["load", "ask", "tail"]


def test_a_block_is_plain_cells_in_the_file_and_survives_a_round_trip(tmp_path):
    path = tmp_path / "nb.ipynb"
    ipynb.write(path, notebook(), None)
    node = nbformat.read(path, as_version=4)
    nbformat.validate(node)
    assert [cell.cell_type for cell in node.cells[2:6]] == ["markdown", "code", "code", "code"]
    assert node.cells[2].source.startswith(
        "**✦ Arms** — filter the outliers\n\n**A · z-score** (done)\n\nKept 97"
    )
    assert "**B · IQR** (running)" in node.cells[2].source

    loaded, _ = ipynb.read(path)
    assert ids(loaded.cells) == ids(notebook().cells) and arms.member_of(loaded.cells[5]) == ("g1", "b")
    block = arms.block_of(loaded.cells[2])
    assert block.arms[0] == BLOCK.arms[0]
    assert block.arm("b").status == "stopped"  # no arm is working in a notebook that was just read
    assert "**B · IQR** (stopped)" in loaded.cells[2].source
    arms.check(loaded)


def test_reading_repairs_a_block_that_another_program_broke(tmp_path):
    broken = notebook()
    cells = {cell.id: cell for cell in broken.cells}
    orphan = Cell(
        id="orphan", kind="code", metadata={"quire": {"arm": arms.tag("gone", "a"), "pinned": True}}
    )
    broken.cells = [
        cells["b1"],
        cells["load"],
        cells["head"],
        cells["tail"],
        cells["a2"],
        orphan,
        cells["a1"],
    ]
    path = tmp_path / "nb.ipynb"
    ipynb.write(path, broken, None)

    loaded, _ = ipynb.read(path)
    assert ids(loaded.cells) == ["load", "head", "a2", "a1", "b1", "tail", "orphan"]
    assert loaded.cells[-1].flags == {"pinned": True}  # a member without its block is a plain cell again
    arms.check(loaded)


def test_cells_made_in_an_arm_carry_its_tag_and_undo_never_lands_inside_a_block():
    store = NotebookStore(notebook(), check=arms.check)
    in_arm = TurnCheckpoint(store, "arm-turn", {"arm": arms.tag("g1", "b")})
    created = in_arm.insert(arms.segment(store.nb.cells, "g1", "b")[1], "code", "iqr * 2")
    assert arms.member_of(store.nb.cell(created.id)) == ("g1", "b")

    plain = NotebookStore(
        Notebook(cells=[Cell(id="x", kind="code"), Cell(id="y", kind="code")]), check=arms.check
    )
    turn = TurnCheckpoint(plain, "turn")
    turn.delete("y")  # it was the second cell; then a block takes the first two places
    plain.apply([CellInsert(index=0, cell=header()), CellInsert(index=1, cell=member("a1", "a"))], "agent")
    turn.undo()
    assert ids(plain.nb.cells) == ["head", "a1", "y", "x"] and turn.tracked["y"].state == "undone"

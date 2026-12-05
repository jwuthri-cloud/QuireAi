import random

import pytest

from quire.doc.model import Cell, Notebook, UnknownCell
from quire.doc.ops import (
    CellDelete,
    CellInsert,
    CellKindSet,
    CellMeta,
    CellMove,
    CellSource,
    CellTiming,
    OpError,
    OutAppend,
    OutClear,
    OutReplace,
    OutStream,
    apply,
)


def content(nb: Notebook) -> list[dict]:
    """The document without revision counters, which only ever move forward."""
    return [cell.model_dump(exclude={"rev", "out_rev"}) for cell in nb.cells]


def sample() -> Notebook:
    return Notebook(
        cells=[
            Cell(id="a", kind="markdown", source="# Title"),
            Cell(
                id="b",
                kind="code",
                source="x = 1",
                execution_count=3,
                outputs=[{"output_type": "stream", "name": "stdout", "text": "hi\n"}],
            ),
            Cell(id="c", kind="code", source="y = 2", metadata={"quire": {"pinned": True}, "tags": ["keep"]}),
        ]
    )


def undo(nb: Notebook, inverse: list) -> None:
    for op in inverse:
        apply(nb, op)


@pytest.mark.parametrize(
    "op",
    [
        CellInsert(index=1, cell=Cell(id="n", kind="code", source="z")),
        CellDelete(id="b"),
        CellMove(id="a", index=2),
        CellSource(id="b", source="x = 2"),
        CellKindSet(id="b", kind="markdown"),
        CellKindSet(id="a", kind="code"),
        CellMeta(id="c", patch={"pinned": None, "hidden": True}),
        CellMeta(id="a", patch={"pinned": True}),
    ],
    ids=lambda op: op.type + ":" + (op.cell.id if isinstance(op, CellInsert) else op.id),
)
def test_edit_op_then_inverse_restores_document(op):
    nb = sample()
    before = content(nb)
    inverse = apply(nb, op)
    assert content(nb) != before
    undo(nb, inverse)
    assert content(nb) == before


def test_random_edit_sequences_undo_cleanly():
    rng = random.Random(7)
    for _ in range(50):
        nb = sample()
        before = content(nb)
        history: list = []
        for step in range(20):
            ids = [cell.id for cell in nb.cells]
            choices = ["insert"] + (["delete", "move", "source", "kind", "meta"] if ids else [])
            what = rng.choice(choices)
            if what == "insert":
                cell = Cell(id=f"n{step}", kind=rng.choice(["code", "markdown", "agent"]), source=str(step))
                op = CellInsert(index=rng.randint(0, len(ids)), cell=cell)
            elif what == "delete":
                op = CellDelete(id=rng.choice(ids))
            elif what == "move":
                op = CellMove(id=rng.choice(ids), index=rng.randrange(len(ids)))
            elif what == "source":
                op = CellSource(id=rng.choice(ids), source=f"edit {step}")
            elif what == "kind":
                op = CellKindSet(id=rng.choice(ids), kind=rng.choice(["code", "markdown", "raw"]))
            else:
                op = CellMeta(
                    id=rng.choice(ids), patch={rng.choice(["pinned", "hidden"]): rng.choice([True, None])}
                )
            history.append(apply(nb, op))
        for inverse in reversed(history):
            undo(nb, inverse)
        assert content(nb) == before


def test_source_and_kind_changes_bump_rev_and_undo_never_reuses_a_rev():
    nb = sample()
    inverse = apply(nb, CellSource(id="b", source="x = 2"))
    assert nb.cell("b").rev == 1
    undo(nb, inverse)
    assert nb.cell("b").source == "x = 1"
    assert nb.cell("b").rev == 2


def test_kind_change_drops_outputs_and_undo_brings_them_back():
    nb = sample()
    inverse = apply(nb, CellKindSet(id="b", kind="markdown"))
    assert nb.cell("b").outputs == [] and nb.cell("b").execution_count is None
    undo(nb, inverse)
    assert nb.cell("b").execution_count == 3
    assert nb.cell("b").outputs[0]["text"] == "hi\n"


def test_meta_patch_removes_empty_namespace_and_keeps_foreign_metadata():
    nb = sample()
    apply(nb, CellMeta(id="c", patch={"pinned": None}))
    assert nb.cell("c").metadata == {"tags": ["keep"]}


def test_stream_op_appends_and_rewrites_the_tail():
    nb = sample()
    apply(nb, OutStream(id="b", index=0, keep=3, text="1/3"))
    assert nb.cell("b").outputs[0]["text"] == "hi\n1/3"
    apply(nb, OutStream(id="b", index=0, keep=3, text="2/3"))  # carriage return: rewrite the last line
    assert nb.cell("b").outputs[0]["text"] == "hi\n2/3"
    assert nb.cell("b").out_rev == 2


def test_output_ops():
    nb = sample()
    apply(
        nb,
        OutAppend(
            id="b", output={"output_type": "display_data", "data": {"text/plain": "v1"}, "metadata": {}}
        ),
    )
    apply(
        nb,
        OutReplace(
            id="b",
            index=1,
            output={"output_type": "display_data", "data": {"text/plain": "v2"}, "metadata": {}},
        ),
    )
    assert nb.cell("b").outputs[1]["data"]["text/plain"] == "v2"
    assert apply(nb, OutClear(id="b")) == []
    assert nb.cell("b").outputs == []


def test_the_times_of_a_run_go_where_nbformat_keeps_them():
    nb = sample()
    cell = nb.cell("b")
    cell.metadata = {"tags": ["keep"], "execution": {"iopub.status.idle": "2020-01-01T00:00:00.000000Z"}}
    revision = cell.out_rev

    assert apply(nb, CellTiming(id="b", started="2026-12-05T16:00:00.000000Z")) == []  # not undoable
    assert cell.metadata["execution"] == {"iopub.execute_input": "2026-12-05T16:00:00.000000Z"}
    ended = CellTiming(id="b", started="2026-12-05T16:00:00.000000Z", ended="2026-12-05T16:00:02.500000Z")
    apply(nb, ended)
    assert cell.metadata == {
        "tags": ["keep"],
        "execution": {
            "iopub.execute_input": "2026-12-05T16:00:00.000000Z",
            "shell.execute_reply": "2026-12-05T16:00:02.500000Z",
        },
    }
    assert (cell.rev, cell.out_rev) == (0, revision + 2)


@pytest.mark.parametrize(
    "op",
    [
        CellInsert(index=9, cell=Cell(id="n", kind="code")),
        CellInsert(index=0, cell=Cell(id="a", kind="code")),
        CellMove(id="a", index=3),
        OutReplace(id="b", index=4, output={}),
        OutStream(id="b", index=0, keep=99, text=""),
    ],
)
def test_ops_that_do_not_fit_are_refused(op):
    nb = sample()
    before = content(nb)
    with pytest.raises(OpError):
        apply(nb, op)
    assert content(nb) == before


def test_unknown_cell():
    with pytest.raises(UnknownCell):
        apply(sample(), CellSource(id="zz", source=""))

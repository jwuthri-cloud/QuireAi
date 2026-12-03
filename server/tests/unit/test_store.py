import pytest

from quire.doc.model import Cell, Notebook
from quire.doc.ops import CellInsert, CellSource, OpError
from quire.doc.store import Conflict, NotebookStore


def store() -> NotebookStore:
    return NotebookStore(Notebook(cells=[Cell(id="a", kind="code", source="x = 1")]))


def test_batches_are_numbered_and_announced():
    s = store()
    seen = []
    unsubscribe = s.subscribe(seen.append)
    batch = s.apply([CellSource(id="a", source="x = 2")], "user", actor="tab-1", ack="c1")
    assert (batch.rev, s.rev, batch.origin, batch.ack) == (1, 1, "user", "c1")
    assert seen == [batch]
    unsubscribe()
    s.apply([CellSource(id="a", source="x = 3")], "user")
    assert len(seen) == 1


def test_a_failing_batch_changes_nothing():
    s = store()
    seen = []
    s.subscribe(seen.append)
    ops = [CellInsert(index=1, cell=Cell(id="b", kind="code")), CellSource(id="missing", source="")]
    with pytest.raises(OpError):
        s.apply(ops, "agent")
    assert [cell.id for cell in s.nb.cells] == ["a"]
    assert s.rev == 0 and seen == []


def test_batch_inverse_undoes_the_whole_batch():
    s = store()
    batch = s.apply(
        [CellInsert(index=1, cell=Cell(id="b", kind="code", source="y")), CellSource(id="a", source="x = 9")],
        "agent",
    )
    s.apply(batch.inverse, "user")
    assert [(cell.id, cell.source) for cell in s.nb.cells] == [("a", "x = 1")]


def test_lease_blocks_other_holders_only():
    s = store()
    s.acquire("a", "tab-1")
    s.acquire("a", "tab-1")
    op = CellSource(id="a", source="agent edit")
    with pytest.raises(Conflict):
        s.check_edit(op, holder="turn-4", base_rev=None)
    with pytest.raises(Conflict):
        s.acquire("a", "tab-2")
    s.check_edit(op, holder="tab-1", base_rev=0)
    s.release_all("tab-1")
    assert s.holder_of("a") is None
    s.check_edit(op, holder="turn-4", base_rev=None)


def test_stale_edit_is_refused():
    s = store()
    s.apply([CellSource(id="a", source="x = 2")], "agent")
    with pytest.raises(Conflict):
        s.check_edit(CellSource(id="a", source="typed on old text"), holder="tab-1", base_rev=0)
    s.check_edit(CellSource(id="a", source="typed on new text"), holder="tab-1", base_rev=1)

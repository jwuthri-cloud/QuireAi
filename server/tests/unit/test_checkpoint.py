import pytest

from quire.doc.checkpoint import TurnCheckpoint
from quire.doc.model import Cell, Notebook
from quire.doc.ops import CellSource
from quire.doc.store import Conflict, NotebookStore


def setup() -> tuple[NotebookStore, TurnCheckpoint]:
    store = NotebookStore(
        Notebook(cells=[Cell(id="a", kind="code", source="x = 1"), Cell(id="b", kind="code", source="y = 2")])
    )
    return store, TurnCheckpoint(store, "turn-1")


def sources(store: NotebookStore) -> list[str]:
    return [cell.source for cell in store.nb.cells]


def test_undo_reverts_insert_edit_delete_and_move():
    store, checkpoint = setup()
    created = checkpoint.insert(1, "code", "new = 0")
    checkpoint.edit("a", "x = 100")
    checkpoint.edit("a", "x = 200")  # two edits: undo goes back to the text before the turn
    checkpoint.delete("b")
    assert sources(store) == ["x = 200", "new = 0"]
    assert {e.cell_id: e.change for e in checkpoint.tracked.values()} == {
        created.id: "created",
        "a": "edited",
        "b": "deleted",
    }
    checkpoint.undo()
    assert sources(store) == ["x = 1", "y = 2"]
    assert all(entry.state == "undone" for entry in checkpoint.tracked.values()) and not checkpoint.open

    checkpoint.move("b", 0)
    assert [cell.id for cell in store.nb.cells] == ["b", "a"]
    checkpoint.undo(["b"])
    assert [cell.id for cell in store.nb.cells] == ["a", "b"]


def test_agent_edits_are_tagged_with_the_turn():
    store, checkpoint = setup()
    batches = []
    store.subscribe(batches.append)
    checkpoint.edit("a", "x = 5")
    checkpoint.undo()
    assert [(batch.origin, batch.actor) for batch in batches] == [("agent", "turn-1"), ("system", "turn-1")]


def test_a_cell_the_user_changed_afterwards_is_a_conflict_unless_forced():
    store, checkpoint = setup()
    checkpoint.edit("a", "x = 5")
    store.apply([CellSource(id="a", source="x = 5  # mine")], "user")
    checkpoint.undo()
    assert checkpoint.tracked["a"].state == "conflict" and store.nb.cell("a").source == "x = 5  # mine"
    checkpoint.undo(["a"], force=True)
    assert checkpoint.tracked["a"].state == "undone" and store.nb.cell("a").source == "x = 1"


def test_keep_closes_the_checkpoint_and_undo_can_be_partial():
    store, checkpoint = setup()
    checkpoint.edit("a", "x = 5")
    checkpoint.edit("b", "y = 6")
    checkpoint.undo(["b"])
    checkpoint.keep()
    assert sources(store) == ["x = 5", "y = 2"]
    assert (checkpoint.tracked["a"].state, checkpoint.tracked["b"].state) == ("kept", "undone")
    checkpoint.undo()  # kept cells stay
    assert sources(store) == ["x = 5", "y = 2"]


def test_the_agent_cannot_change_a_cell_the_user_is_typing_in():
    store, checkpoint = setup()
    store.acquire("a", "tab-1")
    with pytest.raises(Conflict, match="typing"):
        checkpoint.edit("a", "x = 5")
    with pytest.raises(Conflict):
        checkpoint.delete("a")
    assert sources(store) == ["x = 1", "y = 2"] and not checkpoint.tracked


def test_a_cell_created_and_deleted_in_one_turn_leaves_nothing_to_decide():
    store, checkpoint = setup()
    created = checkpoint.insert(0, "markdown", "# note")
    checkpoint.delete(created.id)
    assert not checkpoint.tracked and sources(store) == ["x = 1", "y = 2"]

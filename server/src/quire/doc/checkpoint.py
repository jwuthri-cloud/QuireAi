"""Keep / Undo for the edits of one agent turn.

Every edit the agent makes goes through a TurnCheckpoint. It remembers each cell as it was before the
turn first touched it, so the turn's edits can be undone cell by cell. If the user changed a cell after
the agent did, undo reports a conflict instead of overwriting the user's work (unless forced).

Only the document is covered. What the turn ran in the kernel cannot be undone.
"""

from dataclasses import dataclass
from typing import Any, Literal

from . import arms
from .model import QUIRE, Cell, CellKind
from .ops import CellDelete, CellInsert, CellKindSet, CellMove, CellSource, Op, OpError
from .store import Conflict, NotebookStore

Change = Literal["created", "edited", "deleted"]
State = Literal["open", "kept", "undone", "conflict"]


@dataclass
class Tracked:
    cell_id: str
    change: Change
    before: Cell | None  # the cell before the turn; None when the turn created it
    before_index: int | None
    after_rev: int | None  # the cell's `rev` after the turn's last edit; None once deleted
    moved: bool = False
    state: State = "open"


class TurnCheckpoint:
    def __init__(self, store: NotebookStore, turn_id: str, flags: dict[str, Any] | None = None) -> None:
        self.store = store
        self.turn_id = turn_id
        self.flags = flags  # Quire settings of every cell this turn creates (an arm's cells carry its tag)
        self.tracked: dict[str, Tracked] = {}

    # ---- edits made by the agent ----
    def insert(self, index: int, kind: CellKind, source: str) -> Cell:
        cell = Cell(kind=kind, source=source, metadata={QUIRE: dict(self.flags)} if self.flags else {})
        self._apply([CellInsert(index=index, cell=cell)])
        self.tracked[cell.id] = Tracked(cell.id, "created", None, None, self.store.nb.cell(cell.id).rev)
        return cell

    def edit(self, cell_id: str, source: str) -> None:
        self._require_free(cell_id)
        self._remember(cell_id)
        self._apply([CellSource(id=cell_id, source=source)])
        self._touched(cell_id)

    def move(self, cell_id: str, index: int) -> None:
        self._remember(cell_id)
        self._apply([CellMove(id=cell_id, index=index)])
        self.tracked[cell_id].moved = True
        self._touched(cell_id)

    def delete(self, cell_id: str) -> None:
        self._require_free(cell_id)
        self._remember(cell_id)
        self._apply([CellDelete(id=cell_id)])
        entry = self.tracked[cell_id]
        if entry.change == "created":
            del self.tracked[cell_id]  # created and deleted in the same turn: nothing to keep or undo
        else:
            entry.change, entry.after_rev, entry.state = "deleted", None, "open"

    # ---- the user's decision ----
    def keep(self, cell_ids: list[str] | None = None) -> None:
        for entry in self._selected(cell_ids):
            if entry.state in ("open", "conflict"):
                entry.state = "kept"

    def undo(self, cell_ids: list[str] | None = None, *, force: bool = False) -> None:
        """Reverts the turn's edits. A cell the user changed afterwards becomes `conflict` unless forced."""
        order = {"created": 0, "edited": 1, "deleted": 2}  # remove first, put back last: positions then fit
        entries = sorted(self._selected(cell_ids), key=lambda e: (order[e.change], e.before_index or 0))
        for entry in entries:
            if entry.state not in ("open", "conflict"):
                continue
            ops = self._undo_ops(entry, force)
            if ops is None:
                entry.state = "conflict"
                continue
            try:
                if ops:
                    self.store.apply(ops, "system", actor=self.turn_id)
            except OpError:  # the cell's old place is taken, for example by a block of arms
                entry.state = "conflict"
                continue
            entry.state = "undone"

    def _undo_ops(self, entry: Tracked, force: bool) -> list[Op] | None:
        """The ops that revert one cell now; [] if there is nothing left to revert; None on a conflict."""
        nb = self.store.nb
        if entry.change == "deleted":
            assert entry.before is not None and entry.before_index is not None
            index = arms.outside(nb.cells, min(entry.before_index, len(nb.cells)))
            return [CellInsert(index=index, cell=entry.before)]
        if not nb.has(entry.cell_id):
            return []  # the user already removed it
        if nb.cell(entry.cell_id).rev != entry.after_rev and not force:
            return None
        return [CellDelete(id=entry.cell_id)] if entry.change == "created" else self._restore(entry)

    @property
    def open(self) -> bool:
        return any(entry.state in ("open", "conflict") for entry in self.tracked.values())

    # ---- internals ----
    def _restore(self, entry: Tracked) -> list[Op]:
        assert entry.before is not None and entry.before_index is not None
        cell = self.store.nb.cell(entry.cell_id)
        ops: list[Op] = []
        if cell.kind != entry.before.kind:
            ops.append(CellKindSet(id=cell.id, kind=entry.before.kind))
        if cell.source != entry.before.source:
            ops.append(CellSource(id=cell.id, source=entry.before.source))
        if entry.moved:
            ops.append(CellMove(id=cell.id, index=min(entry.before_index, len(self.store.nb.cells) - 1)))
        return ops

    def _selected(self, cell_ids: list[str] | None) -> list[Tracked]:
        if cell_ids is None:
            return list(self.tracked.values())
        return [self.tracked[cell_id] for cell_id in cell_ids if cell_id in self.tracked]

    def _require_free(self, cell_id: str) -> None:
        if self.store.holder_of(cell_id) is not None:
            raise Conflict(f"the user is typing in cell {cell_id!r} right now")

    def _remember(self, cell_id: str) -> None:
        entry = self.tracked.get(cell_id)
        if entry is None or entry.state in (
            "undone",
            "kept",
        ):  # decided already: what is there now is "before"
            nb = self.store.nb
            before = nb.cell(cell_id).model_copy(deep=True)
            self.tracked[cell_id] = Tracked(cell_id, "edited", before, nb.index_of(cell_id), before.rev)

    def _touched(self, cell_id: str) -> None:
        entry = self.tracked[cell_id]
        entry.after_rev, entry.state = self.store.nb.cell(cell_id).rev, "open"

    def _apply(self, ops: list[Op]) -> None:
        self.store.apply(ops, "agent", actor=self.turn_id)

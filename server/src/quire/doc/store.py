"""The live document of one open notebook: applies op batches, numbers them, and tells listeners.

Single user, so there is no CRDT. Two rules keep edits from colliding:
  - a source edit names the cell revision it was based on; a stale edit is rejected;
  - a cell being edited in the UI is leased, and the agent may not change a leased cell.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from .model import Notebook
from .ops import Op, OpError, apply, touched_cell

Origin = Literal["user", "agent", "kernel", "system"]


class Conflict(Exception):
    """The edit lost a race: the cell changed, or someone else holds it."""


@dataclass
class Batch:
    rev: int
    origin: Origin
    ops: list[Op]
    inverse: list[Op]
    actor: str | None = None  # connection id for user edits, turn id for agent edits
    ack: str | None = None  # the client's own id for this change, echoed back to it


Listener = Callable[[Batch], None]


@dataclass
class NotebookStore:
    nb: Notebook
    rev: int = 0
    check: Callable[[Notebook], None] | None = None  # raises OpError when edits leave a bad document
    _listeners: list[Listener] = field(default_factory=list)
    _leases: dict[str, str] = field(default_factory=dict)  # cell id -> holder

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def apply(
        self, ops: list[Op], origin: Origin, *, actor: str | None = None, ack: str | None = None
    ) -> Batch:
        """Applies a batch of edits atomically: a bad op undoes the ops already applied and raises OpError.

        So does a batch that `check` refuses, for example one that would split a block of arms.
        """
        undo: list[Op] = []
        try:
            for op in ops:
                undo = apply(self.nb, op) + undo
            if self.check is not None:
                self.check(self.nb)
        except (OpError, KeyError) as error:
            for op in undo:
                apply(self.nb, op)
            if isinstance(error, OpError):
                raise
            raise OpError(str(error)) from error
        return self._announce(
            Batch(rev=self.rev + 1, origin=origin, ops=ops, inverse=undo, actor=actor, ack=ack)
        )

    def apply_outputs(self, ops: list[Op]) -> Batch | None:
        """Applies kernel output ops, skipping those whose cell or output is gone (deleted while running)."""
        applied = []
        for op in ops:
            try:
                apply(self.nb, op)
            except (OpError, KeyError):
                continue
            applied.append(op)
        if not applied:
            return None
        return self._announce(Batch(rev=self.rev + 1, origin="kernel", ops=applied, inverse=[]))

    def _announce(self, batch: Batch) -> Batch:
        self.rev = batch.rev
        for listener in list(self._listeners):
            listener(batch)
        return batch

    def replace(self, nb: Notebook) -> None:
        """Swaps in another document (reload from disk). Listeners are not told: send a snapshot instead."""
        self.nb = nb
        self.rev += 1
        self._leases.clear()

    # ---- leases ----
    def acquire(self, cell_id: str, holder: str) -> None:
        current = self._leases.get(cell_id)
        if current is not None and current != holder:
            raise Conflict(f"cell {cell_id!r} is being edited elsewhere")
        self.nb.index_of(cell_id)
        self._leases[cell_id] = holder

    def release(self, cell_id: str, holder: str) -> None:
        if self._leases.get(cell_id) == holder:
            del self._leases[cell_id]

    def release_all(self, holder: str) -> None:
        for cell_id in [cell_id for cell_id, current in self._leases.items() if current == holder]:
            del self._leases[cell_id]

    def holder_of(self, cell_id: str) -> str | None:
        return self._leases.get(cell_id)

    def check_edit(self, op: Op, *, holder: str, base_rev: int | None) -> None:
        """Raises Conflict when `holder` may not apply this edit now."""
        cell_id = touched_cell(op)
        current = self._leases.get(cell_id)
        if current is not None and current != holder:
            raise Conflict(f"cell {cell_id!r} is being edited elsewhere")
        if base_rev is not None and self.nb.has(cell_id) and self.nb.cell(cell_id).rev != base_rev:
            raise Conflict(f"cell {cell_id!r} changed since revision {base_rev}")

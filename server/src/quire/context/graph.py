"""Which cell depends on which, and which cells are stale.

Two sources, in this order:
  1. what the kernel showed: after each run, the names that run created or rebound (exact);
  2. the code itself (`ast`): names a cell reads and names it binds at top level (for cells that never ran).

Limit: changing an object in place (`df["x"] = ...`, `items.append(...)`) binds no name, so it is not seen.
"""

import ast
from dataclasses import dataclass, field

from ..doc.model import Cell, Notebook


def _parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except SyntaxError:
        plain = "\n".join(
            "" if line.lstrip().startswith(("%", "!")) else line for line in source.splitlines()
        )  # IPython magics and shell lines are not Python
        try:
            return ast.parse(plain)
        except SyntaxError:
            return None


def names_used(source: str) -> set[str]:
    """Names the code reads."""
    tree = _parse(source)
    if tree is None:
        return set()
    return {
        node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }


def names_bound(source: str) -> set[str]:
    """Names the code binds at the top level of the cell: assignments, defs, classes and imports."""
    tree = _parse(source)
    if tree is None:
        return set()
    bound: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            bound.add(statement.name)
        elif isinstance(statement, ast.Import | ast.ImportFrom):
            bound.update((alias.asname or alias.name).split(".")[0] for alias in statement.names)
        else:
            bound.update(
                node.id
                for node in ast.walk(statement)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
            )
    return bound


@dataclass
class RunGraph:
    """Run history of one kernel: when each cell last ran and which run last bound each name."""

    _clock: int = 0
    _ran: dict[str, tuple[int, int]] = field(default_factory=dict)  # cell id -> (cell rev, run number)
    _bound: dict[str, tuple[str, int]] = field(default_factory=dict)  # name -> (cell id, run number)

    def record_run(self, cell_id: str, cell_rev: int, bound: list[str], removed: list[str]) -> None:
        self._clock += 1
        self._ran[cell_id] = (cell_rev, self._clock)
        for name in bound:
            self._bound[name] = (cell_id, self._clock)
        for name in removed:
            self._bound.pop(name, None)

    def forget(self) -> None:
        """After a kernel restart: nothing has run."""
        self._clock = 0
        self._ran.clear()
        self._bound.clear()

    def has_run(self, cell_id: str) -> bool:
        return cell_id in self._ran

    def binder_of(self, name: str) -> str | None:
        entry = self._bound.get(name)
        return None if entry is None else entry[0]

    def stale(self, nb: Notebook) -> list[str]:
        """Cells that ran, but whose code or inputs changed since: their output may no longer be true."""
        stale = []
        for cell in nb.cells:
            ran = self._ran.get(cell.id)
            if cell.kind != "code" or ran is None:
                continue
            rev, run_number = ran
            newer_input = any(
                (entry := self._bound.get(name)) is not None and entry[0] != cell.id and entry[1] > run_number
                for name in names_used(cell.source)
            )
            if cell.rev != rev or newer_input:
                stale.append(cell.id)
        return stale

    def providers_of(self, cells: list[Cell], cell_id: str) -> list[str]:
        """The cells that `cell_id` reads names from, in notebook order."""
        position = next(index for index, cell in enumerate(cells) if cell.id == cell_id)
        found: set[str] = set()
        for name in names_used(cells[position].source):
            binder = self.binder_of(name)
            if binder is None:  # never ran: fall back to the nearest earlier cell that binds the name
                binder = next(
                    (
                        cell.id
                        for cell in reversed(cells[:position])
                        if cell.kind == "code" and name in names_bound(cell.source)
                    ),
                    None,
                )
            if binder is not None and binder != cell_id:
                found.add(binder)
        return [cell.id for cell in cells if cell.id in found]

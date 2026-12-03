"""Notebook document model: the server's single source of truth for one open notebook.

A cell keeps two revision counters. `rev` moves when its source or kind changes; `out_rev` moves when
its outputs change. Stale-edit checks and the agent's "what have I already seen" ledger read them.
"""

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

CellKind = Literal["code", "markdown", "raw", "agent"]

QUIRE = "quire"  # namespace for Quire's own keys inside nbformat cell and notebook metadata


class UnknownCell(KeyError):
    def __init__(self, cell_id: str) -> None:
        super().__init__(cell_id)
        self.cell_id = cell_id

    def __str__(self) -> str:
        return f"no cell with id {self.cell_id!r}"


def new_cell_id() -> str:
    return uuid.uuid4().hex[:12]


class Cell(BaseModel):
    id: str = Field(default_factory=new_cell_id)
    kind: CellKind
    source: str = ""
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    execution_count: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    attachments: dict[str, Any] | None = None
    rev: int = 0
    out_rev: int = 0

    @property
    def flags(self) -> dict[str, Any]:
        """Quire's own per-cell settings (pinned, hidden, agent answer...). Read-only view."""
        return self.metadata.get(QUIRE, {})


class Notebook(BaseModel):
    cells: list[Cell] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    nbformat_minor: int = 5

    def index_of(self, cell_id: str) -> int:
        for index, cell in enumerate(self.cells):
            if cell.id == cell_id:
                return index
        raise UnknownCell(cell_id)

    def cell(self, cell_id: str) -> Cell:
        return self.cells[self.index_of(cell_id)]

    def has(self, cell_id: str) -> bool:
        return any(cell.id == cell_id for cell in self.cells)

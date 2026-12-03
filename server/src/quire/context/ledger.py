"""What Claude has already been told, so the next turn only sends what changed.

The ledger belongs to one Claude session. A new session (first turn, rotation, failed resume) starts
with an empty ledger, and the next packet is then a full one.
"""

from dataclasses import dataclass, field

from ..doc.model import Cell


@dataclass
class Delta:
    added: list[str] = field(default_factory=list)  # cell ids
    edited: list[str] = field(default_factory=list)
    ran: list[str] = field(default_factory=list)  # outputs changed, source did not
    deleted: list[str] = field(default_factory=list)
    reordered: bool = False
    new_variables: list[str] = field(default_factory=list)
    rebound_variables: list[str] = field(default_factory=list)
    removed_variables: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (
            self.added
            or self.edited
            or self.ran
            or self.deleted
            or self.reordered
            or self.new_variables
            or self.rebound_variables
            or self.removed_variables
        )


@dataclass
class Ledger:
    primed: bool = False  # False: Claude has seen nothing yet
    cells: dict[str, list[int]] = field(default_factory=dict)  # cell id -> [rev, out_rev] last shown
    variables: dict[str, str] = field(default_factory=dict)  # name -> fingerprint last shown

    def delta(self, visible: list[Cell], fingerprints: dict[str, str] | None) -> Delta:
        delta = Delta()
        for cell in visible:
            seen = self.cells.get(cell.id)
            if seen is None:
                delta.added.append(cell.id)
            elif seen[0] != cell.rev:
                delta.edited.append(cell.id)
            elif seen[1] != cell.out_rev:
                delta.ran.append(cell.id)
        now = [cell.id for cell in visible]
        delta.deleted = [cell_id for cell_id in self.cells if cell_id not in set(now)]
        kept = set(now) & set(self.cells)
        delta.reordered = [c for c in self.cells if c in kept] != [c for c in now if c in kept]
        if fingerprints is not None:
            delta.new_variables = sorted(name for name in fingerprints if name not in self.variables)
            delta.rebound_variables = sorted(
                name
                for name in fingerprints
                if name in self.variables and fingerprints[name] != self.variables[name]
            )
            delta.removed_variables = sorted(name for name in self.variables if name not in fingerprints)
        return delta

    def absorb(self, visible: list[Cell], fingerprints: dict[str, str] | None) -> None:
        """Records that Claude has now been shown this state."""
        self.primed = True
        self.cells = {cell.id: [cell.rev, cell.out_rev] for cell in visible}
        if fingerprints is not None:
            self.variables = dict(fingerprints)

    def reset(self) -> None:
        self.primed = False
        self.cells = {}
        self.variables = {}

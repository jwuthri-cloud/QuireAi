"""Builds the context packet: what Claude is told about the notebook in front of each prompt.

The packet is a summary under a fixed token budget, not the notebook. Details come through tools.
The first packet of a Claude session is `full` (every cell on one line, the variable table). Later
packets are `delta`: only what changed since the last one, read from the session's ledger.

`build` is pure: the caller gathers everything that needs the kernel first.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

from ..doc.model import Cell
from ..protocol import ContextSection, Variable
from .graph import RunGraph
from .inventory import cell_block, cell_line
from .ledger import Delta, Ledger
from .tokens import clip, estimate
from .variables import variable_line

BUDGET = 6000  # tokens for the whole packet
WIDTHS = (100, 60, 30)  # source characters shown per cell line; narrower when the notebook is long
FULL_CELL_LINES = 40  # an added or edited cell up to this long is shown in full in a delta
ABOVE_CELL_TOKENS = 500  # each cell of an `@above` mention is cut to this: one long cell cannot take it all
MENTION = re.compile(r"(?<![\w@])@(\d+|above)\b|(?<![\w$])\$([A-Za-z_]\w*)")

Mode = Literal["full", "delta"]


@dataclass(frozen=True)
class Mentions:
    cells: list[int]  # `@3`: 1-based positions
    variables: list[str]  # `$df`
    above: bool  # `@above`: every cell above the asking cell


@dataclass
class PacketInput:
    name: str  # the notebook's file name
    cells: list[Cell]
    asking: str | None  # id of the agent cell that asks; None for the side panel
    prompt: str
    kernel: str  # for example "idle (.venv)" or "not started"
    variables: list[Variable] | None  # None: the kernel is not running
    fingerprints: dict[str, str] | None
    graph: RunGraph
    stale: set[str] = field(default_factory=set)
    running: str | None = None
    inspected: dict[str, str] = field(default_factory=dict)  # `$name` mentions -> detail text
    arm: str | None = None  # the packet is for an arm, named like this: `cells` is that arm's view


def mentions(prompt: str) -> Mentions:
    """What a prompt names with `@3`, `@above` and `$df`, in order, without repeats."""
    cells: list[int] = []
    variables: list[str] = []
    above = False
    for match in MENTION.finditer(prompt):
        cell, variable = match.groups()
        if cell == "above":
            above = True
        elif cell is not None:
            if int(cell) not in cells:
                cells.append(int(cell))
        elif variable not in variables:
            variables.append(variable)
    return Mentions(cells, variables, above)


def build(
    inputs: PacketInput, ledger: Ledger, budget: int = BUDGET
) -> tuple[str, list[ContextSection], Mode]:
    """Returns the packet text, its sections (for the context inspector) and its mode. Updates the ledger."""
    numbered = list(enumerate(inputs.cells, start=1))
    visible = [(n, cell) for n, cell in numbered if not cell.flags.get("hidden") or cell.id == inputs.asking]
    shown = [cell for _, cell in visible]
    mode: Mode = "delta" if ledger.primed else "full"
    sections = [_notes(inputs, len(inputs.cells) - len(visible), mode)]
    if mode == "full":
        sections.append(_cells(inputs, visible, int(budget * 0.5)))
        sections.append(_variables(inputs, int(budget * 0.15)))
    else:
        sections.append(_delta(inputs, visible, ledger.delta(shown, inputs.fingerprints), int(budget * 0.5)))
    mentioned = _mentions(inputs, int(budget * 0.3))
    if mentioned is not None:
        sections.append(mentioned)
    ledger.absorb(shown, inputs.fingerprints)
    body = "\n\n".join(f"## {section.title}\n{section.text}" for section in sections)
    return f'<notebook-context mode="{mode}">\n{body}\n</notebook-context>', sections, mode


def _section(key: str, title: str, text: str) -> ContextSection:
    return ContextSection(key=key, title=title, tokens=estimate(text), text=text)


def _line(inputs: PacketInput, position: int, cell: Cell, width: int) -> str:
    return cell_line(
        position,
        cell,
        width=width,
        asking=cell.id == inputs.asking,
        stale=cell.id in inputs.stale,
        running=cell.id == inputs.running,
    )


def _notes(inputs: PacketInput, hidden: int, mode: Mode) -> ContextSection:
    lines = [f"{inputs.name}: {len(inputs.cells)} cells. Kernel: {inputs.kernel}."]
    if hidden:
        lines.append(f"{hidden} cells are hidden from you by the user and are not listed.")
    asking = next((n for n, cell in enumerate(inputs.cells, start=1) if cell.id == inputs.asking), None)
    if asking is not None:
        lines.append(f"You are asked from agent cell #{asking} ({inputs.asking}), marked >> in lists.")
    elif inputs.arm is not None:
        lines.append(
            f"You are arm {inputs.arm}. The list is the notebook above your block, then your own cells. "
            "The variables are your arm's own copy."
        )
    else:
        lines.append("You are asked from the side panel, not from a cell.")
    if mode == "delta":
        lines.append("This lists only what changed since your last turn. The rest is as you saw it before.")
    lines.append("Not tracked: objects changed in place (df['x'] = ..., list.append). Inspect when in doubt.")
    return _section("notes", "Notebook", "\n".join(lines))


def _cells(inputs: PacketInput, visible: list[tuple[int, Cell]], budget: int) -> ContextSection:
    lines: list[str] = []
    for width in WIDTHS:
        lines = [_line(inputs, position, cell, width) for position, cell in visible]
        if estimate("\n".join(lines)) <= budget * 0.75:
            break
    else:
        lines = _nearest(inputs, visible, lines, int(budget * 0.75))
    text = "\n".join(lines) or "(the notebook has no cells)"
    for position, cell in visible:
        if not cell.flags.get("pinned"):
            continue
        block = "Pinned by the user, in full:\n" + cell_block(position, cell, output_tokens=300)
        if estimate(text) + estimate(block) <= budget:
            text += "\n\n" + block
        else:
            text += f"\n\nPinned cell #{position} does not fit here: call read_cell('{cell.id}')."
    return _section("cells", "Cells", text)


def _nearest(
    inputs: PacketInput, visible: list[tuple[int, Cell]], lines: list[str], budget: int
) -> list[str]:
    """Too many cells for the budget: keeps the lines nearest the asking cell (or the end) and marks gaps."""
    anchor = next((i for i, (_, cell) in enumerate(visible) if cell.id == inputs.asking), len(visible) - 1)
    kept: set[int] = set()
    used = 0
    for index in sorted(range(len(lines)), key=lambda i: abs(i - anchor)):
        used += estimate(lines[index]) + 1
        if used > budget:
            break
        kept.add(index)
    result: list[str] = []
    gap = 0
    for index, line in enumerate(lines):
        if index in kept:
            if gap:
                result.append(f"... {gap} cells not listed here: call list_cells ...")
                gap = 0
            result.append(line)
        else:
            gap += 1
    if gap:
        result.append(f"... {gap} cells not listed here: call list_cells ...")
    return result


def _variables(inputs: PacketInput, budget: int) -> ContextSection:
    if inputs.variables is None:
        text = "The kernel is not running, so there are no variables."
    elif not inputs.variables:
        text = "No variables yet."
    else:
        positions = {cell.id: n for n, cell in enumerate(inputs.cells, start=1)}
        lines = [variable_line(variable, positions.get(variable.cell or "")) for variable in inputs.variables]
        text = clip("\n".join(lines), budget, "list_variables returns all of them.")
    return _section("variables", "Variables", text)


def _delta(inputs: PacketInput, visible: list[tuple[int, Cell]], delta: Delta, budget: int) -> ContextSection:
    if delta.empty:
        return _section("delta", "Changes since your last turn", "Nothing changed in the notebook.")
    by_id = {cell.id: (position, cell) for position, cell in visible}
    lines: list[str] = []
    for label, cell_ids in (("added", delta.added), ("edited", delta.edited)):
        for cell_id in cell_ids:
            position, cell = by_id[cell_id]
            if len(cell.source.splitlines()) <= FULL_CELL_LINES:
                lines.append(f"{label}:\n{cell_block(position, cell, output_tokens=200)}")
            else:
                lines.append(f"{label} (long, call read_cell): {_line(inputs, position, cell, WIDTHS[0])}")
    lines += [f"ran: {_line(inputs, *by_id[cell_id], WIDTHS[0])}" for cell_id in delta.ran]
    lines += [f"deleted: cell {cell_id}" for cell_id in delta.deleted]
    if delta.reordered:
        lines.append("Cells were reordered: call list_cells for the new order.")
    for label, names in (
        ("new variables", delta.new_variables),
        ("rebound variables", delta.rebound_variables),
        ("removed variables", delta.removed_variables),
    ):
        if names:
            lines.append(f"{label}: {', '.join(names)}")
    text = clip("\n".join(lines), budget, "list_cells and read_cell return the current state.")
    return _section("delta", "Changes since your last turn", text)


def _mentions(inputs: PacketInput, budget: int) -> ContextSection | None:
    named = mentions(inputs.prompt)
    single = len(named.cells) + len(named.variables)
    if not single and not named.above:
        return None
    blocks: list[str] = []
    numbers = {cell.id: n for n, cell in enumerate(inputs.cells, start=1)}
    # `@above` takes what the single mentions leave, and they leave it at least half.
    share = max(200, (budget // 2 if named.above else budget) // max(single, 1))
    for position in named.cells:
        if not 1 <= position <= len(inputs.cells):
            blocks.append(f"@{position}: there is no cell #{position}.")
            continue
        cell = inputs.cells[position - 1]
        block = cell_block(position, cell, output_tokens=share // 2)
        providers = inputs.graph.providers_of(inputs.cells, cell.id) if cell.kind == "code" else []
        if providers:
            block += "\nreads names bound in: " + ", ".join(f"#{numbers[cell_id]}" for cell_id in providers)
        blocks.append(clip(block, share, f"read_cell('{cell.id}') returns all of it."))
    for name in named.variables:
        detail = inputs.inspected.get(name, f"there is no variable named {name!r} in the kernel.")
        blocks.append(clip(f"${name}: {detail}", share, f"inspect_variable('{name}') returns more."))
    if named.above:
        used = sum(estimate(block) + 1 for block in blocks)
        above = _above(inputs, set(named.cells), budget - used)
        if above is not None:
            blocks.append(above)
    return _section("mentions", "Mentioned in the prompt", "\n\n".join(blocks))


def _above(inputs: PacketInput, shown: set[int], budget: int) -> str | None:
    """`@above`: the cells above the asking cell, in full. From the side panel: every cell.

    Leaves out hidden cells and the positions in `shown` (already in this section). When they do not
    all fit, keeps the ones nearest the asking cell and says which ones are missing.
    """
    asking = next((n for n, cell in enumerate(inputs.cells, start=1) if cell.id == inputs.asking), None)
    where = "in the notebook" if asking is None else f"above cell #{asking}"
    before = inputs.cells if asking is None else inputs.cells[: asking - 1]
    readable = [(n, cell) for n, cell in enumerate(before, start=1) if not cell.flags.get("hidden")]
    if not readable:
        return f"@above: there are no cells {where}."
    above = [(n, cell) for n, cell in readable if n not in shown]
    if not above:
        return None
    count = f"{len(above)} other" if len(above) < len(readable) else str(len(above))
    count += " cell" if len(above) == 1 else " cells"

    def head(kept: int) -> str:
        if kept == len(above):
            return f"@above: {count} {where}, all in full."
        first, last = above[0][0], above[len(above) - kept - 1][0]
        return (
            f"@above: {count} {where}; only the last {kept} fit here in full. "
            f"Cells #{first} to #{last} are left out: read_cell returns each."
        )

    blocks: list[str] = []
    for position, cell in reversed(above):
        block = clip(
            cell_block(position, cell, output_tokens=ABOVE_CELL_TOKENS // 2),
            ABOVE_CELL_TOKENS,
            f"read_cell('{cell.id}') returns all of it.",
        )
        if estimate("\n\n".join([head(len(blocks) + 1), block, *blocks])) > budget:
            break
        blocks.insert(0, block)
    return "\n\n".join([head(len(blocks)), *blocks])

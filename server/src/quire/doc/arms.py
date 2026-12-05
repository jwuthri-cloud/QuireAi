"""Arms: several approaches to one request, side by side in one block of the notebook.

nbformat has no nested cells, so a block is a run of ordinary cells in the flat list:

    header    a markdown cell, flags["arms"] = Block: the goal and one entry per arm
    members   the cells of the arms, arm after arm, flags["arm"] = {"group": block id, "id": arm id}

The header's source is a readable summary, so the file reads well in any notebook program.

The rest of Quire never looks at the flat list directly. It looks at a VIEW, which is a plain list of
cells, and positions (`#3`, `@3`) are 1-based indexes in a view:

    main view   every cell that is not a member: a block counts as one cell, its header
    arm view    the main cells above the block, then the cells of that one arm

An arm's cells are therefore numbered as they will be once that arm is kept.
"""

from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from .model import QUIRE, Cell, Notebook
from .ops import CellDelete, CellMeta, Op, OpError

ARMS = "arms"  # flag of a header cell
ARM = "arm"  # flag of a member cell
MIN_ARMS, MAX_ARMS = 2, 4

ArmStatus = Literal["running", "done", "error", "stopped"]


class Arm(BaseModel):
    id: str  # "a", "b", ...: unique in its block
    title: str
    instruction: str
    status: ArmStatus = "running"
    verdict: str = ""  # Claude's last words in this arm: what it did and found
    leaked: list[str] = Field(default_factory=list)  # notebook variables it changed in place


class Block(BaseModel):
    id: str
    goal: str
    origin: str | None = None  # the agent cell that asked for the arms
    arms: list[Arm]

    def arm(self, arm_id: str) -> Arm:
        return next(arm for arm in self.arms if arm.id == arm_id)


def key(group: str, arm: str) -> str:
    """The name of an arm's variables in the kernel."""
    return f"{group}/{arm}"


def block_of(cell: Cell) -> Block | None:
    """The block a header cell describes; None for any other cell."""
    data = cell.flags.get(ARMS)
    if data is None:
        return None
    try:
        return Block.model_validate(data)
    except ValidationError:
        return None


def member_of(cell: Cell) -> tuple[str, str] | None:
    """(block id, arm id) of a member cell; None for any other cell."""
    tag = cell.flags.get(ARM)
    if isinstance(tag, dict) and isinstance(tag.get("group"), str) and isinstance(tag.get("id"), str):
        return tag["group"], tag["id"]
    return None


def key_of(cell: Cell) -> str | None:
    member = member_of(cell)
    return None if member is None else key(*member)


def tag(group: str, arm: str) -> dict[str, str]:
    return {"group": group, "id": arm}


# ---------------------------------------------------------------- views


def main_view(cells: list[Cell]) -> list[Cell]:
    return [cell for cell in cells if member_of(cell) is None]


def arm_view(cells: list[Cell], group: str, arm: str) -> list[Cell]:
    header = header_index(cells, group)
    return [*main_view(cells[:header]), *(cell for cell in cells if member_of(cell) == (group, arm))]


def header_index(cells: list[Cell], group: str) -> int:
    for index, cell in enumerate(cells):
        block = block_of(cell)
        if block is not None and block.id == group:
            return index
    raise OpError(f"there is no arms block {group!r}")


def blocks(cells: list[Cell]) -> list[tuple[Cell, Block]]:
    """Every block of the notebook, with its header cell."""
    found = ((cell, block_of(cell)) for cell in cells)
    return [(cell, block) for cell, block in found if block is not None]


def segment(cells: list[Cell], group: str, arm: str) -> tuple[int, int]:
    """[start, end) in the flat list: where the cells of one arm are, or where its first cell goes."""
    header = header_index(cells, group)
    block = block_of(cells[header])
    assert block is not None
    order = [entry.id for entry in block.arms]
    rank = order.index(arm)
    start = end = header + 1
    for cell in cells[header + 1 :]:
        member = member_of(cell)
        if member is None or member[0] != group:
            break
        if order.index(member[1]) < rank:
            start += 1
        if order.index(member[1]) <= rank:
            end += 1
    return start, end


def end_of(cells: list[Cell], index: int) -> int:
    """The index of the last cell of the block whose header is at `index`; `index` for any other cell."""
    block = block_of(cells[index])
    if block is None:
        return index
    last = index
    while last + 1 < len(cells) and (member_of(cells[last + 1]) or ("",))[0] == block.id:
        last += 1
    return last


def outside(cells: list[Cell], index: int) -> int:
    """The first insert position at or after `index` that is not inside a block."""
    while index < len(cells) and member_of(cells[index]) is not None:
        index += 1
    return index


# ---------------------------------------------------------------- shape


def check(nb: Notebook) -> None:
    """Raises OpError unless every block is whole: a header, then its members, arm after arm."""
    seen: set[str] = set()
    order: list[str] = []
    group: str | None = None  # the block the walk is inside
    rank = 0
    for cell in nb.cells:
        block, member = block_of(cell), member_of(cell)
        if ARMS in cell.flags and (block is None or member is not None or not _well_formed(cell, block)):
            raise OpError(f"cell {cell.id!r} is not a valid header of a block of arms")
        if member is not None and cell.kind == "agent":
            raise OpError("A question for Claude cannot be inside an arm.")
        if block is not None:
            if block.id in seen:
                raise OpError(f"arms block {block.id!r} has two headers")
            seen.add(block.id)
            group, order, rank = block.id, [arm.id for arm in block.arms], 0
        elif member is not None:
            if member[0] != group or member[1] not in order or order.index(member[1]) < rank:
                raise OpError(f"cell {cell.id!r} belongs to an arm: it must stay with that arm's cells")
            rank = order.index(member[1])
        else:
            group = None


def _well_formed(cell: Cell, block: Block) -> bool:
    ids = [arm.id for arm in block.arms]
    return cell.kind == "markdown" and MIN_ARMS <= len(ids) <= MAX_ARMS and len(set(ids)) == len(ids)


def repair(nb: Notebook) -> None:
    """Makes a notebook read from disk pass `check`: another program may have moved or removed cells.

    A header that cannot be read becomes a plain cell, a member without its block becomes a plain cell,
    and the members of a block are gathered behind its header, arm after arm. No arm is working in a
    notebook that was just read: one that the file calls running was cut short.
    """
    for cell in nb.cells:
        block = block_of(cell)
        if ARMS in cell.flags and (block is None or not _well_formed(cell, block)):
            _unflag(cell, ARMS)
        elif block is not None and any(arm.status == "running" for arm in block.arms):
            for arm in block.arms:
                arm.status = "stopped" if arm.status == "running" else arm.status
            cell.metadata[QUIRE] = {**cell.flags, ARMS: block.model_dump()}
            cell.source = render(block)
    headers = {block.id: [arm.id for arm in block.arms] for _, block in blocks(nb.cells)}
    held: dict[str, list[Cell]] = {group: [] for group in headers}
    rest: list[Cell] = []
    for cell in nb.cells:
        member = member_of(cell)
        fits = member is not None and block_of(cell) is None and cell.kind != "agent"
        if member is not None and fits and member[1] in headers.get(member[0], []):
            held[member[0]].append(cell)
            continue
        if ARM in cell.flags:
            _unflag(cell, ARM)
        rest.append(cell)
    cells: list[Cell] = []
    for cell in rest:
        cells.append(cell)
        block = block_of(cell)
        if block is not None:
            order = headers[block.id]
            cells += sorted(held[block.id], key=lambda held_cell: order.index(held_cell.flags[ARM]["id"]))
    nb.cells = cells


def _unflag(cell: Cell, flag: str) -> None:
    flags = {name: value for name, value in cell.flags.items() if name != flag}
    if flags:
        cell.metadata[QUIRE] = flags
    else:
        cell.metadata.pop(QUIRE, None)


# ---------------------------------------------------------------- the header's text and the two decisions


def render(block: Block) -> str:
    """The header's source: what a reader of the plain .ipynb, and Claude in the main chat, see of a block."""
    parts = [f"**✦ Arms** — {block.goal}"]
    for arm in block.arms:
        state = f" ({arm.status})" if arm.instruction else ""  # an arm made by hand has no agent's state
        parts.append(f"**{arm.id.upper()} · {arm.title}**{state}")
        if arm.verdict.strip():
            parts.append(arm.verdict.strip())
        if arm.leaked:
            parts.append(f"Changed in place in the main notebook: {', '.join(arm.leaked)}")
    return "\n\n".join(parts) + "\n"


def keep_ops(cells: list[Cell], group: str, arm: str) -> list[Op]:
    """Keeps one arm: its cells become plain cells where they are; the header and the other arms go."""
    ops: list[Op] = []
    for cell in _block_cells(cells, group):
        if member_of(cell) == (group, arm):
            ops.append(CellMeta(id=cell.id, patch={ARM: None}))
        else:
            ops.append(CellDelete(id=cell.id))
    return ops


def discard_ops(cells: list[Cell], group: str) -> list[Op]:
    return [CellDelete(id=cell.id) for cell in _block_cells(cells, group)]


def _block_cells(cells: list[Cell], group: str) -> list[Cell]:
    header = header_index(cells, group)
    return cells[header : end_of(cells, header) + 1]

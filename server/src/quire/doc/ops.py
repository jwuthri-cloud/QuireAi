"""Operations on a notebook. Every change to a document, from the UI, the agent or the kernel, is an op.

`apply` mutates the notebook and returns the ops that undo the change. Edit ops (`cell.*`) are
invertible. Output ops (`out.*`, and the count and the times of a run) are written by the kernel at
high volume and are not undoable, so they return no inverse; `out.set` exists to restore outputs when
an edit op dropped them.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from .model import QUIRE, Cell, CellKind, Notebook

# Where nbformat keeps the times of a code cell's last run: `metadata.execution`, by kernel message.
EXECUTION = "execution"
RUN_STARTED = "iopub.execute_input"
RUN_ENDED = "shell.execute_reply"


class OpError(ValueError):
    """The op does not fit the current document."""


class CellInsert(BaseModel):
    type: Literal["cell.insert"] = "cell.insert"
    index: int
    cell: Cell


class CellDelete(BaseModel):
    type: Literal["cell.delete"] = "cell.delete"
    id: str


class CellMove(BaseModel):
    type: Literal["cell.move"] = "cell.move"
    id: str
    index: int


class CellSource(BaseModel):
    type: Literal["cell.source"] = "cell.source"
    id: str
    source: str


class CellKindSet(BaseModel):
    type: Literal["cell.kind"] = "cell.kind"
    id: str
    kind: CellKind


class CellMeta(BaseModel):
    """Shallow merge into the cell's Quire settings. A value of None removes the key."""

    type: Literal["cell.meta"] = "cell.meta"
    id: str
    patch: dict[str, Any]


class CellExecCount(BaseModel):
    type: Literal["cell.exec_count"] = "cell.exec_count"
    id: str
    count: int | None


class CellTiming(BaseModel):
    """When the cell's last run started and ended, in UTC as ISO 8601. `ended` None: the run is going.
    Kept the way nbformat keeps it, in the cell's `metadata.execution`, so JupyterLab reads it too."""

    type: Literal["cell.timing"] = "cell.timing"
    id: str
    started: str
    ended: str | None = None


class OutClear(BaseModel):
    type: Literal["out.clear"] = "out.clear"
    id: str


class OutAppend(BaseModel):
    type: Literal["out.append"] = "out.append"
    id: str
    output: dict[str, Any]


class OutReplace(BaseModel):
    type: Literal["out.replace"] = "out.replace"
    id: str
    index: int
    output: dict[str, Any]


class OutStream(BaseModel):
    """Rewrites the tail of a stream output: keep the first `keep` characters, then append `text`.

    Plain appends use keep = current length. A carriage return rewrites from the start of the last line.
    """

    type: Literal["out.stream"] = "out.stream"
    id: str
    index: int
    keep: int
    text: str


class OutSet(BaseModel):
    type: Literal["out.set"] = "out.set"
    id: str
    outputs: list[dict[str, Any]]
    execution_count: int | None = None


Op = Annotated[
    CellInsert
    | CellDelete
    | CellMove
    | CellSource
    | CellKindSet
    | CellMeta
    | CellExecCount
    | CellTiming
    | OutClear
    | OutAppend
    | OutReplace
    | OutStream
    | OutSet,
    Field(discriminator="type"),
]
OP_ADAPTER: TypeAdapter[Op] = TypeAdapter(Op)


def touched_cell(op: Op) -> str:
    return op.cell.id if isinstance(op, CellInsert) else op.id


def _output_at(cell: Cell, index: int) -> dict[str, Any]:
    if not 0 <= index < len(cell.outputs):
        raise OpError(f"cell {cell.id!r} has no output at index {index}")
    return cell.outputs[index]


def apply(nb: Notebook, op: Op) -> list[Op]:
    """Applies one op in place. Returns the ops that undo it, in the order to apply them."""
    if isinstance(op, CellInsert):
        if nb.has(op.cell.id):
            raise OpError(f"cell id {op.cell.id!r} already exists")
        if not 0 <= op.index <= len(nb.cells):
            raise OpError(f"insert index {op.index} out of range")
        nb.cells.insert(op.index, op.cell.model_copy(deep=True))
        return [CellDelete(id=op.cell.id)]

    index = nb.index_of(op.id)
    cell = nb.cells[index]

    if isinstance(op, CellDelete):
        del nb.cells[index]
        return [CellInsert(index=index, cell=cell)]

    if isinstance(op, CellMove):
        if not 0 <= op.index < len(nb.cells):
            raise OpError(f"move index {op.index} out of range")
        nb.cells.insert(op.index, nb.cells.pop(index))
        return [CellMove(id=op.id, index=index)]

    if isinstance(op, CellSource):
        previous = cell.source
        cell.source = op.source
        cell.rev += 1
        return [CellSource(id=op.id, source=previous)]

    if isinstance(op, CellKindSet):
        inverse: list[Op] = [CellKindSet(id=op.id, kind=cell.kind)]
        if op.kind != "code" and (cell.outputs or cell.execution_count is not None):
            # Only code cells carry outputs in nbformat: drop them, and restore them on undo.
            inverse.append(OutSet(id=op.id, outputs=cell.outputs, execution_count=cell.execution_count))
            cell.outputs = []
            cell.execution_count = None
            cell.out_rev += 1
        cell.kind = op.kind
        cell.rev += 1
        return inverse

    if isinstance(op, CellMeta):
        flags = dict(cell.metadata.get(QUIRE, {}))
        previous = {key: flags.get(key) for key in op.patch}
        for key, value in op.patch.items():
            if value is None:
                flags.pop(key, None)
            else:
                flags[key] = value
        if flags:
            cell.metadata[QUIRE] = flags
        else:
            cell.metadata.pop(QUIRE, None)
        return [CellMeta(id=op.id, patch=previous)]

    # ---- output ops: not undoable ----
    if isinstance(op, CellExecCount):
        cell.execution_count = op.count
    elif isinstance(op, CellTiming):
        times = {RUN_STARTED: op.started}
        if op.ended is not None:
            times[RUN_ENDED] = op.ended
        cell.metadata[EXECUTION] = times  # the whole entry: times of an earlier run say nothing now
    elif isinstance(op, OutClear):
        cell.outputs = []
    elif isinstance(op, OutAppend):
        cell.outputs.append(op.output)
    elif isinstance(op, OutReplace):
        _output_at(cell, op.index)
        cell.outputs[op.index] = op.output
    elif isinstance(op, OutStream):
        output = _output_at(cell, op.index)
        if output.get("output_type") != "stream":
            raise OpError(f"output {op.index} of cell {cell.id!r} is not a stream")
        if not 0 <= op.keep <= len(output["text"]):
            raise OpError(f"stream keep {op.keep} out of range")
        output["text"] = output["text"][: op.keep] + op.text
    elif isinstance(op, OutSet):
        cell.outputs = [dict(output) for output in op.outputs]
        cell.execution_count = op.execution_count
    cell.out_rev += 1
    return []

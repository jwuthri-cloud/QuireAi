"""The notebook tools Claude can call. Plain async methods, wrapped for the Agent SDK at the bottom.

Every result is text cut to a token limit, with a note that says what was cut and which call returns
more. A result's first line is a one-line summary: the UI shows it in the tool trace.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..context.inventory import cell_block, cell_line, images_of, output_text
from ..context.tokens import clip
from ..context.variables import format_detail, variable_line
from ..doc.checkpoint import TurnCheckpoint
from ..doc.model import Cell, UnknownCell
from ..doc.ops import OpError
from ..doc.store import Conflict
from ..kernel.executor import RunResult
from ..kernel.interpreter import KernelUnavailable
from ..kernel.session import EvaluationError, KernelBusy, KernelDied
from ..protocol import KernelEffects, Variable

if TYPE_CHECKING:
    from ..hub import Room

SERVER = "nb"
TOOL_TOKENS = 2500  # size limit of one tool result
MAX_IMAGES = 3
RUN_TIMEOUT = 120.0

Kind = Literal["read", "write", "execute"]


class ToolError(Exception):
    """The call cannot be done. The message is written for Claude."""


@dataclass
class ToolResult:
    text: str
    images: list[tuple[str, str]] = field(default_factory=list)  # (mime type, base64)
    error: bool = False
    cell: str | None = None  # the cell this call read or changed


@dataclass(frozen=True)
class Spec:
    name: str
    kind: Kind
    description: str
    properties: dict[str, dict[str, Any]]
    required: tuple[str, ...] = ()

    @property
    def schema(self) -> dict[str, Any]:
        return {"type": "object", "properties": self.properties, "required": list(self.required)}


_CELL = {"type": "string", "description": "Cell id (preferred) or position such as '3'."}

SPECS = [
    Spec("list_cells", "read", "List every cell: position, id, kind, run state, first line, output.", {}),
    Spec(
        "read_cell",
        "read",
        "Read one cell in full: its source and its text output.",
        {"cell": _CELL},
        ("cell",),
    ),
    Spec(
        "read_output",
        "read",
        "Read the output of a cell: all text, and its plots and images so you can look at them.",
        {"cell": _CELL},
        ("cell",),
    ),
    Spec("list_variables", "read", "List the kernel's variables: name, type, shape, short summary.", {}),
    Spec(
        "inspect_variable",
        "read",
        "Look inside one kernel variable: DataFrame schema and first rows, array statistics, function "
        "source, dict keys. Works while a cell is running.",
        {
            "name": {"type": "string", "description": "Variable name."},
            "rows": {"type": "integer", "description": "Sample rows or items to show (default 5)."},
        },
        ("name",),
    ),
    Spec(
        "insert_cell",
        "write",
        "Insert a new cell. The user sees it as a proposal to keep or undo. It is not run.",
        {
            "source": {"type": "string", "description": "The cell's full text."},
            "kind": {"type": "string", "enum": ["code", "markdown"], "description": "Default: code."},
            "after": {
                "type": "string",
                "description": "Cell id or position to insert after, or 'top'. Default: after the cell "
                "you were asked from, or at the end when asked from the side panel.",
            },
        },
        ("source",),
    ),
    Spec(
        "edit_cell",
        "write",
        "Replace the source of a cell. The user sees a diff and can keep or undo it.",
        {"cell": _CELL, "source": {"type": "string", "description": "The cell's new full text."}},
        ("cell", "source"),
    ),
    Spec("delete_cell", "write", "Delete a cell. The user can undo it.", {"cell": _CELL}, ("cell",)),
    Spec(
        "move_cell",
        "write",
        "Move a cell to just after another cell, or to the top.",
        {"cell": _CELL, "after": {"type": "string", "description": "Cell id or position, or 'top'."}},
        ("cell", "after"),
    ),
    Spec(
        "run_cell",
        "execute",
        "Run a code cell in the user's kernel and return its output. Changes kernel state; cannot be "
        "undone. The user may be asked to approve.",
        {"cell": _CELL},
        ("cell",),
    ),
    Spec(
        "run_scratch",
        "execute",
        "Run Python against a copy of the kernel namespace and return the output. Creates no cell and "
        "binds no names in the notebook. The user may be asked to approve.",
        {"code": {"type": "string", "description": "Python code. A trailing expression is displayed."}},
        ("code",),
    ),
]
KINDS: dict[str, Kind] = {spec.name: spec.kind for spec in SPECS}


class NotebookTools:
    def __init__(self, room: "Room") -> None:
        self.room = room
        self.asking: str | None = None  # the agent cell of the current turn
        self.checkpoint: TurnCheckpoint | None = None
        self.effects = KernelEffects()

    def begin(self, asking: str | None, checkpoint: TurnCheckpoint) -> None:
        self.asking, self.checkpoint, self.effects = asking, checkpoint, KernelEffects()

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        try:
            return await getattr(self, name)(**args)
        except (ToolError, Conflict, OpError, UnknownCell, KernelUnavailable) as error:
            return ToolResult(str(error), error=True)
        except TypeError as error:  # wrong or missing arguments
            return ToolResult(f"Bad arguments for {name}: {error}", error=True)

    # ---- helpers ----
    @property
    def _cells(self) -> list[Cell]:
        return self.room.store.nb.cells

    def find(self, ref: str | int) -> tuple[int, Cell]:
        """(position, cell) for a cell id or a position such as 3, '3' or '#3'."""
        text = str(ref).strip()
        for position, cell in enumerate(self._cells, start=1):
            if cell.id == text:
                return position, cell
        number = text.removeprefix("#")
        if number.isdigit() and 1 <= int(number) <= len(self._cells):
            return int(number), self._cells[int(number) - 1]
        raise ToolError(f"There is no cell {text!r}. Call list_cells for the current ids.")

    def _readable(self, ref: str | int) -> tuple[int, Cell]:
        position, cell = self.find(ref)
        if cell.flags.get("hidden") and cell.id != self.asking:
            raise ToolError(f"Cell #{position} is hidden from you by the user.")
        return position, cell

    def _index_after(self, after: str | None) -> int:
        if after is None:
            return self.find(self.asking)[0] if self.asking else len(self._cells)
        return 0 if after.strip().lower() == "top" else self.find(after)[0]

    def _edits(self) -> TurnCheckpoint:
        if self.checkpoint is None:
            raise ToolError("No turn is running.")
        return self.checkpoint

    def _line(self, position: int, cell: Cell) -> str:
        room = self.room
        return cell_line(
            position,
            cell,
            width=100,
            asking=cell.id == self.asking,
            stale=cell.id in room.graph.stale(room.store.nb),
            running=room.executor is not None and room.executor.running == cell.id,
        )

    def _outputs(self, head: str, outputs: list[dict[str, Any]], more: str, cell: str | None) -> ToolResult:
        holder = Cell(kind="code", outputs=outputs)
        text = "\n".join(output_text(output) for output in outputs).rstrip() or "(no output)"
        return ToolResult(
            f"{head}\n{clip(text, TOOL_TOKENS, more)}", images=images_of(holder)[:MAX_IMAGES], cell=cell
        )

    def _record(self, result: RunResult) -> str:
        changes = result.changes
        self.effects.new = sorted({*self.effects.new, *changes.new})
        self.effects.rebound = sorted({*self.effects.rebound, *changes.rebound})
        parts = [f"new: {', '.join(changes.new)}" if changes.new else ""]
        parts.append(f"rebound: {', '.join(changes.rebound)}" if changes.rebound else "")
        return "; ".join(part for part in parts if part)

    # ---- read ----
    async def list_cells(self) -> ToolResult:
        lines = [
            self._line(position, cell)
            for position, cell in enumerate(self._cells, start=1)
            if not cell.flags.get("hidden") or cell.id == self.asking
        ]
        hidden = len(self._cells) - len(lines)
        head = f"{len(self._cells)} cells" + (f" ({hidden} hidden from you)" if hidden else "")
        body = clip("\n".join(lines), TOOL_TOKENS, "read_cell returns one cell in full.")
        return ToolResult(f"{head}\n{body}")

    async def read_cell(self, cell: str) -> ToolResult:
        position, found = self._readable(cell)
        block = cell_block(position, found, output_tokens=800)
        text = clip(block, TOOL_TOKENS, f"read_output('{found.id}') returns the whole output.")
        return ToolResult(text, cell=found.id)

    async def read_output(self, cell: str) -> ToolResult:
        position, found = self._readable(cell)
        if not found.outputs:
            return ToolResult(f"Cell #{position} has no output.", cell=found.id)
        head = f"Output of cell #{position} ({len(found.outputs)} parts)"
        return self._outputs(head, found.outputs, "Narrow what the cell prints to see the rest.", found.id)

    async def list_variables(self) -> ToolResult:
        listed = await self._helper("variables()")
        if not listed["variables"]:
            return ToolResult("No variables yet.")
        provenance = self.room.executor.provenance if self.room.executor else {}
        positions = {cell.id: position for position, cell in enumerate(self._cells, start=1)}
        lines = [
            variable_line(
                Variable(
                    name=v["name"], kind=v["kind"], type=v["type"], shape=v["shape"], summary=v["summary"]
                ),
                positions.get(provenance.get(v["name"], "")),
            )
            for v in listed["variables"]
        ]
        head = f"{len(lines)} variables. Imported modules: {', '.join(listed['modules']) or 'none'}"
        body = clip("\n".join(lines), TOOL_TOKENS, "inspect_variable returns one in detail.")
        return ToolResult(f"{head}\n{body}")

    async def inspect_variable(self, name: str, rows: int = 5) -> ToolResult:
        detail = await self._helper(f"inspect({name!r}, rows={max(1, min(int(rows), 50))})")
        text = clip(
            format_detail(detail), TOOL_TOKENS, "Ask for fewer rows, or select columns with run_scratch."
        )
        return ToolResult(text, error="error" in detail)

    async def _helper(self, call: str) -> Any:
        session = self.room.session
        if session is None or session.state in ("dead", "starting"):
            raise ToolError("The kernel is not running, so there are no variables. Run a cell first.")
        try:
            return await session.helper(call)
        except KernelBusy:
            raise ToolError("The kernel is busy and cannot answer right now. Try again shortly.") from None
        except (KernelDied, EvaluationError) as error:
            raise ToolError(f"The kernel could not answer: {error}") from None

    # ---- write ----
    async def insert_cell(self, source: str, kind: str = "code", after: str | None = None) -> ToolResult:
        if kind not in ("code", "markdown"):
            raise ToolError("kind must be 'code' or 'markdown'.")
        index = self._index_after(after)
        cell = self._edits().insert(index, "markdown" if kind == "markdown" else "code", source)
        text = f"Inserted {kind} cell #{index + 1} (id {cell.id}) as a proposal. It has not run."
        return ToolResult(text, cell=cell.id)

    async def edit_cell(self, cell: str, source: str) -> ToolResult:
        position, found = self._readable(cell)
        if found.kind == "agent":
            raise ToolError("Agent cells hold the user's prompts. Edit code and markdown cells only.")
        self._edits().edit(found.id, source)
        note = " Its old output is still shown until the cell runs again." if found.outputs else ""
        return ToolResult(
            f"Edited cell #{position} (id {found.id}). The user sees the diff.{note}", cell=found.id
        )

    async def delete_cell(self, cell: str) -> ToolResult:
        position, found = self._readable(cell)
        if found.id == self.asking:
            raise ToolError("That is the cell you were asked from. It cannot delete itself.")
        self._edits().delete(found.id)
        return ToolResult(f"Deleted cell #{position} (id {found.id}). The user can undo this.")

    async def move_cell(self, cell: str, after: str) -> ToolResult:
        position, found = self._readable(cell)
        target = self._index_after(after)
        index = target - 1 if target >= position else target  # the cell leaves its old place first
        self._edits().move(found.id, index)
        return ToolResult(f"Moved cell {found.id} from #{position} to #{index + 1}.", cell=found.id)

    # ---- execute ----
    async def run_cell(self, cell: str) -> ToolResult:
        position, found = self._readable(cell)
        if found.kind != "code":
            raise ToolError(f"Cell #{position} is a {found.kind} cell. Only code cells run.")
        futures = await self.room.run_cells([found.id])
        if not futures:
            reason = self.room.runtime().kernel.error or "the kernel could not start"
            raise ToolError(f"Could not run the cell: {reason}")
        self.effects.ran.append(found.id)
        try:
            result = await asyncio.wait_for(asyncio.shield(futures[0]), RUN_TIMEOUT)
        except TimeoutError:
            return ToolResult(
                f"Cell #{position} is still running after {RUN_TIMEOUT:.0f} s. "
                f"Call read_output('{found.id}') later to see its output.",
                cell=found.id,
            )
        if result.status == "aborted":
            return ToolResult(
                f"Cell #{position} did not run: the queue was stopped.", error=True, cell=found.id
            )
        changes = self._record(result)
        outcome = (
            "ran" if result.status == "ok" else f"failed with {(result.error or {}).get('ename', 'an error')}"
        )
        head = f"Cell #{position} {outcome} in {result.seconds:.1f} s." + (f" {changes}." if changes else "")
        outputs = self.room.store.nb.cell(found.id).outputs if self.room.store.nb.has(found.id) else []
        return self._outputs(head, outputs, f"read_output('{found.id}') returns it again.", found.id)

    async def run_scratch(self, code: str) -> ToolResult:
        result = await self.room.run_scratch(code)
        self.effects.scratch += 1
        changes = self._record(result)
        outcome = (
            "ran" if result.status == "ok" else f"failed with {(result.error or {}).get('ename', 'an error')}"
        )
        head = f"Scratch code {outcome} in {result.seconds:.1f} s." + (f" {changes}." if changes else "")
        return self._outputs(head, result.outputs, "Print less to see the rest.", None)


def sdk_server(call: Callable[[str, dict[str, Any]], Awaitable[ToolResult]]) -> McpSdkServerConfig:
    """The tools as an in-process MCP server. Claude sees them as `mcp__nb__<name>`."""

    def wrap(spec: Spec) -> Any:
        @tool(spec.name, spec.description, spec.schema)
        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            result = await call(spec.name, args)
            content: list[dict[str, Any]] = [{"type": "text", "text": result.text}]
            content += [{"type": "image", "data": data, "mimeType": mime} for mime, data in result.images]
            return {"content": content, "is_error": result.error}

        return handler

    return create_sdk_mcp_server(SERVER, tools=[wrap(spec) for spec in SPECS])

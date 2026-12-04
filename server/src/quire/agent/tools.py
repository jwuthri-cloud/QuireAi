"""The notebook tools Claude can call. Plain async methods, wrapped for the Agent SDK at the bottom.

Every result is text cut to a token limit, with a note that says what was cut and which call returns
more. A result's first line is a one-line summary: the UI shows it in the tool trace.

The tools of the main chat see the main view of the notebook. The tools of an arm (quire.doc.arms) see
the cells above its block and its own cells, change only its own cells, and use its own variables.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..context.inventory import cell_block, cell_line, images_of, output_text
from ..context.tokens import clip
from ..context.variables import format_detail, variable_line
from ..doc import arms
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
StartArms = Callable[[str, list[dict[str, str]], str | None], Awaitable[str]]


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
START_ARMS = Spec(
    "start_arms",
    "execute",
    "Try several approaches to one request side by side. Starts 2 to 4 arms: each arm is a separate "
    "Claude with its own tab in a new block of the notebook and its own copy of the kernel variables, "
    "so the arms cannot disturb the notebook or each other. The user compares them and keeps one. "
    "Returns at once: the arms work after your turn. Use it only when the user asks to try or compare "
    "several approaches. The user may be asked to approve.",
    {
        "goal": {"type": "string", "description": "What every arm tries to achieve, in one sentence."},
        "arms": {
            "type": "array",
            "minItems": arms.MIN_ARMS,
            "maxItems": arms.MAX_ARMS,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Two or three words that name the approach."},
                    "instruction": {
                        "type": "string",
                        "description": "What this arm does: its approach, and what to report so that the "
                        "arms can be compared. The arm sees the notebook, not this conversation.",
                    },
                },
                "required": ["title", "instruction"],
            },
        },
    },
    ("goal", "arms"),
)
ARM_SPECS = SPECS  # an arm has every tool except starting arms of its own
MAIN_SPECS = [*SPECS, START_ARMS]
KINDS: dict[str, Kind] = {spec.name: spec.kind for spec in MAIN_SPECS}


class NotebookTools:
    def __init__(
        self, room: "Room", *, arm: tuple[str, str] | None = None, start_arms: StartArms | None = None
    ) -> None:
        self.room = room
        self.arm = arm  # (block id, arm id): these are the tools of that arm. None: of the main chat
        self.space = None if arm is None else arms.key(*arm)  # the variables these tools use
        self.asking: str | None = None  # the agent cell of the current turn
        self.checkpoint: TurnCheckpoint | None = None
        self.effects = KernelEffects()
        self.leaked: set[str] = set()  # an arm's runs: notebook variables that changed in place
        self._start_arms = start_arms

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
    def cells(self) -> list[Cell]:
        """The cells these tools see, in order. Positions are 1-based indexes in this list."""
        every = self.room.store.nb.cells
        return arms.main_view(every) if self.arm is None else arms.arm_view(every, *self.arm)

    def find(self, ref: str | int) -> tuple[int, Cell]:
        """(position, cell) for a cell id or a position such as 3, '3' or '#3'."""
        text = str(ref).strip()
        cells = self.cells
        for position, cell in enumerate(cells, start=1):
            if cell.id == text:
                return position, cell
        number = text.removeprefix("#")
        if number.isdigit() and 1 <= int(number) <= len(cells):
            return int(number), cells[int(number) - 1]
        raise ToolError(f"There is no cell {text!r}. Call list_cells for the current ids.")

    def _readable(self, ref: str | int) -> tuple[int, Cell]:
        position, cell = self.find(ref)
        if cell.flags.get("hidden") and cell.id != self.asking:
            raise ToolError(f"Cell #{position} is hidden from you by the user.")
        return position, cell

    def _changeable(self, ref: str | int) -> tuple[int, Cell]:
        """A cell these tools may edit, move, delete or run."""
        position, cell = self._readable(ref)
        if self.arm is not None and arms.member_of(cell) != self.arm:
            raise ToolError(
                f"Cell #{position} belongs to the notebook, not to your arm: you can read it, not change "
                "or run it. Put what you need in a cell of your own."
            )
        if arms.block_of(cell) is not None:
            raise ToolError(
                f"Cell #{position} is a block of arms. The user keeps or discards it: you cannot change it."
            )
        return position, cell

    def _index_after(self, after: str | None) -> int:
        """Where a cell goes in the notebook's full list of cells, for `after` as Claude gave it."""
        every = self.room.store.nb.cells
        if self.arm is not None:
            start, end = arms.segment(every, *self.arm)
            if after is None:
                return end
            target = None if after.strip().lower() == "top" else self.find(after)[1]
            own = target is not None and arms.member_of(target) == self.arm
            if not own:
                return start  # after a cell above the block means: first in the arm
            return self.room.store.nb.index_of(target.id) + 1
        if after is None:
            after = self.asking
        if after is None:
            return len(every)
        if after.strip().lower() == "top":
            return 0
        index = self.room.store.nb.index_of(self.find(after)[1].id)
        return arms.end_of(every, index) + 1  # after a block of arms: after all of it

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
        text = "\n".join(output_text(output, svg_source=True) for output in outputs).rstrip() or "(no output)"
        return ToolResult(
            f"{head}\n{clip(text, TOOL_TOKENS, more)}", images=images_of(holder)[:MAX_IMAGES], cell=cell
        )

    def _record(self, result: RunResult) -> str:
        changes = result.changes
        self.effects.new = sorted({*self.effects.new, *changes.new})
        self.effects.rebound = sorted({*self.effects.rebound, *changes.rebound})
        self.leaked.update(result.leaked)
        parts = [f"new: {', '.join(changes.new)}" if changes.new else ""]
        parts.append(f"rebound: {', '.join(changes.rebound)}" if changes.rebound else "")
        if result.leaked:
            parts.append(
                f"WARNING, changed in place in the main notebook: {', '.join(result.leaked)} "
                "(objects are shared: copy first, then change the copy)"
            )
        return "; ".join(part for part in parts if part)

    def approval(self, name: str, arguments: dict[str, Any]) -> tuple[str, str] | None:
        """The title and the detail of the card that asks the user to approve a call. None: nothing
        would run, the tool itself reports why."""
        if name == "run_cell":
            try:
                position, cell = self.find(arguments.get("cell", ""))
            except ToolError:
                return None
            return f"Run cell {position}", cell.source
        if name == "start_arms":
            listed = arguments.get("arms")
            if not isinstance(listed, list) or not all(isinstance(arm, dict) for arm in listed):
                return None
            lines = [
                f"{letter.upper()} · {arm.get('title', '')}: {arm.get('instruction', '')}"
                for letter, arm in zip("abcd", listed, strict=False)
            ]
            note = "Each arm then edits and runs code in its own tab, on its own copy of the variables, "
            note += "without asking again."
            return f"Start {len(listed)} arms", "\n".join(
                [str(arguments.get("goal", "")), "", *lines, "", note]
            )
        return "Run scratch code", str(arguments.get("code", ""))

    # ---- read ----
    async def list_cells(self) -> ToolResult:
        cells = self.cells
        lines = [
            self._line(position, cell)
            for position, cell in enumerate(cells, start=1)
            if not cell.flags.get("hidden") or cell.id == self.asking
        ]
        hidden = len(cells) - len(lines)
        head = f"{len(cells)} cells" + (f" ({hidden} hidden from you)" if hidden else "")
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
        listed = await self._helper(f"variables({self.space!r})")
        if not listed["variables"]:
            return ToolResult("No variables yet.")
        provenance = self.room.executor.provenance if self.room.executor and self.arm is None else {}
        positions = {cell.id: position for position, cell in enumerate(self.cells, start=1)}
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
        detail = await self._helper(f"inspect({name!r}, {max(1, min(int(rows), 50))}, {self.space!r})")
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
        proposal = "" if self.arm is not None else " as a proposal"
        text = f"Inserted {kind} cell #{self.find(cell.id)[0]} (id {cell.id}){proposal}. It has not run."
        return ToolResult(text, cell=cell.id)

    async def edit_cell(self, cell: str, source: str) -> ToolResult:
        position, found = self._changeable(cell)
        if found.kind == "agent":
            raise ToolError("Agent cells hold the user's prompts. Edit code and markdown cells only.")
        self._edits().edit(found.id, source)
        diff = "" if self.arm is not None else " The user sees the diff."
        note = " Its old output is still shown until the cell runs again." if found.outputs else ""
        return ToolResult(f"Edited cell #{position} (id {found.id}).{diff}{note}", cell=found.id)

    async def delete_cell(self, cell: str) -> ToolResult:
        position, found = self._changeable(cell)
        if found.id == self.asking:
            raise ToolError("That is the cell you were asked from. It cannot delete itself.")
        self._edits().delete(found.id)
        undo = "" if self.arm is not None else " The user can undo this."
        return ToolResult(f"Deleted cell #{position} (id {found.id}).{undo}")

    async def move_cell(self, cell: str, after: str) -> ToolResult:
        position, found = self._changeable(cell)
        target = self._index_after(after)
        current = self.room.store.nb.index_of(found.id)
        self._edits().move(found.id, target - 1 if target > current else target)  # it leaves its place first
        return ToolResult(
            f"Moved cell {found.id} from #{position} to #{self.find(found.id)[0]}.", cell=found.id
        )

    # ---- execute ----
    async def run_cell(self, cell: str) -> ToolResult:
        position, found = self._changeable(cell) if self.arm is not None else self._readable(cell)
        if found.kind != "code":
            raise ToolError(f"Cell #{position} is a {found.kind} cell. Only code cells run.")
        futures = await self.room.run_cells([found.id])
        if not futures or self.room.executor is None:
            reason = self.room.runtime().kernel.error or "the kernel could not start"
            raise ToolError(f"Could not run the cell: {reason}")
        self.effects.ran.append(found.id)
        try:
            result = await self.room.executor.wait(futures[0], RUN_TIMEOUT)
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

    async def start_arms(self, goal: str, arms: list[dict[str, str]]) -> ToolResult:
        if self._start_arms is None:
            raise ToolError("An arm cannot start arms of its own.")
        return ToolResult(await self._start_arms(goal, arms, self.asking))

    async def run_scratch(self, code: str) -> ToolResult:
        result = await self.room.run_scratch(code, self.space)
        self.effects.scratch += 1
        changes = self._record(result)
        outcome = (
            "ran" if result.status == "ok" else f"failed with {(result.error or {}).get('ename', 'an error')}"
        )
        head = f"Scratch code {outcome} in {result.seconds:.1f} s." + (f" {changes}." if changes else "")
        return self._outputs(head, result.outputs, "Print less to see the rest.", None)


def sdk_server(
    call: Callable[[str, dict[str, Any]], Awaitable[ToolResult]], specs: list[Spec]
) -> McpSdkServerConfig:
    """The tools as an in-process MCP server. Claude sees them as `mcp__nb__<name>`."""

    def wrap(spec: Spec) -> Any:
        @tool(spec.name, spec.description, spec.schema)
        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            result = await call(spec.name, args)
            content: list[dict[str, Any]] = [{"type": "text", "text": result.text}]
            content += [{"type": "image", "data": data, "mimeType": mime} for mime, data in result.images]
            return {"content": content, "is_error": result.error}

        return handler

    return create_sdk_mcp_server(SERVER, tools=[wrap(spec) for spec in specs])

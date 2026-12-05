"""WebSocket messages between the browser and the server.

One socket per open notebook: `/ws?path=<notebook path relative to the root folder>`. Every message is
a JSON object with a `t` field. On connect the server sends one `snapshot`; after that it sends deltas.
`web/src/protocol/types.ts` mirrors this file by hand: change both together.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from .doc.model import Cell
from .doc.ops import CellDelete, CellInsert, CellKindSet, CellMeta, CellMove, CellSource, Op, OutClear
from .table_protocol import ColumnFilter, FrameTable, VarsSummary, VarsSummaryMessage

PermissionMode = Literal["read", "ask", "auto"]
TurnStatus = Literal["queued", "running", "done", "error", "interrupted"]
BackendId = Literal["claude", "codex", "opencode"]  # the agent CLI a chat runs on

# ---------------------------------------------------------------- shared shapes


class KernelInfo(BaseModel):
    state: Literal["off", "starting", "idle", "busy", "paused", "dead"] = "off"  # paused: in the debugger
    python: str | None = None  # interpreter path
    label: str | None = None  # short name shown in the top bar: ".venv", "built-in"
    source: Literal["chosen", "venv", "builtin"] | None = None
    error: str | None = None  # why the kernel cannot start, with the fix
    rich: str | None = None  # the rich that draws results, prints, logs and tracebacks, or why it is off
    debugger: str | None = None  # why this kernel cannot debug a cell; None: it can, or it has not started


class Variable(BaseModel):
    name: str
    kind: Literal["value", "function", "class"] = "value"
    type: str = ""
    shape: str | None = None  # "1000 x 12", or a length
    summary: str = ""
    cell: str | None = None  # the cell that last bound it, when known


class DebugFrame(BaseModel):
    """One frame of the paused code. The frames of Quire's helper, IPython, ipykernel and debugpy are
    left out, and so are those of libraries: the debugger only stops in the user's own code."""

    id: int  # the debugger's id for the frame: good until the code moves on
    name: str  # the function, or "<module>" for the top level of a cell
    line: int  # 1-based
    cell: str | None = None  # the cell whose code this is
    file: str | None = None  # the file, when the code is not a cell's (a module of the user's)


class DebugState(BaseModel):
    """The debug session of one run of a code cell. It ends when the run ends."""

    cell: str  # the cell being debugged
    paused: bool = False
    stop: int = 0  # counts the stops of the session: a new number is a new place to show
    reason: str | None = None  # why it stopped: "breakpoint", "step"
    frames: list[DebugFrame] = Field(default_factory=list)  # while paused, the innermost first
    breakpoints: dict[str, list[int]] = Field(default_factory=dict)  # cell id -> 1-based lines, as set


class DebugVariable(BaseModel):
    """A scope of a frame, a variable, or the result of an expression, while the code is paused."""

    name: str
    value: str = ""
    type: str = ""
    ref: int = 0  # above 0: it has children, which `debug.vars` asks for


class Runtime(BaseModel):
    """Everything that changes while the notebook is open but is not part of the document."""

    kernel: KernelInfo = Field(default_factory=KernelInfo)
    variables: list[Variable] = Field(default_factory=list)  # refreshed after every run
    running: str | None = None  # id of the cell that runs now, or "scratch" for an agent scratch run
    queued: list[str] = Field(default_factory=list)
    arms: list[str] = Field(default_factory=list)  # "<block id>/<arm id>" of each arm with live variables
    stale: list[str] = Field(default_factory=list)  # cells whose inputs changed since they last ran
    dirty: bool = False  # unsaved changes
    external_change: bool = False  # the file changed on disk: saving waits for `save` or `reload`
    debug: DebugState | None = None  # the debug session, while a cell runs under the debugger


class ToolCall(BaseModel):
    id: str
    name: str  # short tool name: "read_cell", "run_cell", ...
    input: dict[str, Any] = Field(default_factory=dict)
    status: Literal["run", "wait", "done", "error", "denied"] = "run"  # wait = needs the user's approval
    summary: str = ""  # one line about what came back
    cell: str | None = None  # the cell this call read or changed, if any


class PermissionRequest(BaseModel):
    id: str
    tool: str  # short tool name
    title: str  # "Run cell 3", "Run scratch code", "Edit cell 5"
    detail: str  # the code that would run, or the new source
    call: str | None = None  # id of the ToolCall that waits


class CheckpointCell(BaseModel):
    id: str
    change: Literal["created", "edited", "deleted"]
    state: Literal["open", "kept", "undone", "conflict"] = "open"  # conflict = you edited it afterwards
    before: str | None = None  # source before the turn (None for a created cell): the UI shows the diff


class KernelEffects(BaseModel):
    """What a turn did to the kernel. This part cannot be undone."""

    ran: list[str] = Field(default_factory=list)  # cell ids
    scratch: int = 0
    new: list[str] = Field(default_factory=list)  # variable names
    rebound: list[str] = Field(default_factory=list)


class Checkpoint(BaseModel):
    cells: list[CheckpointCell] = Field(default_factory=list)
    kernel: KernelEffects = Field(default_factory=KernelEffects)


class Usage(BaseModel):
    input: int = 0
    cache_read: int = 0
    output: int = 0
    context_used: int | None = None  # tokens in the session's context window after this turn
    context_max: int | None = None


class AttachmentInfo(BaseModel):
    """What a turn records about a file sent with it. Quire does not keep the file itself."""

    name: str
    media_type: str
    size: int  # bytes


class ArmRef(BaseModel):
    """One arm of a block of arms: `group` is the block's id (see quire.doc.arms)."""

    group: str
    id: str


class Turn(BaseModel):
    """One request to Claude. `cell` is the agent cell that asked, or None for a side-panel message.

    With `arm`, it is the work of one arm: it is shown on that arm's tab, not in the chat's timeline.
    """

    id: str
    cell: str | None = None
    arm: ArmRef | None = None
    prompt: str
    attachments: list[AttachmentInfo] = Field(default_factory=list)
    status: TurnStatus = "queued"
    answer: str = ""
    thinking: str = ""
    tools: list[ToolCall] = Field(default_factory=list)
    permission: PermissionRequest | None = None  # set while the turn waits for the user
    error: str | None = None
    checkpoint: Checkpoint = Field(default_factory=Checkpoint)
    usage: Usage | None = None
    context_tokens: int | None = None  # estimated size of the context packet sent with this turn
    started_at: float = 0.0  # unix seconds
    seconds: float | None = None


class ChatInfo(BaseModel):
    """One conversation with Claude about this notebook, as the panel lists it."""

    id: str
    title: str = ""  # the first question, cut short; empty until one is asked
    updated_at: float = 0.0  # unix seconds
    turns: int = 0
    backend: BackendId = "claude"  # the agent the chat runs on, for good


# ---------------------------------------------------------------- agent backends
# A chat runs on one agent CLI: Claude, Codex or opencode (quire.agent.backends).


class ModelOption(BaseModel):
    """A model the backend's CLI lists. `value` None is the CLI's own default."""

    value: str | None
    label: str


class BackendInfo(BaseModel):
    id: BackendId
    label: str  # "Claude", "Codex", "opencode"
    available: bool
    reason: str | None = None  # why it cannot run here, with the command that fixes it
    models: list[ModelOption] = Field(default_factory=list)


# ----------------------------------------------------------------


class AgentState(BaseModel):
    available: bool = True
    reason: str | None = None  # why Claude is not available (for example: `claude` not found)
    mode: PermissionMode = "ask"
    model: str | None = None  # the model id the CLI reported; the chosen name until the next turn
    model_choice: str | None = None  # what the user chose (a CLI alias or id); None = Claude Code's default
    login: str | None = (
        None  # the CLI's `apiKeySource`: "none" = its own sign-in (login or federation), no API key
    )
    busy: bool = False
    context_used: int | None = None
    context_max: int | None = None
    session_turns: int = 0  # turns on the current Claude session (0 = the next turn starts cold)
    chat: str | None = None  # id of the open chat: the turns of a snapshot are its turns
    chats: list[ChatInfo] = Field(default_factory=list)  # every chat with a turn, and the open one
    # The agent of the open chat; `available`, `reason`, the model and the login above are about it.
    backend: BackendId = "claude"
    backends: list[BackendInfo] = Field(default_factory=list)  # every agent, and whether it runs here


class ContextSection(BaseModel):
    key: str  # "cells", "variables", "delta", "mentions", "notes"
    title: str
    tokens: int
    text: str


class ContextReport(BaseModel):
    """Exactly what was sent to Claude as context for one turn."""

    turn: str
    mode: Literal["full", "delta"]
    sections: list[ContextSection]
    tokens: int
    budget: int


# Where one binary value belongs in a widget state: ["value"], ["data", 0]. It starts with a key of the state.
BufferPath = Annotated[list[str | int], Field(min_length=1)]


class WidgetValues(BaseModel):
    """Some keys of a widget model's state (ipywidgets). Binary values are taken out of `state`: each
    of `buffer_paths` says where one belongs. The values themselves travel beside it, as `buffers`."""

    state: dict[str, Any]
    buffer_paths: list[BufferPath] = Field(default_factory=list)


class WidgetState(WidgetValues):
    """One live widget model of the kernel: its comm id and its latest state. `buffers[i]`, in base64,
    belongs at `buffer_paths[i]`."""

    id: str
    buffers: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- browser -> server

ClientOp = Annotated[
    CellInsert | CellDelete | CellMove | CellSource | CellKindSet | CellMeta | OutClear,
    Field(discriminator="type"),
]


class EditMessage(BaseModel):
    """Document edits. `base` maps cell id -> the cell `rev` the edit was made against (source edits)."""

    t: Literal["op"] = "op"
    id: str  # the client's id for this change: echoed in `ops.ack` or `reject.id`
    ops: list[ClientOp]
    base: dict[str, int] = Field(default_factory=dict)


class LeaseMessage(BaseModel):
    """The user started (held=true) or stopped typing in a cell. Claude cannot edit a held cell."""

    t: Literal["lease"] = "lease"
    cell: str
    held: bool


class ExecMessage(BaseModel):
    t: Literal["exec"] = "exec"
    cells: list[str]
    # The monospace characters that fit on a line of output in this page: rich lays its text out to it.
    columns: int | None = Field(default=None, ge=20, le=400)


class KernelMessage(BaseModel):
    t: Literal["kernel"] = "kernel"
    action: Literal["start", "interrupt", "restart", "shutdown"]  # shutdown: the next run starts a new kernel


class SaveMessage(BaseModel):
    t: Literal["save"] = "save"
    overwrite: bool = False  # true: write even though the file changed on disk


class ReloadMessage(BaseModel):
    """Drop the open document and read the file from disk again."""

    t: Literal["reload"] = "reload"


class Attachment(BaseModel):
    """A file sent with a panel message: an image, or a text file. `data` is the file in base64."""

    name: str = Field(max_length=200)
    media_type: str = Field(max_length=100)
    data: str = Field(max_length=7_000_000)  # 5 MB in base64, rounded up


class AskMessage(BaseModel):
    """Start a turn. With `cell`, the prompt is that agent cell's source; without, `prompt` is used."""

    t: Literal["agent.ask"] = "agent.ask"
    cell: str | None = None
    prompt: str = ""
    attachments: list[Attachment] = Field(default_factory=list, max_length=5)  # panel messages only


class InterruptMessage(BaseModel):
    t: Literal["agent.interrupt"] = "agent.interrupt"


class PermissionMessage(BaseModel):
    t: Literal["agent.permission"] = "agent.permission"
    request: str
    allow: bool
    message: str | None = None  # told to Claude when the user says no


class ModeMessage(BaseModel):
    t: Literal["agent.mode"] = "agent.mode"
    mode: PermissionMode


class ModelMessage(BaseModel):
    """Use this model of the open chat's agent from the next turn on. None: the CLI's own default.

    A model is a CLI alias or id: `opus`, `gpt-6.1-sol`, `provider/model@variant` for opencode."""

    t: Literal["agent.model"] = "agent.model"
    model: str | None = Field(default=None, pattern=r"^[A-Za-z][\w.\[\]/@:-]{0,127}$")  # never a CLI flag


class BackendMessage(BaseModel):
    """Run the open chat on another agent. A chat with turns stays on its agent: a new chat opens."""

    t: Literal["agent.backend"] = "agent.backend"
    backend: BackendId


class NewChatMessage(BaseModel):
    """Start a new chat: an empty timeline and a new Claude session. The chat that was open stays listed."""

    t: Literal["agent.new"] = "agent.new"


class OpenChatMessage(BaseModel):
    """Open another chat of this notebook: its timeline comes back and Claude resumes its session."""

    t: Literal["agent.chat"] = "agent.chat"
    chat: str = Field(pattern=r"^[0-9a-f]{10}$")


class CheckpointMessage(BaseModel):
    """Keep or undo the edits of one turn. `cells` limits it to some cells; `force` overrides a conflict."""

    t: Literal["checkpoint"] = "checkpoint"
    turn: str
    action: Literal["keep", "undo"]
    cells: list[str] | None = None
    force: bool = False


class ArmsMessage(BaseModel):
    """Decide about a block of arms. `stop` halts one arm, or all of them without `arm`. `keep` makes
    one arm's cells and variables part of the notebook and removes the rest. `discard` removes it all.

    The user can also make a block by hand, with no agent: `new` makes block `group` (an id the browser
    picks) below `cell`, with two arms; `add` adds an arm; `rename` sets the goal, or `arm`'s title."""

    t: Literal["arms"] = "arms"
    action: Literal["stop", "keep", "discard", "new", "add", "rename"]
    group: str
    arm: str | None = None  # required for `keep`
    cell: str | None = None  # `new`: the block goes below this cell; None: at the end
    title: str | None = None  # `rename`: the new name


class VarsViewMessage(BaseModel):
    """Draw one kernel variable for the Variables pane. The answer is a `vars.view`, to this connection only.

    A frame is read one page of rows and one window of columns at a time, and the kernel filters and
    sorts it (see table_protocol)."""

    t: Literal["vars.view"] = "vars.view"
    id: int = Field(ge=0)  # the page's number for this request: echoed in the answer
    name: str = Field(max_length=500)
    width: int = Field(ge=20, le=400)  # how many monospace characters fit the pane
    page: int = Field(default=0, ge=0)  # of rows, or of items
    offset: int = Field(default=0, ge=0)  # the first column on show
    sort: str | None = Field(default=None, max_length=500)  # the name of the column a frame is sorted by
    descending: bool = False
    filters: list[ColumnFilter] = Field(default_factory=list, max_length=20)  # a frame: all must hold
    search: str = Field(default="", max_length=200)  # a frame: text to find in any column, any case


class CompleteRequest(BaseModel):
    """Ask the kernel what could go at the cursor of a code cell. The answer is a `complete`, to this
    connection only. Nothing starts a kernel: with none, or a busy one without subshells, it is empty."""

    t: Literal["complete"] = "complete"
    id: int = Field(ge=0)  # the page's number for this request: echoed in the answer
    code: str = Field(max_length=1_000_000)  # the whole cell
    cursor: int = Field(ge=0)  # in Unicode code points, as Jupyter counts


class InspectRequest(BaseModel):
    """Ask the kernel about the name at the cursor: its signature and docstring. The answer is an
    `inspect`, to this connection only."""

    t: Literal["inspect"] = "inspect"
    id: int = Field(ge=0)
    code: str = Field(max_length=1_000_000)
    cursor: int = Field(ge=0)  # in Unicode code points


class WidgetStateChange(WidgetValues):
    """The user changed a control: these keys of the model's state have new values."""

    method: Literal["update"] = "update"


class WidgetEvent(BaseModel):
    """Something happened in a widget that is not a state change, such as a click on a button."""

    method: Literal["custom"] = "custom"
    content: Any = None


class WidgetMessage(BaseModel):
    """A widget on the page talks to its model in the kernel: a comm message, with `buffers` in base64.

    A state change comes back to every page as a `widget.update` whose `echo` is this message's `id`.
    The page that sent the message gets a `widget.idle` once the kernel has handled it."""

    t: Literal["widget.msg"] = "widget.msg"
    id: str = Field(max_length=64)
    comm: str = Field(max_length=200)
    data: Annotated[WidgetStateChange | WidgetEvent, Field(discriminator="method")]
    buffers: list[str] = Field(default_factory=list)


# Breakpoints are 1-based lines of a cell. The page keeps them; a running session keeps its own copy.
Lines = Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=1000)]


class DebugStartMessage(BaseModel):
    """Run one code cell under the debugger, in turn with the other runs. `breakpoints`: cell id -> lines.
    With no breakpoint anywhere, the run pauses on the first line of the cell."""

    t: Literal["debug.start"] = "debug.start"
    cell: str
    breakpoints: dict[str, Lines] = Field(default_factory=dict, max_length=10_000)
    columns: int | None = Field(default=None, ge=20, le=400)  # as in `exec`


class DebugBreakpointsMessage(BaseModel):
    """The breakpoints of one cell changed while a session runs: the kernel gets them at once."""

    t: Literal["debug.breakpoints"] = "debug.breakpoints"
    cell: str
    lines: Lines


class DebugStepMessage(BaseModel):
    """Move the paused code on. `stop` ends the session and interrupts the run."""

    t: Literal["debug.step"] = "debug.step"
    action: Literal["continue", "next", "stepIn", "stepOut", "stop"]


class DebugVarsMessage(BaseModel):
    """The scopes of a frame (`frame`), or the children of a scope or a variable (`ref`), while paused.
    The answer is a `debug.vars`, to this connection only."""

    t: Literal["debug.vars"] = "debug.vars"
    id: int = Field(ge=0)  # the page's number for this request: echoed in the answer
    frame: int | None = None
    ref: int | None = Field(default=None, ge=1)


class DebugEvalMessage(BaseModel):
    """Evaluate an expression in a frame of the paused code. The answer is a `debug.eval`, to this
    connection only."""

    t: Literal["debug.eval"] = "debug.eval"
    id: int = Field(ge=0)
    frame: int
    expression: str = Field(min_length=1, max_length=10_000)


ClientMessage = Annotated[
    EditMessage
    | LeaseMessage
    | ExecMessage
    | KernelMessage
    | SaveMessage
    | ReloadMessage
    | AskMessage
    | InterruptMessage
    | PermissionMessage
    | ModeMessage
    | ModelMessage
    | BackendMessage
    | NewChatMessage
    | OpenChatMessage
    | CheckpointMessage
    | ArmsMessage
    | VarsViewMessage
    | VarsSummaryMessage
    | WidgetMessage
    | CompleteRequest
    | InspectRequest
    | DebugStartMessage
    | DebugBreakpointsMessage
    | DebugStepMessage
    | DebugVarsMessage
    | DebugEvalMessage,
    Field(discriminator="t"),
]
CLIENT_MESSAGE: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)

# ---------------------------------------------------------------- server -> browser


class Snapshot(BaseModel):
    t: Literal["snapshot"] = "snapshot"
    conn: str  # this connection's id: `ops.actor` equals it for the client's own edits
    rev: int
    path: str  # relative to the root folder
    cells: list[Cell]
    runtime: Runtime
    agent: AgentState
    turns: list[Turn]
    arm_turns: list[Turn] = Field(default_factory=list)  # the work of each arm of the open blocks
    widgets: list[WidgetState] = Field(default_factory=list)  # every live widget model of the kernel
    # The ids of the widget models that the kernel closed: where one was shown, nothing is shown now.
    widgets_closed: list[str] = Field(default_factory=list)


class OpsMessage(BaseModel):
    """A batch of ops was applied. Apply them in order; `rev` is the document revision after them."""

    t: Literal["ops"] = "ops"
    rev: int
    origin: Literal["user", "agent", "kernel", "system"]
    actor: str | None = None  # connection id (user) or turn id (agent, system undo)
    ack: str | None = None  # the `op.id` this batch answers, meaningful to `actor` only
    ops: list[Op]


class RejectMessage(BaseModel):
    """An `op` was not applied. `cells` holds the server's current version of the cells it touched."""

    t: Literal["reject"] = "reject"
    id: str
    reason: str
    cells: list[Cell]


class RuntimeMessage(BaseModel):
    t: Literal["runtime"] = "runtime"
    runtime: Runtime


class AgentStateMessage(BaseModel):
    t: Literal["agent.state"] = "agent.state"
    agent: AgentState


class TurnMessage(BaseModel):
    """A turn was created or changed in any way other than streamed text: replace it by id.

    A turn with `arm` belongs in the arm turns, not in the chat's timeline. Streamed text and tool calls
    of both kinds arrive as `agent.delta` and `agent.tool`, by turn id."""

    t: Literal["agent.turn"] = "agent.turn"
    turn: Turn


class TurnsMessage(BaseModel):
    """Another chat is open now: replace the whole list of turns."""

    t: Literal["agent.turns"] = "agent.turns"
    turns: list[Turn]


class TurnDelta(BaseModel):
    """Streamed text: append `text` to the turn's `answer` or `thinking`."""

    t: Literal["agent.delta"] = "agent.delta"
    turn: str
    field: Literal["answer", "thinking"]
    text: str


class ToolMessage(BaseModel):
    """A tool call started or changed: insert or replace it in the turn's `tools` by `call.id`."""

    t: Literal["agent.tool"] = "agent.tool"
    turn: str
    call: ToolCall


class ContextMessage(BaseModel):
    t: Literal["context.report"] = "context.report"
    report: ContextReport


class VarsView(BaseModel):
    """One variable, for the page that asked. A frame comes as a `table` of cells; any other variable is
    drawn as `text`, with ANSI colour codes: the 16 standard colours.

    `page`, `pages` and `offset` say what is shown: the kernel moves them into range."""

    t: Literal["vars.view"] = "vars.view"
    id: int  # of the request this answers
    name: str
    text: str = ""
    error: str | None = None  # one line in place of the drawing: the kernel is busy, the variable is gone
    page: int = 0
    pages: int = 1
    offset: int = 0  # the first column on show
    shown: int = 0  # how many columns of a frame or an array are on show
    column_count: int = 0
    table: FrameTable | None = None  # a pandas or polars frame, or a pandas Series


class Completion(BaseModel):
    text: str  # replaces the code from `start` to `end`
    type: str | None = None  # IPython's kind: "function", "instance", "module", "keyword", "path", ...
    signature: str | None = None  # "(a, b=1)" for a function, when IPython knows it


class CompleteReply(BaseModel):
    """What the kernel offers at the cursor of a `complete` request. Empty when it cannot answer now:
    the page then offers only what its editor finds."""

    t: Literal["complete"] = "complete"
    id: int  # of the request this answers
    start: int = 0  # in Unicode code points
    end: int = 0
    matches: list[Completion] = Field(default_factory=list)


class InspectReply(BaseModel):
    """What the kernel knows about the name at the cursor of an `inspect` request."""

    t: Literal["inspect"] = "inspect"
    id: int  # of the request this answers
    found: bool = False
    text: str = ""  # IPython's text: signature, docstring, type; with ANSI colour codes


class WidgetOpen(BaseModel):
    """The kernel made a widget model."""

    t: Literal["widget.open"] = "widget.open"
    model: WidgetState


class WidgetUpdate(WidgetValues):
    """Some keys of a widget model's state have new values: from the kernel, or from a page.

    `echo` is the `id` of the `widget.msg` that made the change, when a page made it. Every page gets
    the changes of all pages in one order, so they agree; the page that made a change knows its own."""

    t: Literal["widget.update"] = "widget.update"
    comm: str
    buffers: list[str] = Field(default_factory=list)
    echo: str | None = None


class WidgetCustom(BaseModel):
    """The kernel sent a widget a message that is not a state change. It is not kept: a page that opens
    later does not get it."""

    t: Literal["widget.custom"] = "widget.custom"
    comm: str
    content: Any = None
    buffers: list[str] = Field(default_factory=list)


class WidgetClose(BaseModel):
    """The kernel closed a widget model: its views go, and leave nothing in their place."""

    t: Literal["widget.close"] = "widget.close"
    comm: str


class WidgetsCleared(BaseModel):
    """Every widget model is gone: the kernel was restarted or has ended."""

    t: Literal["widget.clear"] = "widget.clear"


class WidgetIdle(BaseModel):
    """The kernel has handled a `widget.msg`: the page may send that widget's next change."""

    t: Literal["widget.idle"] = "widget.idle"
    id: str  # of the `widget.msg`


class DebugVars(BaseModel):
    """The answer to a `debug.vars`: the scopes or the variables, or why there are none."""

    t: Literal["debug.vars"] = "debug.vars"
    id: int
    variables: list[DebugVariable] = Field(default_factory=list)
    error: str | None = None


class DebugEval(BaseModel):
    """The answer to a `debug.eval`: the value (named after the expression), or why there is none."""

    t: Literal["debug.eval"] = "debug.eval"
    id: int
    result: DebugVariable | None = None
    error: str | None = None


class ErrorMessage(BaseModel):
    """Something the user should see as a notice."""

    t: Literal["error"] = "error"
    message: str


ServerMessage = (
    Snapshot
    | OpsMessage
    | RejectMessage
    | RuntimeMessage
    | AgentStateMessage
    | TurnMessage
    | TurnsMessage
    | TurnDelta
    | ToolMessage
    | ContextMessage
    | VarsView
    | VarsSummary
    | WidgetOpen
    | WidgetUpdate
    | WidgetCustom
    | WidgetClose
    | WidgetsCleared
    | WidgetIdle
    | DebugVars
    | DebugEval
    | ErrorMessage
    | CompleteReply
    | InspectReply
)

# ---------------------------------------------------------------- the terminal's own socket
# Browser -> server: these messages, as JSON text. Server -> browser: the terminal's output as binary
# frames, and one `TerminalExit` as JSON text when the shell has ended.


class TerminalInput(BaseModel):
    """What the user typed or pasted."""

    t: Literal["in"] = "in"
    data: str = Field(max_length=1_000_000)


class TerminalSize(BaseModel):
    t: Literal["size"] = "size"
    cols: int = Field(ge=1, le=1000)
    rows: int = Field(ge=1, le=1000)


class TerminalEnd(BaseModel):
    """End the shell, as closing a terminal window does."""

    t: Literal["end"] = "end"


TerminalMessage = Annotated[TerminalInput | TerminalSize | TerminalEnd, Field(discriminator="t")]
TERMINAL_MESSAGE: TypeAdapter[TerminalMessage] = TypeAdapter(TerminalMessage)


class TerminalExit(BaseModel):
    t: Literal["exit"] = "exit"
    code: int | None  # negative: the shell was ended by that signal

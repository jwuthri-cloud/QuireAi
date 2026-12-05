/**
 * Hand mirror of the server's wire types: `server/src/quire/protocol.py`, `doc/model.py`, `doc/ops.py`.
 * Change both sides together.
 */

import type { ColumnFilter, FrameTable, VarsSummary, VarsSummaryRequest } from "./table";

// ---------------------------------------------------------------- document

export type CellKind = "code" | "markdown" | "raw" | "agent";
export type MimeBundle = Record<string, unknown>;

export interface StreamOutput {
  output_type: "stream";
  name: string;
  text: string;
}
export interface ErrorOutput {
  output_type: "error";
  ename: string;
  evalue: string;
  traceback: string[];
}
export interface DisplayOutput {
  output_type: "display_data" | "execute_result";
  data: MimeBundle;
  metadata?: Record<string, unknown>;
  execution_count?: number | null;
}
export type Output = StreamOutput | ErrorOutput | DisplayOutput;

export interface Cell {
  id: string;
  kind: CellKind;
  source: string;
  outputs: Output[];
  execution_count: number | null;
  metadata: Record<string, unknown>;
  attachments: Record<string, unknown> | null;
  /** Moves when the source or kind changes. */
  rev: number;
  /** Moves when the outputs change. */
  out_rev: number;
}

/** Quire's own per-cell settings, stored under `metadata.quire`. */
export interface QuireFlags {
  pinned?: boolean;
  hidden?: boolean;
  /**
   * Agent cells: shown as two lines (the question, the start of the answer). Code cells: the outputs are
   * one line that says how many they are. A view setting only.
   */
  collapsed?: boolean;
  /** Text cells that start with a heading: the section under it is folded, off the page. A view setting only. */
  folded?: boolean;
  /** Agent cells: the final answer and how the last turn ended. */
  answer?: string;
  status?: string;
  /** The header cell of a block of arms: what the block is for, and its arms. */
  arms?: ArmsBlock;
  /** A cell of an arm: the block and the arm it belongs to. Its cells follow the header, arm after arm. */
  arm?: ArmRef;
}

/** One arm of a block of arms. `group` is the block's id. */
export interface ArmRef {
  group: string;
  id: string;
}

export interface ArmInfo {
  /** "a", "b", ...: shown as a capital letter. */
  id: string;
  title: string;
  instruction: string;
  status: "running" | "done" | "error" | "stopped";
  /** Claude's last words in the arm: what it did and found. */
  verdict: string;
  /** Notebook variables the arm changed in place. */
  leaked: string[];
}

/** Several approaches to one request, side by side: each arm has its own cells and its own variables. */
export interface ArmsBlock {
  id: string;
  goal: string;
  /** The agent cell that asked for it. */
  origin: string | null;
  arms: ArmInfo[];
}

// ---------------------------------------------------------------- ops

export type Op =
  | { type: "cell.insert"; index: number; cell: Cell }
  | { type: "cell.delete"; id: string }
  | { type: "cell.move"; id: string; index: number }
  | { type: "cell.source"; id: string; source: string }
  | { type: "cell.kind"; id: string; kind: CellKind }
  | { type: "cell.meta"; id: string; patch: Record<string, unknown> }
  | { type: "cell.exec_count"; id: string; count: number | null }
  /** When the cell's last run started and ended (ISO 8601, UTC); `ended` null while it runs. */
  | { type: "cell.timing"; id: string; started: string; ended: string | null }
  | { type: "out.clear"; id: string }
  | { type: "out.append"; id: string; output: Output }
  | { type: "out.replace"; id: string; index: number; output: Output }
  | { type: "out.stream"; id: string; index: number; keep: number; text: string }
  | { type: "out.set"; id: string; outputs: Output[]; execution_count: number | null };

/** The ops a browser may send. Kernel output ops only ever come from the server. */
export type ClientOp = Extract<
  Op,
  { type: "cell.insert" | "cell.delete" | "cell.move" | "cell.source" | "cell.kind" | "cell.meta" | "out.clear" }
>;

// ---------------------------------------------------------------- shared shapes

export type PermissionMode = "read" | "ask" | "auto";
export type TurnStatus = "queued" | "running" | "done" | "error" | "interrupted";
/** "paused": a cell runs under the debugger and its code is stopped. */
export type KernelState = "off" | "starting" | "idle" | "busy" | "paused" | "dead";
/** "shutdown": the kernel ends, and the next run starts a new one. */
export type KernelAction = "start" | "interrupt" | "restart" | "shutdown";

export interface KernelInfo {
  state: KernelState;
  python: string | null;
  label: string | null;
  source: "chosen" | "venv" | "builtin" | null;
  error: string | null;
  /** The rich that draws results, prints, logs and tracebacks, or why it is off. Null: no kernel yet. */
  rich: string | null;
  /** Why this kernel cannot debug a cell. Null: it can, or it has not started. */
  debugger: string | null;
}

export interface Runtime {
  kernel: KernelInfo;
  /** Id of the cell that runs now, or "scratch" for an agent scratch run. */
  running: string | null;
  queued: string[];
  /** "<block id>/<arm id>" of each arm whose variables exist in the kernel. */
  arms: string[];
  stale: string[];
  dirty: boolean;
  external_change: boolean;
  /** The kernel's variables, refreshed after every run. */
  variables: Variable[];
  /** The debug session, while a cell runs under the debugger. */
  debug: DebugState | null;
}

// ---------------------------------------------------------------- debugger

/** One frame of the paused code. The frames of Quire's helper, IPython, ipykernel, debugpy and of
 * libraries are left out: the debugger only stops in the user's own code. */
export interface DebugFrame {
  /** The debugger's id for the frame: good until the code moves on. */
  id: number;
  /** The function, or "<module>" for the top level of a cell. */
  name: string;
  /** 1-based. */
  line: number;
  /** The cell whose code this is. */
  cell: string | null;
  /** The file, when the code is not a cell's (a module of the user's). */
  file: string | null;
}

/** The debug session of one run of a code cell. It ends when the run ends. */
export interface DebugState {
  cell: string;
  paused: boolean;
  /** Counts the stops of the session: a new number is a new place to show. */
  stop: number;
  /** Why it stopped: "breakpoint", "step". */
  reason: string | null;
  /** While paused, the innermost first. */
  frames: DebugFrame[];
  /** Cell id -> 1-based lines, as the kernel set them. */
  breakpoints: Record<string, number[]>;
}

/** A scope of a frame, a variable, or the result of an expression, while the code is paused. */
export interface DebugVariable {
  name: string;
  value: string;
  type: string;
  /** Above 0: it has children, which `debug.vars` asks for. */
  ref: number;
}

export type DebugStep = "continue" | "next" | "stepIn" | "stepOut" | "stop";

/** The answers to `debug.vars` and `debug.eval`, to the page that asked. */
export type DebugAnswer =
  | { t: "debug.vars"; id: number; variables: DebugVariable[]; error: string | null }
  | { t: "debug.eval"; id: number; result: DebugVariable | null; error: string | null };

export interface Variable {
  name: string;
  kind: "value" | "function" | "class";
  type: string;
  /** "1000 x 12", or a length. */
  shape: string | null;
  summary: string;
  /** The cell that last bound it, when known. */
  cell: string | null;
}

export interface ToolCall {
  id: string;
  name: string;
  input: Record<string, unknown>;
  status: "run" | "wait" | "done" | "error" | "denied";
  summary: string;
  cell: string | null;
}

export interface PermissionRequest {
  id: string;
  tool: string;
  title: string;
  detail: string;
  call: string | null;
}

export interface CheckpointCell {
  id: string;
  change: "created" | "edited" | "deleted";
  state: "open" | "kept" | "undone" | "conflict";
  before: string | null;
}

export interface KernelEffects {
  ran: string[];
  scratch: number;
  new: string[];
  rebound: string[];
}

export interface Checkpoint {
  cells: CheckpointCell[];
  kernel: KernelEffects;
}

export interface Usage {
  input: number;
  cache_read: number;
  output: number;
  context_used: number | null;
  context_max: number | null;
}

/** A file sent with a panel message: an image, or a text file. `data` is the file in base64. */
export interface Attachment {
  name: string;
  media_type: string;
  data: string;
}

/** What a turn records about a file sent with it. Quire does not keep the file itself. */
export interface AttachmentInfo {
  name: string;
  media_type: string;
  /** Bytes. */
  size: number;
}

export interface Turn {
  id: string;
  /** The agent cell that asked, or null for a side-panel message. */
  cell: string | null;
  /** Set for the work of one arm: shown on that arm's tab, not in the chat. */
  arm: ArmRef | null;
  prompt: string;
  attachments: AttachmentInfo[];
  status: TurnStatus;
  answer: string;
  thinking: string;
  tools: ToolCall[];
  permission: PermissionRequest | null;
  error: string | null;
  checkpoint: Checkpoint;
  usage: Usage | null;
  context_tokens: number | null;
  started_at: number;
  seconds: number | null;
}

/** One conversation with Claude about this notebook, as the panel lists it. */
export interface ChatInfo {
  id: string;
  /** The first question, cut short; empty until one is asked. */
  title: string;
  /** Unix seconds. */
  updated_at: number;
  turns: number;
  /** The agent the chat runs on, for good. */
  backend: BackendId;
}

// ---------------------------------------------------------------- agent backends
// A chat runs on one agent CLI: Claude, Codex or opencode.

export type BackendId = "claude" | "codex" | "opencode";

/** A model the backend's CLI lists. `value` null is the CLI's own default. */
export interface ModelOption {
  value: string | null;
  label: string;
}

export interface BackendInfo {
  id: BackendId;
  /** "Claude", "Codex", "opencode". */
  label: string;
  available: boolean;
  /** Why it cannot run here, with the command that fixes it. */
  reason: string | null;
  models: ModelOption[];
}

// ----------------------------------------------------------------

export interface AgentState {
  available: boolean;
  reason: string | null;
  mode: PermissionMode;
  /** The model id the CLI reported; the chosen name until the next turn. */
  model: string | null;
  /** What the user chose (a CLI alias or id); null = the default of their Claude Code. */
  model_choice: string | null;
  login: string | null;
  busy: boolean;
  context_used: number | null;
  context_max: number | null;
  session_turns: number;
  /** The id of the open chat: the turns of the state are its turns. */
  chat: string | null;
  /** Every chat with a turn, and the open one. */
  chats: ChatInfo[];
  /** The agent of the open chat; `available`, `reason`, the model and the login above are about it. */
  backend: BackendId;
  /** Every agent, and whether it runs here. */
  backends: BackendInfo[];
}

export interface ContextSection {
  key: string;
  title: string;
  tokens: number;
  text: string;
}

export interface ContextReport {
  turn: string;
  mode: "full" | "delta";
  sections: ContextSection[];
  tokens: number;
  budget: number;
}

// ---------------------------------------------------------------- widgets

/** Where one binary value belongs in a widget state: ["value"], ["data", 0]. */
export type BufferPath = (string | number)[];

/** Some keys of a widget model's state. Binary values are taken out: `buffers[i]`, in base64, belongs at
 * `buffer_paths[i]`. */
export interface WidgetValues {
  state: Record<string, unknown>;
  buffer_paths: BufferPath[];
  buffers: string[];
}

/** One live widget model of the kernel (ipywidgets): its comm id and its latest state. */
export interface WidgetState extends WidgetValues {
  id: string;
}

/** What a widget on the page tells its model in the kernel: new values, or an event such as a click. */
export type WidgetData =
  | { method: "update"; state: Record<string, unknown>; buffer_paths: BufferPath[] }
  | { method: "custom"; content: unknown };

/** What the server tells the page about the kernel's widget models. The widget link takes these
 * (widgets/link.ts): they are not part of the notebook state. */
export type WidgetNews =
  | { t: "widget.open"; model: WidgetState }
  /** `echo`: the id of the `widget.msg` that made the change, when a page made it. */
  | ({ t: "widget.update"; comm: string; echo: string | null } & WidgetValues)
  /** A message that is not a state change. It is not kept: a page that opens later does not get it. */
  | { t: "widget.custom"; comm: string; content: unknown; buffers: string[] }
  /** The kernel closed the model: its views go, and leave nothing in their place. */
  | { t: "widget.close"; comm: string }
  /** Every model is gone: the kernel was restarted or has ended. */
  | { t: "widget.clear" }
  /** The kernel has handled the `widget.msg` with this id: the widget may send its next change. */
  | { t: "widget.idle"; id: string };

// ---------------------------------------------------------------- browser -> server

export type ClientMessage =
  | { t: "op"; id: string; ops: ClientOp[]; base: Record<string, number> }
  | { t: "lease"; cell: string; held: boolean }
  /** `columns`: the monospace characters that fit on a line of output in this page. */
  | { t: "exec"; cells: string[]; columns?: number }
  | { t: "kernel"; action: KernelAction }
  | { t: "save"; overwrite: boolean }
  | { t: "reload" }
  | { t: "agent.ask"; cell: string | null; prompt: string; attachments?: Attachment[] }
  | { t: "agent.interrupt" }
  | { t: "agent.permission"; request: string; allow: boolean; message: string | null }
  | { t: "agent.mode"; mode: PermissionMode }
  | { t: "agent.model"; model: string | null }
  /** Run the open chat on another agent. A chat with turns stays on its agent: a new chat opens. */
  | { t: "agent.backend"; backend: BackendId }
  | { t: "agent.new" }
  | { t: "agent.chat"; chat: string }
  | { t: "checkpoint"; turn: string; action: "keep" | "undo"; cells: string[] | null; force: boolean }
  | { t: "arms"; action: "stop" | "keep" | "discard"; group: string; arm: string | null }
  /** A block made by hand: `new` makes block `group` below `cell` (null: at the end) with two empty arms,
   * `add` adds an arm, `rename` names the block, or `arm` in it. */
  | { t: "arms"; action: "new"; group: string; cell: string | null }
  | { t: "arms"; action: "add"; group: string }
  | { t: "arms"; action: "rename"; group: string; arm: string | null; title: string }
  | VarsViewRequest
  | VarsSummaryRequest
  /** A state change comes back to every page as a `widget.update` whose `echo` is this `id`. */
  | { t: "widget.msg"; id: string; comm: string; data: WidgetData; buffers: string[] }
  /** Run one code cell under the debugger. With no breakpoint anywhere, it pauses on the cell's first line. */
  | { t: "debug.start"; cell: string; breakpoints: Record<string, number[]>; columns?: number }
  /** The breakpoints of one cell changed while a session runs. */
  | { t: "debug.breakpoints"; cell: string; lines: number[] }
  /** Move the paused code on; `stop` ends the session and interrupts the run. */
  | { t: "debug.step"; action: DebugStep }
  /** The scopes of a frame, or the children of a scope or a variable. The answer is a `debug.vars`. */
  | { t: "debug.vars"; id: number; frame: number | null; ref: number | null }
  /** An expression evaluated in a frame of the paused code. The answer is a `debug.eval`. */
  | { t: "debug.eval"; id: number; frame: number; expression: string }
  | CodeHelpRequest;

/**
 * Ask the kernel what could go at the cursor of a code cell (`complete`), or about the name there
 * (`inspect`). `id` is echoed in the answer, which goes to this page only. `cursor` counts Unicode
 * code points, as Jupyter does. Nothing starts a kernel: with none, the answer is empty.
 */
export interface CodeHelpRequest {
  t: "complete" | "inspect";
  id: number;
  /** The whole cell. */
  code: string;
  cursor: number;
}

/** Draw one kernel variable for the Variables pane. The answer is a `vars.view`, to this page only. */
export interface VarsViewRequest {
  t: "vars.view";
  /** The page's number for this request: echoed in the answer. */
  id: number;
  name: string;
  /** How many monospace characters fit the pane. */
  width: number;
  /** Page of rows, or of items. */
  page: number;
  /** The first column on show. */
  offset: number;
  /** The name of the column a frame is sorted by. */
  sort: string | null;
  descending: boolean;
  /** A frame: the conditions on its columns, which must all hold. */
  filters: ColumnFilter[];
  /** A frame: text to find in any column, in any case. */
  search: string;
}

// ---------------------------------------------------------------- server -> browser

export interface Snapshot {
  t: "snapshot";
  conn: string;
  rev: number;
  path: string;
  cells: Cell[];
  runtime: Runtime;
  agent: AgentState;
  turns: Turn[];
  /** The work of each arm of the blocks started since Quire started. */
  arm_turns: Turn[];
  /** Every live widget model of the kernel. */
  widgets: WidgetState[];
  /** The ids of the widget models that the kernel closed: where one was shown, nothing is shown now. */
  widgets_closed: string[];
}

export interface OpsMessage {
  t: "ops";
  rev: number;
  origin: "user" | "agent" | "kernel" | "system";
  actor: string | null;
  ack: string | null;
  ops: Op[];
}

export interface RejectMessage {
  t: "reject";
  id: string;
  reason: string;
  cells: Cell[];
}

/** One variable, for this page: a frame as a `table` of cells, anything else drawn by the server as
 * `text`. `page`, `pages` and `offset` say what it shows. */
export interface VarsView {
  t: "vars.view";
  /** Of the request this answers. */
  id: number;
  name: string;
  /** The drawing: text with ANSI colour codes, in the 16 standard colours. */
  text: string;
  /** One line in place of the drawing: the kernel is busy, the variable is gone. */
  error: string | null;
  page: number;
  pages: number;
  offset: number;
  /** How many columns of a frame or an array are on show. */
  shown: number;
  column_count: number;
  /** A pandas or polars frame, or a pandas Series. */
  table: FrameTable | null;
}

export interface Completion {
  /** Replaces the code from `start` to `end`. */
  text: string;
  /** IPython's kind: "function", "instance", "module", "keyword", "path", ... */
  type: string | null;
  /** "(a, b=1)" for a function, when IPython knows it. */
  signature: string | null;
}

/** What the kernel offers at the cursor. Empty when it cannot answer now. Positions in code points. */
export interface CompleteReply {
  t: "complete";
  /** Of the request this answers. */
  id: number;
  start: number;
  end: number;
  matches: Completion[];
}

/** What the kernel knows about the name at the cursor. */
export interface InspectReply {
  t: "inspect";
  /** Of the request this answers. */
  id: number;
  found: boolean;
  /** IPython's text: signature, docstring, type; with ANSI colour codes. */
  text: string;
}

export type ServerMessage =
  | Snapshot
  | OpsMessage
  | RejectMessage
  | { t: "runtime"; runtime: Runtime }
  | { t: "agent.state"; agent: AgentState }
  | { t: "agent.turn"; turn: Turn }
  | { t: "agent.turns"; turns: Turn[] }
  | { t: "agent.delta"; turn: string; field: "answer" | "thinking"; text: string }
  | { t: "agent.tool"; turn: string; call: ToolCall }
  | { t: "context.report"; report: ContextReport }
  | VarsView
  | VarsSummary
  | WidgetNews
  | DebugAnswer
  | { t: "error"; message: string }
  | CompleteReply
  | InspectReply;

// ---------------------------------------------------------------- HTTP

/** One folder or file of the served folder (quire.files.FolderEntry). */
export interface FolderEntry {
  name: string;
  /** Relative to the root, with "/" between the parts. */
  path: string;
  /** "file": any file that is not a notebook. */
  kind: "folder" | "notebook" | "file";
  /** The state of the notebook's kernel, while one runs. */
  kernel: Exclude<KernelState, "off" | "dead"> | null;
}

/** GET /api/files?folder=<path>: the folders and notebooks right in one folder, folders first. */
export interface FolderListing {
  root: string;
  /** "" for the root. */
  folder: string;
  entries: FolderEntry[];
}

// ---------------------------------------------------------------- the terminal's own socket
// The browser sends these as JSON text. The server sends the terminal's output as binary frames, and
// one `TerminalExit` as JSON text when the shell has ended.

export type TerminalMessage =
  | { t: "in"; data: string }
  | { t: "size"; cols: number; rows: number }
  | { t: "end" };

export interface TerminalExit {
  t: "exit";
  /** Negative: the shell was ended by that signal. */
  code: number | null;
}

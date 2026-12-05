/**
 * The live link to one open notebook: one WebSocket, the folded state, and the local source drafts.
 *
 * Typing rule: while a cell has a local draft, the editor's text is the truth. A draft is sent as a
 * `cell.source` op against the cell revision it started from, with at most one op in flight per cell;
 * it disappears as soon as the server holds the same text.
 */

import type {
  ArmRef,
  Attachment,
  BackendId,
  Cell,
  CellKind,
  ClientMessage,
  ClientOp,
  KernelAction,
  PermissionMode,
  RejectMessage,
  ServerMessage,
  VarsViewRequest,
} from "../protocol/types";
import { DebugLink } from "../debugger/link";
import type { VarsSummaryRequest } from "../protocol/table";
import { CellEditors } from "../find/editors";
import { CodeHelp } from "./codeHelp";
import { WidgetLink, isWidgetNews } from "../widgets/link";
import { QUIRE, withArm } from "./ops";
import { type NotebookState, reduce } from "./reducer";

export interface SocketLike {
  send(data: string): void;
  close(): void;
  onopen: (() => void) | null;
  onmessage: ((data: unknown) => void) | null;
  onclose: (() => void) | null;
}
export type SocketFactory = (url: string) => SocketLike;

export type Connection = "connecting" | "open" | "reconnecting";

export interface Notice {
  id: number;
  kind: "error" | "info";
  text: string;
}

export interface ClientView {
  connection: Connection;
  /** Connection attempts that failed since the last snapshot. */
  failures: number;
  state: NotebookState | null;
  /** Local source text not yet held by the server, by cell id. */
  drafts: Readonly<Record<string, string>>;
  notices: readonly Notice[];
}

interface Draft {
  text: string;
  inflight: { id: string; text: string } | null;
  timer: ReturnType<typeof setTimeout> | null;
  waiters: (() => void)[];
}

const TYPING_PAUSE_MS = 150;
const MAX_UNDO = 20; // deleted cells kept to put back
const RETRY_FIRST_MS = 500;
const RETRY_MAX_MS = 8000;

function browserSocket(url: string): SocketLike {
  const ws = new WebSocket(url);
  const socket: SocketLike = {
    send: (data) => ws.send(data),
    close: () => ws.close(),
    onopen: null,
    onmessage: null,
    onclose: null,
  };
  ws.onopen = () => socket.onopen?.();
  ws.onmessage = (event) => socket.onmessage?.(event.data);
  ws.onclose = () => socket.onclose?.();
  return socket;
}

export function newCellId(): string {
  return crypto.randomUUID().replaceAll("-", "").slice(0, 12);
}

export class NotebookClient {
  private socket: SocketLike | null = null;
  private open = false;
  private stopped = false;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly drafts = new Map<string, Draft>();
  private readonly listeners = new Set<() => void>();
  private editing: string | null = null;
  /** The cell last cut or copied in this tab. */
  private clipboard: Cell | null = null;
  /** The cells deleted in this tab, oldest first, with where each one was: `undoDelete` puts the last back. */
  private deleted: { cell: Cell; index: number }[] = [];
  private counter = 0;
  /** The characters that fit on a line of output in this page. It goes with every run: the kernel lays
   * its text out to it. Null: not measured yet. */
  outputColumns: number | null = null;
  /** Requests to draw a variable sent so far: each gets the next number. */
  private views = 0;
  private view: ClientView = { connection: "connecting", failures: 0, state: null, drafts: {}, notices: [] };
  /** The kernel's widget models (ipywidgets). Their news is not notebook state: it goes here. */
  readonly widgets = new WidgetLink({
    post: (message) => this.act(message),
    notify: (text) => this.notify("error", text),
  });
  /** The open editors of this notebook's cells, for its find bar. Each open notebook has its own. */
  readonly editors = new CellEditors();
  /** Completion and docs from the live kernel, for the code editors. Answers go to this page only. */
  readonly codeHelp = new CodeHelp({
    send: (message) => this.send(message),
    kernel: () => this.view.state?.runtime.kernel.state ?? null,
  });
  /** The breakpoints of this page, the debug session, and the questions about the paused code. */
  readonly debug = new DebugLink({ post: (message) => this.act(message), flush: (cellId) => this.flushed(cellId) });

  constructor(
    private readonly url: string,
    private readonly createSocket: SocketFactory = browserSocket,
  ) {}

  // ---- store ----
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getView = (): ClientView => this.view;

  private publish(change: Partial<ClientView> = {}): void {
    const drafts: Record<string, string> = {};
    for (const [id, draft] of this.drafts) drafts[id] = draft.text;
    const same =
      Object.keys(drafts).length === Object.keys(this.view.drafts).length &&
      Object.entries(drafts).every(([id, text]) => this.view.drafts[id] === text);
    this.view = { ...this.view, ...change, drafts: same ? this.view.drafts : drafts };
    for (const listener of this.listeners) listener();
  }

  // ---- connection ----
  start(): void {
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    if (this.retryTimer !== null) clearTimeout(this.retryTimer);
    // Text typed just now goes out first: the socket sends what it was given before it closes.
    for (const cellId of [...this.drafts.keys()]) this.flush(cellId);
    for (const draft of this.drafts.values()) if (draft.timer !== null) clearTimeout(draft.timer);
    this.socket?.close();
  }

  private connect(): void {
    const socket = this.createSocket(this.url);
    this.socket = socket;
    socket.onopen = () => {
      this.open = true;
      this.publish({ connection: "open" });
    };
    socket.onmessage = (data) => this.receive(data);
    socket.onclose = () => {
      if (this.socket !== socket) return;
      this.open = false;
      this.socket = null;
      this.debug.disconnected();
      if (this.stopped) return;
      const failures = this.view.failures + 1;
      this.publish({ connection: "reconnecting", failures });
      const delay = Math.min(RETRY_MAX_MS, RETRY_FIRST_MS * 2 ** (failures - 1));
      this.retryTimer = setTimeout(() => this.connect(), delay);
    };
  }

  private receive(data: unknown): void {
    let message: ServerMessage;
    let state: NotebookState;
    try {
      if (typeof data !== "string") throw new Error("the server sent a binary frame");
      message = JSON.parse(data) as ServerMessage;
      if (message.t === "error") {
        this.notify("error", message.message);
        return;
      }
      if (isWidgetNews(message)) {
        this.widgets.receive(message);
        return;
      }
      if (message.t === "complete" || message.t === "inspect") {
        this.codeHelp.receive(message);
        return;
      }
      if (message.t === "debug.vars" || message.t === "debug.eval") {
        this.debug.receive(message);
        return;
      }
      state = reduce(this.view.state, message);
      if (message.t === "snapshot") this.widgets.reset(message.widgets, message.widgets_closed);
    } catch (error) {
      // Out of sync: drop the socket. The reconnect brings a fresh snapshot.
      this.notify("error", `Lost sync with the server (${String(error)}). Reloading the notebook.`);
      this.socket?.close();
      return;
    }
    this.view = { ...this.view, state };
    if (message.t === "snapshot" || message.t === "runtime") this.debug.follow(state);
    if (message.t === "snapshot") this.afterSnapshot();
    else if (message.t === "ops" && message.actor === state.conn && message.ack !== null) this.acked(message.ack);
    else if (message.t === "reject") this.rejected(message);
    this.publish();
  }

  private send(message: ClientMessage): boolean {
    if (this.socket === null || !this.open) return false;
    this.socket.send(JSON.stringify(message));
    return true;
  }

  /** Sends a message the user asked for; says so when the server cannot be reached. False: it was not sent. */
  private act(message: ClientMessage): boolean {
    const sent = this.send(message);
    if (!sent) this.notify("error", "Not connected to the server. Try again in a moment.");
    return sent;
  }

  // ---- notices ----
  notify(kind: Notice["kind"], text: string): void {
    if (this.view.notices.some((notice) => notice.text === text)) return;
    this.counter += 1;
    this.publish({ notices: [...this.view.notices, { id: this.counter, kind, text }] });
  }

  dismiss(id: number): void {
    this.publish({ notices: this.view.notices.filter((notice) => notice.id !== id) });
  }

  // ---- source drafts ----
  private cell(id: string): Cell | undefined {
    return this.view.state?.cells.find((cell) => cell.id === id);
  }

  hasDraft(cellId: string): boolean {
    return this.drafts.has(cellId);
  }

  /** The text to show for a cell: the local draft when there is one. */
  sourceOf(cell: Cell): string {
    return this.drafts.get(cell.id)?.text ?? cell.source;
  }

  /** The user typed in a cell. */
  editSource(cellId: string, text: string): void {
    const cell = this.cell(cellId);
    if (cell === undefined) return;
    let draft = this.drafts.get(cellId);
    if (draft === undefined) {
      if (text === cell.source) return;
      draft = { text, inflight: null, timer: null, waiters: [] };
      this.drafts.set(cellId, draft);
    } else {
      draft.text = text;
    }
    if (draft.timer !== null) clearTimeout(draft.timer);
    draft.timer = setTimeout(() => {
      this.flush(cellId);
      this.publish();
    }, TYPING_PAUSE_MS);
    this.publish();
  }

  private settle(cellId: string, draft: Draft): void {
    if (draft.timer !== null) clearTimeout(draft.timer);
    this.drafts.delete(cellId);
    for (const waiter of draft.waiters) waiter();
  }

  /** Sends the draft now, unless an op for this cell is still in flight. */
  private flush(cellId: string): void {
    const draft = this.drafts.get(cellId);
    if (draft === undefined) return;
    if (draft.timer !== null) clearTimeout(draft.timer);
    draft.timer = null;
    if (draft.inflight !== null) return;
    const cell = this.cell(cellId);
    if (cell === undefined || draft.text === cell.source) {
      this.settle(cellId, draft);
      return;
    }
    const id = this.nextId();
    const op: ClientOp = { type: "cell.source", id: cellId, source: draft.text };
    if (this.send({ t: "op", id, ops: [op], base: { [cellId]: cell.rev } })) {
      draft.inflight = { id, text: draft.text };
    }
  }

  private acked(ack: string): void {
    for (const [cellId, draft] of this.drafts) {
      if (draft.inflight?.id !== ack) continue;
      draft.inflight = null;
      this.flush(cellId);
      return;
    }
  }

  private rejected(message: RejectMessage): void {
    for (const [cellId, draft] of this.drafts) {
      if (draft.inflight?.id === message.id) this.settle(cellId, draft);
    }
    this.notify("error", `The server did not apply an edit: ${message.reason}. The cell shows the server's version.`);
  }

  private afterSnapshot(): void {
    this.view = { ...this.view, failures: 0 };
    for (const [cellId, draft] of [...this.drafts]) {
      draft.inflight = null; // the old socket is gone: nobody knows if that op arrived
      if (this.cell(cellId) === undefined) {
        this.settle(cellId, draft);
        this.notify("error", "A cell you were editing no longer exists on the server.");
      } else {
        this.flush(cellId);
      }
    }
    if (this.editing !== null && this.cell(this.editing) !== undefined) {
      this.send({ t: "lease", cell: this.editing, held: true });
    }
  }

  /** Resolves once the server holds the cell's local text (or the draft was dropped). */
  private flushed(cellId: string): Promise<void> {
    this.flush(cellId);
    const draft = this.drafts.get(cellId);
    if (draft === undefined) return Promise.resolve();
    return new Promise((resolve) => draft.waiters.push(resolve));
  }

  private nextId(): string {
    this.counter += 1;
    return `${this.view.state?.conn ?? "c"}-${this.counter}`;
  }

  // ---- what the user can do ----
  /** The user's cursor entered (cell id) or left (null) a cell editor: Claude may not edit a held cell. */
  setEditing(cellId: string | null): void {
    if (cellId === this.editing) return;
    if (this.editing !== null) {
      this.flush(this.editing);
      this.send({ t: "lease", cell: this.editing, held: false });
    }
    this.editing = cellId;
    if (cellId !== null) this.send({ t: "lease", cell: cellId, held: true });
    this.publish();
  }

  /** The editor of this cell lost the focus or went away. */
  stopEditing(cellId: string): void {
    if (this.editing === cellId) this.setEditing(null);
  }

  private edit(ops: ClientOp[], base: Record<string, number> = {}): void {
    this.act({ t: "op", id: this.nextId(), ops, base });
  }

  /**
   * Inserts an empty cell and returns its id at once; the cell appears when the server echoes it.
   * With `arm`, the cell belongs to that arm: `index` must be among the arm's cells.
   */
  insertCell(index: number, kind: CellKind, source = "", arm: ArmRef | null = null): string {
    const cell: Cell = {
      id: newCellId(),
      kind,
      source,
      outputs: [],
      execution_count: null,
      metadata: arm === null ? {} : { [QUIRE]: { arm } },
      attachments: null,
      rev: 0,
      out_rev: 0,
    };
    this.edit([{ type: "cell.insert", index, cell }]);
    return cell.id;
  }

  /** The cell as the user sees it now: with the text typed since the server last heard of it. */
  private held(cellId: string): { cell: Cell; index: number } | null {
    const index = this.view.state?.cells.findIndex((cell) => cell.id === cellId) ?? -1;
    const cell = this.view.state?.cells[index];
    return cell === undefined ? null : { cell: { ...cell, source: this.sourceOf(cell) }, index };
  }

  deleteCell(cellId: string): void {
    const at = this.held(cellId);
    if (at !== null) {
      this.deleted.push(at);
      if (this.deleted.length > MAX_UNDO) this.deleted.shift();
    }
    const draft = this.drafts.get(cellId);
    if (draft !== undefined) this.settle(cellId, draft);
    this.edit([{ type: "cell.delete", id: cellId }]);
  }

  /**
   * Puts back the cell deleted last in this tab, where it was. Returns its id, or null when there is none.
   * `home` says where it goes when its old place no longer fits (a block of arms came or went).
   */
  undoDelete(home: (cell: Cell, index: number) => { cell: Cell; index: number } = (cell, index) => ({ cell, index })): string | null {
    const last = this.deleted.pop();
    if (last === undefined) {
      this.notify("info", "No deleted cell to put back.");
      return null;
    }
    const { cell, index } = home(last.cell, Math.min(last.index, this.view.state?.cells.length ?? 0));
    this.edit([{ type: "cell.insert", index, cell }]);
    return cell.id;
  }

  /** The kind of the cell that a paste would insert, or null when nothing was cut or copied. */
  get clipboardKind(): CellKind | null {
    return this.clipboard?.kind ?? null;
  }

  copyCell(cellId: string): void {
    this.clipboard = this.held(cellId)?.cell ?? this.clipboard;
  }

  cutCell(cellId: string): void {
    this.copyCell(cellId);
    this.deleteCell(cellId);
  }

  /**
   * Inserts a copy of the cut or copied cell, outputs included. Returns its id, or null when there is none.
   * The copy belongs to `arm`, or to no arm, whatever the cell it was copied from belonged to.
   */
  pasteCell(index: number, arm: ArmRef | null = null): string | null {
    if (this.clipboard === null) {
      this.notify("info", "Nothing to paste. Cut or copy a cell first.");
      return null;
    }
    const cell: Cell = withArm({ ...this.clipboard, id: newCellId(), rev: 0, out_rev: 0 }, arm);
    this.edit([{ type: "cell.insert", index, cell }]);
    return cell.id;
  }

  moveCell(cellId: string, index: number): void {
    this.edit([{ type: "cell.move", id: cellId, index }]);
  }

  async setKind(cellId: string, kind: CellKind): Promise<void> {
    await this.flushed(cellId);
    const cell = this.cell(cellId);
    if (cell === undefined || cell.kind === kind) return;
    this.edit([{ type: "cell.kind", id: cellId, kind }], { [cellId]: cell.rev });
  }

  /** Sets one of Quire's cell flags; `null` removes it. */
  setFlag(cellId: string, key: "pinned" | "hidden" | "collapsed" | "folded", value: true | null): void {
    this.edit([{ type: "cell.meta", id: cellId, patch: { [key]: value } }]);
  }

  clearOutputs(cellIds: string[]): void {
    if (cellIds.length > 0) this.edit(cellIds.map((id) => ({ type: "out.clear", id })));
  }

  async run(cellIds: string[]): Promise<void> {
    await Promise.all(cellIds.map((id) => this.flushed(id)));
    this.act({ t: "exec", cells: cellIds, ...(this.outputColumns !== null && { columns: this.outputColumns }) });
  }

  /** Runs one code cell under the debugger, with this page's breakpoints: the kernel sets them on the code
   * the server holds, so the cells they are in are sent first. */
  async debugCell(cellId: string): Promise<void> {
    const breakpoints = this.debug.breakpoints.all();
    await Promise.all([cellId, ...Object.keys(breakpoints)].map((id) => this.flushed(id)));
    const columns = this.outputColumns === null ? {} : { columns: this.outputColumns };
    this.act({ t: "debug.start", cell: cellId, breakpoints, ...columns });
  }

  /** Starts a turn from an agent cell: the prompt is the cell's source. */
  async askFromCell(cellId: string): Promise<void> {
    await this.flushed(cellId);
    this.act({ t: "agent.ask", cell: cellId, prompt: "" });
  }

  /** A follow-up to an agent cell: a new agent cell right below it, asked at once. Returns the new cell's id. */
  replyBelow(cellId: string, prompt: string): string | null {
    const index = this.view.state?.cells.findIndex((cell) => cell.id === cellId) ?? -1;
    if (index === -1) return null;
    const id = this.insertCell(index + 1, "agent", prompt);
    void this.askFromCell(id);
    return id;
  }

  askFromPanel(prompt: string, attachments: Attachment[] = []): void {
    this.act({ t: "agent.ask", cell: null, prompt, attachments });
  }

  kernel(action: KernelAction): void {
    this.act({ t: "kernel", action });
  }

  async save(overwrite = false): Promise<void> {
    await Promise.all([...this.drafts.keys()].map((id) => this.flushed(id)));
    this.act({ t: "save", overwrite });
  }

  reload(): void {
    for (const [cellId, draft] of [...this.drafts]) this.settle(cellId, draft);
    this.act({ t: "reload" });
  }

  interruptAgent(): void {
    this.act({ t: "agent.interrupt" });
  }

  answerPermission(request: string, allow: boolean, message: string | null): void {
    this.act({ t: "agent.permission", request, allow, message });
  }

  setMode(mode: PermissionMode): void {
    this.act({ t: "agent.mode", mode });
  }

  /** The Claude model from the next turn on; null = the default of the user's Claude Code. */
  setModel(model: string | null): void {
    this.act({ t: "agent.model", model });
  }

  /** Run the open chat on another agent. A chat with turns keeps its agent: a new chat opens. */
  setBackend(backend: BackendId): void {
    this.act({ t: "agent.backend", backend });
  }

  /** A new, empty chat with a new Claude session. The chat that was open stays in the list. */
  newChat(): void {
    this.act({ t: "agent.new" });
  }

  /** Opens an earlier chat of this notebook: its timeline comes back and Claude resumes it. */
  openChat(chat: string): void {
    this.act({ t: "agent.chat", chat });
  }

  checkpoint(turn: string, action: "keep" | "undo", cells: string[] | null = null, force = false): void {
    this.act({ t: "checkpoint", turn, action, cells, force });
  }

  /**
   * Asks the server to draw one variable of the kernel: the answer arrives as `state.drawing`, with the
   * number this returns. Null when the server cannot be reached now: nothing was asked.
   */
  viewVariable(ask: Omit<VarsViewRequest, "t" | "id">): number | null {
    this.views += 1;
    return this.send({ t: "vars.view", id: this.views, ...ask }) ? this.views : null;
  }

  /** Asks the kernel to summarise one column of a frame: the answer arrives as `state.summary`. Numbered
   * like `viewVariable`; null when the server cannot be reached now. */
  summariseColumn(ask: Omit<VarsSummaryRequest, "t" | "id">): number | null {
    this.views += 1;
    return this.send({ t: "vars.summary", id: this.views, ...ask }) ? this.views : null;
  }

  /**
   * Decides about a block of arms. `stop`: one arm, or all of them without `arm`. `keep`: that arm's
   * cells and variables become the notebook's, the other arms go. `discard`: the whole block goes.
   */
  arms(action: "stop" | "keep" | "discard", group: string, arm: string | null = null): void {
    this.act({ t: "arms", action, group, arm });
  }

  /** Makes a block of two empty arms below a cell, with no agent. Returns the block's id. */
  newArms(cell: string | null): string {
    const group = newCellId().slice(0, 8);
    this.act({ t: "arms", action: "new", group, cell });
    return group;
  }

  addArm(group: string): void {
    this.act({ t: "arms", action: "add", group });
  }

  /** Names a block of arms, or one arm of it. */
  renameArms(group: string, arm: string | null, title: string): void {
    this.act({ t: "arms", action: "rename", group, arm, title });
  }
}

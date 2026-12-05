/**
 * The page's side of the debugger, one per open notebook (NotebookClient.debug): the breakpoints, the
 * session the server reports in its runtime state, the frame the user looks at, and the questions about
 * the paused code (variables, expressions), each answered to this page only.
 */

import type { ClientMessage, DebugAnswer, DebugState, DebugStep, DebugVariable } from "../protocol/types";
import type { NotebookState } from "../sync/reducer";
import { BreakpointStore, type Lines } from "./breakpoints";

export interface DebugHost {
  /** Sends a message; false when the server cannot be reached now. */
  post(message: ClientMessage): boolean;
  /** Resolves once the server holds the cell's text as the page shows it. */
  flush(cellId: string): Promise<void>;
}

/** What the debugger panes and the cells show: the session, and the frame chosen in it. */
export interface DebugView {
  session: DebugState | null;
  /** Index into `session.frames`: 0, the innermost frame, at each stop. */
  frame: number;
}

/** A line to mark in a cell, or in a file that is not a cell. */
export interface Place {
  cell: string | null;
  file: string | null;
  line: number;
  /** Changes at each stop and at each other frame chosen: the place is then scrolled into view. */
  key: string;
}

export interface Answer<T> {
  value: T | null;
  error: string | null;
}

const NOT_SENT = "Not connected to the server. Try again in a moment.";

export function placeOf(view: DebugView): Place | null {
  const frame = view.session?.paused === true ? view.session.frames[view.frame] : undefined;
  if (frame === undefined || view.session === null) return null;
  return { cell: frame.cell, file: frame.file, line: frame.line, key: `${view.session.stop}:${view.frame}` };
}

/** One line about the session, for the pane's head and for a screen reader. */
export function sessionText(session: DebugState | null, cellName: (cellId: string) => string): string {
  if (session === null) return "No cell is running under the debugger.";
  if (!session.paused) return `Running ${cellName(session.cell)} under the debugger…`;
  const frame = session.frames[0];
  const why = session.reason === "breakpoint" ? "at a breakpoint" : "after a step";
  if (frame === undefined) return `Paused ${why}.`;
  const where = frame.cell !== null ? cellName(frame.cell) : fileName(frame.file ?? "?");
  return `Paused ${why} in ${where}, line ${frame.line}.`;
}

export function fileName(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1);
}

export class DebugLink {
  readonly breakpoints = new BreakpointStore();
  private view: DebugView = { session: null, frame: 0 };
  /** The breakpoints of the session as last taken from the server, by cell: a change there is taken again. */
  private taken = new Map<string, string>();
  private readonly listeners = new Set<() => void>();
  private requests = 0;
  private readonly waiting = new Map<number, { kind: DebugAnswer["t"]; resolve(answer: DebugAnswer): void }>();

  constructor(private readonly host: DebugHost) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getView = (): DebugView => this.view;

  private publish(view: DebugView): void {
    this.view = view;
    for (const listener of this.listeners) listener();
  }

  /** The server's runtime state changed: the session may have stopped elsewhere, or ended. */
  follow(state: NotebookState): void {
    const session = state.runtime.debug;
    if (session === null) this.taken.clear();
    // Breakpoints set in another tab during the session become this page's too.
    for (const [cellId, lines] of Object.entries(session?.breakpoints ?? {})) {
      const key = lines.join(",");
      if (this.taken.get(cellId) === key) continue;
      this.taken.set(cellId, key);
      const cell = state.cells.find((each) => each.id === cellId);
      if (cell !== undefined) this.breakpoints.set(cellId, lines, cell.source);
    }
    if (JSON.stringify(session) === JSON.stringify(this.view.session)) return;
    const frame = session !== null && session.stop === this.view.session?.stop ? this.view.frame : 0;
    this.publish({ session, frame: Math.min(frame, Math.max(0, (session?.frames.length ?? 1) - 1)) });
  }

  /** Looks at another frame of the paused code: its cell and line are marked, its variables shown. */
  chooseFrame(index: number): void {
    if (index !== this.view.frame && this.view.session?.frames[index] !== undefined) {
      this.publish({ ...this.view, frame: index });
    }
  }

  /** The user set or cleared a breakpoint. A running session gets the cell's new lines at once. */
  setLines(cellId: string, lines: Lines, text: string): void {
    this.breakpoints.set(cellId, lines, text);
    if (this.view.session !== null) void this.send(cellId);
  }

  private async send(cellId: string): Promise<void> {
    await this.host.flush(cellId); // the kernel sets them on the code the server holds
    this.host.post({ t: "debug.breakpoints", cell: cellId, lines: [...this.breakpoints.get(cellId)] });
  }

  step(action: DebugStep): void {
    this.host.post({ t: "debug.step", action });
  }

  /** The scopes of a frame (`frame`), or the children of a scope or a variable (`ref`). */
  variables(ask: { frame: number } | { ref: number }): Promise<Answer<DebugVariable[]>> {
    const frame = "frame" in ask ? ask.frame : null;
    const ref = "ref" in ask ? ask.ref : null;
    return this.ask("debug.vars", (id) => ({ t: "debug.vars", id, frame, ref })).then((answer) =>
      answer.t === "debug.vars" && answer.error === null
        ? { value: answer.variables, error: null }
        : { value: null, error: answer.error },
    );
  }

  evaluate(frame: number, expression: string): Promise<Answer<DebugVariable>> {
    return this.ask("debug.eval", (id) => ({ t: "debug.eval", id, frame, expression })).then((answer) =>
      answer.t === "debug.eval" ? { value: answer.result, error: answer.error } : { value: null, error: answer.error },
    );
  }

  private ask(kind: DebugAnswer["t"], message: (id: number) => ClientMessage): Promise<DebugAnswer> {
    this.requests += 1;
    const id = this.requests;
    if (!this.host.post(message(id))) return Promise.resolve(failed(kind, id, NOT_SENT));
    return new Promise((resolve) => this.waiting.set(id, { kind, resolve }));
  }

  /** An answer from the server, to a question of this page. */
  receive(answer: DebugAnswer): void {
    this.waiting.get(answer.id)?.resolve(answer);
    this.waiting.delete(answer.id);
  }

  /** The socket closed: the questions in flight get no answer. */
  disconnected(): void {
    for (const [id, { kind, resolve }] of this.waiting) resolve(failed(kind, id, NOT_SENT));
    this.waiting.clear();
  }
}

function failed(kind: DebugAnswer["t"], id: number, error: string): DebugAnswer {
  return kind === "debug.vars" ? { t: kind, id, variables: [], error } : { t: kind, id, result: null, error };
}

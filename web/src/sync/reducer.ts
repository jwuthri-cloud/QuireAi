/** The notebook state held in the browser: a pure fold over the server's messages. */

import type {
  AgentState,
  Cell,
  ContextReport,
  Runtime,
  ServerMessage,
  ToolCall,
  Turn,
  VarsView,
} from "../protocol/types";
import type { VarsSummary } from "../protocol/table";
import { isWidgetNews } from "../widgets/link";
import { applyOps } from "./ops";

export interface NotebookState {
  /** This connection's id: `ops.actor` equals it for our own edits. */
  conn: string;
  rev: number;
  path: string;
  cells: Cell[];
  runtime: Runtime;
  agent: AgentState;
  /** The turns of the open chat. */
  turns: Turn[];
  /** The work of the arms: one turn each. They are not part of any chat. */
  arm_turns: Turn[];
  /** The context packet of each turn, by turn id. */
  reports: Readonly<Record<string, ContextReport>>;
  /** The variable the server drew last for this page (the Variables pane). */
  drawing: VarsView | null;
  /** The summary of a frame's column the kernel made last for this page. */
  summary: VarsSummary | null;
}

/** A message arrived that the current state cannot take: the client must ask for a new snapshot. */
export class SyncError extends Error {}

/** Changes one turn, of the chat or of an arm. */
function updateTurn(state: NotebookState, id: string, change: (turn: Turn) => Turn): NotebookState {
  for (const list of ["turns", "arm_turns"] as const) {
    const index = state[list].findIndex((turn) => turn.id === id);
    const turn = state[list][index];
    if (turn !== undefined) return { ...state, [list]: state[list].with(index, change(turn)) };
  }
  throw new SyncError(`no turn with id '${id}'`);
}

function upsert<T extends { id: string }>(items: T[], item: T): T[] {
  const index = items.findIndex((existing) => existing.id === item.id);
  return index === -1 ? [...items, item] : items.with(index, item);
}

function withTool(turn: Turn, call: ToolCall): Turn {
  return { ...turn, tools: upsert(turn.tools, call) };
}

export function reduce(state: NotebookState | null, message: ServerMessage): NotebookState {
  if (message.t === "snapshot") {
    // The kernel's widget models are not notebook state: the widget link takes them (widgets/link.ts).
    const { t: _t, widgets: _widgets, widgets_closed: _closed, ...snapshot } = message;
    // Reports and the drawing are not part of a snapshot; those of the same notebook stay across a reconnect.
    const kept = state?.path === message.path ? state : null;
    return { ...snapshot, reports: kept?.reports ?? {}, drawing: kept?.drawing ?? null, summary: kept?.summary ?? null };
  }
  if (state === null) throw new SyncError(`'${message.t}' arrived before the first snapshot`);
  if (isWidgetNews(message)) return state; // for the widget link, like the models of a snapshot
  switch (message.t) {
    case "ops":
      return { ...state, rev: message.rev, cells: applyOps(state.cells, message.ops) };
    case "reject": {
      const current = new Map(message.cells.map((cell) => [cell.id, cell]));
      return { ...state, cells: state.cells.map((cell) => current.get(cell.id) ?? cell) };
    }
    case "runtime":
      return { ...state, runtime: message.runtime };
    case "agent.state":
      return { ...state, agent: message.agent };
    case "agent.turn": {
      const list = message.turn.arm === null ? "turns" : "arm_turns";
      return { ...state, [list]: upsert(state[list], message.turn) };
    }
    case "agent.turns": {
      // Another chat is open: its turns replace the timeline, and the context reports of the others go.
      const kept = new Set(message.turns.map((turn) => turn.id));
      const reports = Object.fromEntries(Object.entries(state.reports).filter(([id]) => kept.has(id)));
      return { ...state, turns: message.turns, reports };
    }
    case "agent.delta":
      return updateTurn(state, message.turn, (turn) => ({
        ...turn,
        [message.field]: turn[message.field] + message.text,
      }));
    case "agent.tool":
      return updateTurn(state, message.turn, (turn) => withTool(turn, message.call));
    case "context.report":
      return { ...state, reports: { ...state.reports, [message.report.turn]: message.report } };
    case "vars.view":
      // Answers can overtake each other: the answer to an older request never replaces a newer one.
      return state.drawing !== null && message.id < state.drawing.id ? state : { ...state, drawing: message };
    case "vars.summary":
      return state.summary !== null && message.id < state.summary.id ? state : { ...state, summary: message };
    case "debug.vars":
    case "debug.eval": // answers to one page's questions: the debug link takes them (debugger/link.ts)
    case "error":
      return state;
    case "complete":
    case "inspect":
      return state; // for the editor that asked (sync/codeHelp.ts)
  }
}

/** The latest turn asked from each agent cell, by cell id. */
export function turnsByCell(turns: readonly Turn[]): Map<string, Turn> {
  const latest = new Map<string, Turn>();
  for (const turn of turns) if (turn.cell !== null) latest.set(turn.cell, turn);
  return latest;
}

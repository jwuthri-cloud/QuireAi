/** The notebook state held in the browser: a pure fold over the server's messages. */

import type {
  AgentState,
  Cell,
  ContextReport,
  Runtime,
  ServerMessage,
  ToolCall,
  Turn,
} from "../protocol/types";
import { applyOps } from "./ops";

export interface NotebookState {
  /** This connection's id: `ops.actor` equals it for our own edits. */
  conn: string;
  rev: number;
  path: string;
  cells: Cell[];
  runtime: Runtime;
  agent: AgentState;
  turns: Turn[];
  /** The context packet of each turn, by turn id. */
  reports: Readonly<Record<string, ContextReport>>;
}

/** A message arrived that the current state cannot take: the client must ask for a new snapshot. */
export class SyncError extends Error {}

function updateTurn(state: NotebookState, id: string, change: (turn: Turn) => Turn): NotebookState {
  const index = state.turns.findIndex((turn) => turn.id === id);
  const turn = state.turns[index];
  if (turn === undefined) throw new SyncError(`no turn with id '${id}'`);
  return { ...state, turns: state.turns.with(index, change(turn)) };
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
    const { t: _t, ...snapshot } = message;
    // Reports are not part of a snapshot; those of the same notebook stay valid across a reconnect.
    return { ...snapshot, reports: state?.path === message.path ? state.reports : {} };
  }
  if (state === null) throw new SyncError(`'${message.t}' arrived before the first snapshot`);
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
    case "agent.turn":
      return { ...state, turns: upsert(state.turns, message.turn) };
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
    case "error":
      return state;
  }
}

/** The latest turn asked from each agent cell, by cell id. */
export function turnsByCell(turns: readonly Turn[]): Map<string, Turn> {
  const latest = new Map<string, Turn>();
  for (const turn of turns) if (turn.cell !== null) latest.set(turn.cell, turn);
  return latest;
}

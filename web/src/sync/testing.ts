/** Builders shared by the sync tests. */

import type { AgentState, Cell, Runtime, Snapshot, Turn } from "../protocol/types";

export function makeCell(id: string, extra: Partial<Cell> = {}): Cell {
  return {
    id,
    kind: "code",
    source: "",
    outputs: [],
    execution_count: null,
    metadata: {},
    attachments: null,
    rev: 0,
    out_rev: 0,
    ...extra,
  };
}

export const RUNTIME: Runtime = {
  kernel: { state: "off", python: null, label: null, source: null, error: null, rich: null, debugger: null },
  variables: [],
  running: null,
  queued: [],
  arms: [],
  stale: [],
  dirty: false,
  external_change: false,
  debug: null,
};

export const AGENT: AgentState = {
  available: true,
  reason: null,
  mode: "ask",
  model: null,
  model_choice: null,
  login: null,
  busy: false,
  context_used: null,
  context_max: null,
  session_turns: 0,
  chat: null,
  chats: [],
  backend: "claude",
  backends: [
    {
      id: "claude",
      label: "Claude",
      available: true,
      reason: null,
      models: [
        { value: null, label: "Default model" },
        { value: "opus", label: "Opus" },
      ],
    },
    {
      id: "codex",
      label: "Codex",
      available: false,
      reason: "Codex is not installed on this machine: the `codex` command was not found.",
      models: [],
    },
  ],
};

export function makeTurn(id: string, extra: Partial<Turn> = {}): Turn {
  return {
    id,
    cell: null,
    arm: null,
    prompt: "why?",
    attachments: [],
    status: "running",
    answer: "",
    thinking: "",
    tools: [],
    permission: null,
    error: null,
    checkpoint: { cells: [], kernel: { ran: [], scratch: 0, new: [], rebound: [] } },
    usage: null,
    context_tokens: null,
    started_at: 0,
    seconds: null,
    ...extra,
  };
}

export function makeSnapshot(cells: Cell[], extra: Partial<Snapshot> = {}): Snapshot {
  return {
    t: "snapshot",
    conn: "me",
    rev: 0,
    path: "nb.ipynb",
    cells,
    runtime: RUNTIME,
    agent: AGENT,
    turns: [],
    arm_turns: [],
    widgets: [],
    widgets_closed: [],
    ...extra,
  };
}

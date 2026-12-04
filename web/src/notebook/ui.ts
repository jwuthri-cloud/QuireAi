/** View state that is not part of the notebook: selection, mode, open overlays. */

import { createContext, useContext } from "react";
import type { Point } from "../editor/CodeEditor";

export type Mode = "command" | "edit";

export interface UiState {
  selected: string | null;
  mode: Mode;
  /** Where the click that started editing landed: the cursor goes there. */
  focusPoint: Point | null;
  palette: boolean;
  /** The system prompt editor is open. */
  prompt: boolean;
  panel: boolean;
  /** The terminal drawer is shown. Its shell runs on the server whether it is shown or not. */
  terminal: boolean;
  /** The turn whose context packet the panel shows open. */
  inspector: string | null;
}

export type UiEvent =
  | { type: "select"; id: string | null }
  | { type: "edit"; id: string; at: Point | null }
  | { type: "command" }
  | { type: "blurred"; id: string }
  | { type: "palette"; open: boolean }
  | { type: "prompt"; open: boolean }
  | { type: "panel"; open: boolean }
  | { type: "terminal"; open: boolean }
  | { type: "inspect"; turn: string | null };

export const INITIAL_UI: UiState = {
  selected: null,
  mode: "command",
  focusPoint: null,
  palette: false,
  prompt: false,
  panel: true,
  terminal: false,
  inspector: null,
};

export function reduceUi(state: UiState, event: UiEvent): UiState {
  switch (event.type) {
    case "select":
      if (state.selected === event.id && state.mode === "command") return state;
      return { ...state, selected: event.id, mode: "command", focusPoint: null };
    case "edit":
      if (state.selected === event.id && state.mode === "edit") return state;
      return { ...state, selected: event.id, mode: "edit", focusPoint: event.at };
    case "command":
      return state.mode === "command" ? state : { ...state, mode: "command", focusPoint: null };
    case "blurred":
      // The editor of the edited cell lost the focus (a click elsewhere): back to command mode.
      if (state.selected !== event.id || state.mode !== "edit") return state;
      return { ...state, mode: "command", focusPoint: null };
    case "palette":
      return { ...state, palette: event.open };
    case "prompt":
      return { ...state, prompt: event.open };
    case "panel":
      return { ...state, panel: event.open };
    case "terminal":
      return { ...state, terminal: event.open };
    case "inspect":
      return { ...state, inspector: event.turn, panel: event.turn === null ? state.panel : true };
  }
}

/** Stable callbacks that any component may call. */
export interface UiActions {
  select(id: string | null): void;
  edit(id: string, at?: Point): void;
  leaveEdit(): void;
  blurred(id: string): void;
  inspect(turn: string | null): void;
  setPalette(open: boolean): void;
  setPromptEditor(open: boolean): void;
  /** Runs a command by id, as the keyboard and the palette do. With `cell`, on that cell instead of the selection. */
  run(command: string, cell?: string): void;
}

export const UiActionsContext = createContext<UiActions | null>(null);

export function useUiActions(): UiActions {
  const actions = useContext(UiActionsContext);
  if (actions === null) throw new Error("useUiActions needs a UiActionsContext provider above it");
  return actions;
}

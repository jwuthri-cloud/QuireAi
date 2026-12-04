/** View state that is not part of the notebook: selection, mode, open overlays. */

import { createContext, useContext } from "react";
import type { Point } from "../editor/CodeEditor";
import type { Tabs } from "./arms";

export type Mode = "command" | "edit";
/** The tabs of the drawer under the notebook. */
export type DrawerTab = "terminal" | "variables";

export interface UiState {
  selected: string | null;
  mode: Mode;
  /** Where the click that started editing landed: the cursor goes there. */
  focusPoint: Point | null;
  palette: boolean;
  /** The system prompt editor is open. */
  prompt: boolean;
  /** The find bar is shown. */
  find: boolean;
  panel: boolean;
  /** The open tab of the drawer under the notebook, or null when the drawer is closed. */
  drawer: DrawerTab | null;
  /** The outline is shown, on the left of the notebook. */
  outline: boolean;
  /** The turn whose context packet the panel shows open. */
  inspector: string | null;
  /** The open tab of each block of arms. */
  tabs: Tabs;
}

export type UiEvent =
  | { type: "select"; id: string | null }
  | { type: "edit"; id: string; at: Point | null }
  | { type: "command" }
  | { type: "blurred"; id: string }
  | { type: "palette"; open: boolean }
  | { type: "prompt"; open: boolean }
  | { type: "find"; open: boolean }
  | { type: "panel"; open: boolean }
  | { type: "drawer"; tab: DrawerTab | null }
  | { type: "outline"; open: boolean }
  | { type: "inspect"; turn: string | null }
  | { type: "tab"; group: string; arm: string };

export const INITIAL_UI: UiState = {
  selected: null,
  mode: "command",
  focusPoint: null,
  palette: false,
  prompt: false,
  find: false,
  panel: true,
  drawer: null,
  outline: false,
  inspector: null,
  tabs: {},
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
    case "find":
      return { ...state, find: event.open };
    case "panel":
      return { ...state, panel: event.open };
    case "drawer":
      return { ...state, drawer: event.tab };
    case "outline":
      return { ...state, outline: event.open };
    case "inspect":
      return { ...state, inspector: event.turn, panel: event.turn === null ? state.panel : true };
    case "tab":
      return { ...state, tabs: { ...state.tabs, [event.group]: event.arm } };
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
  /** Opens the tab of one arm in its block. */
  showTab(group: string, arm: string): void;
  /** Runs a command by id, as the keyboard and the palette do. With `cell`, on that cell instead of the selection. */
  run(command: string, cell?: string): void;
}

export const UiActionsContext = createContext<UiActions | null>(null);

export function useUiActions(): UiActions {
  const actions = useContext(UiActionsContext);
  if (actions === null) throw new Error("useUiActions needs a UiActionsContext provider above it");
  return actions;
}

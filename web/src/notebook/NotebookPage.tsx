/** One open notebook: connects the sync client, owns the view state and the keyboard. */

import {
  type CSSProperties,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import { flushSync } from "react-dom";
import { Palette } from "../commands/Palette";
import { PromptEditor } from "../panel/PromptEditor";
import { execute } from "../commands/commands";
import { Drawer } from "../drawer/Drawer";
import { rememberDrawer, storedDrawer } from "../drawer/stored";
import type { EditorHandle } from "../editor/CodeEditor";
import type { MentionData } from "../editor/mentions";
import { FindBar, type FindHandle, findHasFocus } from "../find/FindBar";
import { Resizer, rememberSize, storedSize } from "../lib/Resizer";
import { Outline } from "../outline/Outline";
import { cellsOnPage } from "../outline/sections";
import { useSelectionOnPage } from "../outline/useSelectionOnPage";
import { Panel } from "../panel/Panel";
import { NotebookClient } from "../sync/client";
import type { NotebookState } from "../sync/reducer";
import { ClientProvider, useClientView } from "../sync/store";
import { Notebook } from "./Notebook";
import { Banners, Notices } from "./Notices";
import { Toolbar } from "./Toolbar";
import { blockOf, mainCells } from "./arms";
import { TopBar } from "./TopBar";
import { commandKey, globalKey } from "./keyboard";
import { INITIAL_UI, type UiActions, UiActionsContext, type UiState, reduceUi } from "./ui";

const PANEL_KEY = "quire.panel";
const OUTLINE_KEY = "quire.outline";
const PANEL_WIDTH_KEY = "quire.panel.width";
const TERMINAL_HEIGHT_KEY = "quire.terminal.height";
const CHORD_MS = 1000;
const IS_MAC = navigator.userAgent.includes("Mac");

function socketUrl(path: string): string {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${location.host}/ws?path=${encodeURIComponent(path)}`;
}

function initialUi(): UiState {
  try {
    return {
      ...INITIAL_UI,
      panel: localStorage.getItem(PANEL_KEY) !== "hidden",
      drawer: storedDrawer(),
      outline: localStorage.getItem(OUTLINE_KEY) === "shown",
    };
  } catch {
    return INITIAL_UI; // storage blocked: the panel starts open
  }
}

function remember(key: string, open: boolean): void {
  try {
    localStorage.setItem(key, open ? "shown" : "hidden");
  } catch {
    // Storage blocked: the choice lasts for this visit only.
  }
}

function mentionData(state: NotebookState | null): MentionData {
  if (state === null) return { cells: [], variables: [] };
  return {
    // `@3` names a cell outside the arms: a block of arms is one cell.
    cells: mainCells(state.cells).map((cell, index) => ({
      position: index + 1,
      label: `${blockOf(cell) === null ? cell.kind : "arms"} · ${cell.source.split("\n")[0]!.slice(0, 60)}`,
    })),
    variables: state.runtime.variables.map((variable) => ({
      name: variable.name,
      label: variable.shape === null ? variable.type : `${variable.type} (${variable.shape})`,
    })),
  };
}

function Waiting({ failures }: { failures: number }) {
  return (
    <div className="waiting" role="status">
      <span className="wordmark">Quire</span>
      {failures === 0 ? (
        <p>Opening the notebook…</p>
      ) : (
        <p>
          Cannot reach the Quire server. Check that <code>quire</code> is still running and that you opened the link
          it printed. Trying again…
        </p>
      )}
    </div>
  );
}

export function NotebookPage({ path }: { path: string }) {
  const client = useMemo(() => new NotebookClient(socketUrl(path)), [path]);
  const view = useClientView(client);
  const [ui, dispatch] = useReducer(reduceUi, undefined, initialUi);
  const composer = useRef<EditorHandle>(null);
  const find = useRef<FindHandle>(null);
  // Sizes the user dragged, in px; null = the size the style sheet gives.
  const [panelWidth, setPanelWidth] = useState(() => storedSize(PANEL_WIDTH_KEY));
  const [terminalHeight, setTerminalHeight] = useState(() => storedSize(TERMINAL_HEIGHT_KEY));
  const resizePanel = (size: number | null) => {
    setPanelWidth(size);
    rememberSize(PANEL_WIDTH_KEY, size);
  };
  const resizeTerminal = (size: number | null) => {
    setTerminalHeight(size);
    rememberSize(TERMINAL_HEIGHT_KEY, size);
  };
  // The limits are in the style, not in the number: they then also hold when the window gets smaller.
  const sizes = {
    ...(panelWidth !== null && { "--panel-w": `clamp(280px, ${panelWidth}px, calc(100vw - 480px))` }),
    ...(terminalHeight !== null && { "--terminal-h": `clamp(120px, ${terminalHeight}px, calc(100vh - 240px))` }),
  } as CSSProperties;
  const live = useRef({ view, ui });
  useLayoutEffect(() => {
    live.current = { view, ui };
  });

  useEffect(() => {
    client.start();
    return () => client.stop();
  }, [client]);

  useEffect(() => {
    document.title = `${path.slice(path.lastIndexOf("/") + 1)} · Quire`;
  }, [path]);

  const actions = useMemo(() => {
    const self: UiActions = {
      select: (id) => dispatch({ type: "select", id }),
      edit: (id, at) => dispatch({ type: "edit", id, at: at ?? null }),
      leaveEdit: () => dispatch({ type: "command" }),
      blurred: (id) => {
        // The find bar shows a match in the editor of this cell: the cell stays open while the bar has the focus.
        if (!findHasFocus()) dispatch({ type: "blurred", id });
      },
      inspect: (turn) => dispatch({ type: "inspect", turn }),
      setPalette: (open) => dispatch({ type: "palette", open }),
      setPromptEditor: (open) => dispatch({ type: "prompt", open }),
      showTab: (group, arm) => dispatch({ type: "tab", group, arm }),
      run(command, cell) {
        const { view: now, ui: current } = live.current;
        if (now.state === null) return;
        if (cell !== undefined && current.selected !== cell) dispatch({ type: "select", id: cell });
        execute(command, {
          client,
          state: now.state,
          ui: cell === undefined ? current : { ...current, selected: cell },
          actions: self,
          setPanel(open) {
            remember(PANEL_KEY, open);
            dispatch({ type: "panel", open });
          },
          setDrawer(tab) {
            rememberDrawer(tab);
            dispatch({ type: "drawer", tab });
          },
          setOutline(open) {
            remember(OUTLINE_KEY, open);
            dispatch({ type: "outline", open });
          },
          focusComposer() {
            dispatch({ type: "panel", open: true });
            // The panel may have been hidden: focus once it is laid out again.
            setTimeout(() => composer.current?.focus(), 0);
          },
          openFind() {
            // At once, not on the next tick: a letter typed right after the shortcut must go into the
            // bar, not to the notebook, where it would be a command (x cuts the cell).
            flushSync(() => dispatch({ type: "find", open: true }));
            find.current?.focus();
          },
        });
      },
    };
    return self;
  }, [client]);

  // Keep a valid selection: the first cell at start, a neighbour when the selected cell is deleted.
  const cells = view.state?.cells;
  const knownIds = useRef<string[]>([]);
  useEffect(() => {
    if (cells === undefined) return;
    const ids = cells.map((cell) => cell.id);
    const before = knownIds.current;
    knownIds.current = ids;
    if (ui.selected === null) {
      if (ids[0] !== undefined) dispatch({ type: "select", id: ids[0] });
      return;
    }
    if (ids.includes(ui.selected)) return;
    const was = before.indexOf(ui.selected);
    // Not seen before: a cell this page just inserted, which the server has not echoed yet.
    if (was === -1) return;
    // The cell that took its place, if it is on the page; else the nearest one that is.
    const shown = new Set(cellsOnPage(cells, ui.tabs).map((cell) => cell.id));
    const next = ids.slice(was).find((id) => shown.has(id)) ?? ids.slice(0, was).findLast((id) => shown.has(id));
    dispatch({ type: "select", id: next ?? null });
  }, [cells, ui.selected, ui.tabs]);
  useSelectionOnPage(client, view, ui, actions.select);

  useEffect(() => {
    let chord: { key: string; at: number } | null = null;
    const onKey = (event: KeyboardEvent) => {
      const input = {
        key: event.key,
        shift: event.shiftKey,
        mod: IS_MAC ? event.metaKey : event.ctrlKey,
        alt: event.altKey,
        selection: !(window.getSelection()?.isCollapsed ?? true),
      };
      const everywhere = globalKey(input);
      // In the terminal the keys belong to the shell; only the shortcuts of the drawer's tabs still work.
      const inTerminal = event.target instanceof Element && event.target.closest(".terminal") !== null;
      if (everywhere !== null && (!inTerminal || everywhere === "view.terminal" || everywhere === "view.variables")) {
        event.preventDefault();
        actions.run(everywhere);
        return;
      }
      const overlay = live.current.ui.palette || live.current.ui.prompt;
      if (overlay || !(event.target instanceof HTMLElement)) return;
      // Typing in an editor or a field is not a command; Enter and Space on a control belong to it.
      if (event.target.closest(".cm-editor, input, textarea, select, [contenteditable='true'], [role='menu']")) return;
      if ((event.key === "Enter" || event.key === " ") && event.target.closest("button, a, summary")) return;
      // A key pressed in a widget is the widget's: the arrows move a slider, they do not change the cell.
      if (event.target.closest(".out-widget")) return;
      const pending = chord !== null && event.timeStamp - chord.at < CHORD_MS ? chord.key : null;
      const result = commandKey(input, pending);
      chord = result.pending === null ? null : { key: result.pending, at: event.timeStamp };
      if (result.command !== null) {
        event.preventDefault();
        actions.run(result.command);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [actions]);

  const mentions = useCallback(() => mentionData(client.getView().state), [client]);

  return (
    <ClientProvider client={client}>
      {view.state === null ? (
        <Waiting failures={view.failures} />
      ) : (
        <UiActionsContext value={actions}>
          <div className={ui.panel ? "app" : "app no-panel"} style={sizes}>
            <TopBar state={view.state} connection={view.connection} ui={ui} />
            <Toolbar state={view.state} ui={ui} />
            <FindBar
              ref={find}
              state={view.state}
              drafts={view.drafts}
              ui={ui}
              onClose={() => dispatch({ type: "find", open: false })}
            />
            {ui.outline && <Outline cells={view.state.cells} selected={ui.selected} />}
            <main className="sheet">
              <Banners runtime={view.state.runtime} />
              <Notebook state={view.state} drafts={view.drafts} ui={ui} mentions={mentions} />
            </main>
            {ui.drawer !== null && (
              <>
                <Drawer path={path} state={view.state} tab={ui.drawer} />
                <Resizer
                  axis="y"
                  label="Resize the terminal and the variables"
                  measure={() => document.querySelector(".drawer")?.getBoundingClientRect().height ?? 0}
                  sizeAt={(pointer) => window.innerHeight - pointer.clientY}
                  onResize={resizeTerminal}
                />
              </>
            )}
            <Panel state={view.state} ui={ui} composer={composer} mentions={mentions} />
            <Resizer
              axis="x"
              label="Resize the Claude panel"
              measure={() => document.querySelector(".panel")?.getBoundingClientRect().width ?? 0}
              sizeAt={(pointer) => window.innerWidth - pointer.clientX}
              onResize={resizePanel}
            />
          </div>
          {ui.palette && <Palette />}
          {ui.prompt && <PromptEditor />}
        </UiActionsContext>
      )}
      <Notices notices={view.notices} />
    </ClientProvider>
  );
}

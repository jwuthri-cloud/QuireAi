/**
 * One open notebook: runs its sync client, owns its view state and, while it is the one on show, the
 * keyboard. The window keeps a page for each open notebook; the pages that are not on show are inert.
 */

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
import { debugKey } from "../debugger/commands";
import { useFollowStop } from "../debugger/useFollowStop";
import { rememberDrawer, storedDrawer } from "../drawer/stored";
import type { EditorHandle } from "../editor/CodeEditor";
import type { MentionData } from "../editor/mentions";
import { FindBar, type FindHandle, findHasFocus } from "../find/FindBar";
import { GitDiff } from "../git/GitDiff";
import { useGitView } from "../git/GitParts";
import { Resizer, rememberSize, storedSize } from "../lib/Resizer";
import { ThemeMenu } from "../lib/ThemeMenu";
import { Outline } from "../outline/Outline";
import { cellsOnPage } from "../outline/sections";
import { useSelectionOnPage } from "../outline/useSelectionOnPage";
import { Panel } from "../panel/Panel";
import { Sidebar, SidebarResizer } from "../shell/Sidebar";
import { WindowBar } from "../shell/WindowBar";
import { useWorkspace, useWorkspaceView } from "../shell/workspace";
import type { NotebookClient } from "../sync/client";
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
const PANEL_WIDTH_KEY = "quire.panel.width";
const TERMINAL_HEIGHT_KEY = "quire.terminal.height";
const CHORD_MS = 1000;
const IS_MAC = navigator.userAgent.includes("Mac");

function initialUi(): UiState {
  try {
    return {
      ...INITIAL_UI,
      panel: localStorage.getItem(PANEL_KEY) !== "hidden",
      drawer: storedDrawer(),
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

/** Before the first snapshot: the tabs stay usable, to go to another notebook or close this one. */
function Waiting({ failures }: { failures: number }) {
  return (
    <div className="app no-panel">
      <WindowBar>
        <span className="spacer" />
        <ThemeMenu />
      </WindowBar>
      <main className="sheet">
        <div className="waiting" role="status">
          <span className="wordmark">Quire</span>
          {failures === 0 ? (
            <p>Opening the notebook…</p>
          ) : (
            <p>
              Cannot reach the Quire server, or this notebook. Check that <code>quire</code> is still running and
              that the file is still there. Trying again…
            </p>
          )}
        </div>
      </main>
    </div>
  );
}

interface NotebookPageProps {
  /** The notebook, relative to the served folder. */
  path: string;
  client: NotebookClient;
  /** The notebook on show. */
  active: boolean;
}

export function NotebookPage({ path, client, active }: NotebookPageProps) {
  const view = useClientView(client);
  const workspace = useWorkspace();
  const { sidebar } = useWorkspaceView();
  const page = useRef<HTMLDivElement>(null);
  /** Read from the page itself, not from the props: it is right also in a handler that runs while the page changes. */
  const shown = useCallback(() => page.current !== null && !page.current.inert, []);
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
  const live = useRef({ view, ui, sidebar });
  useLayoutEffect(() => {
    live.current = { view, ui, sidebar };
  });

  useEffect(() => {
    client.start();
    return () => client.stop();
  }, [client]);

  // Saved: the notebook's Git mark may have changed.
  const git = useGitView();
  const dirty = view.state?.runtime.dirty;
  useEffect(() => {
    if (dirty === false) void workspace.git.refresh();
  }, [dirty, workspace]);

  // Going out of sight, the page gives up the keyboard but stays in its mode: an open editor is still
  // open when the page comes back, and gets the keyboard again, with its cursor where it was.
  useLayoutEffect(() => {
    if (!active) {
      const focused = document.activeElement;
      if (focused instanceof HTMLElement && page.current?.contains(focused)) focused.blur();
      return;
    }
    document.title = `${path.slice(path.lastIndexOf("/") + 1)} · Quire`;
    const { ui: now } = live.current;
    if (now.mode === "edit" && now.selected !== null) client.editors.of(now.selected)?.focus();
  }, [active, client, path]);

  const actions = useMemo(() => {
    const self: UiActions = {
      select: (id) => dispatch({ type: "select", id }),
      edit: (id, at) => dispatch({ type: "edit", id, at: at ?? null }),
      leaveEdit: () => {
        if (shown()) dispatch({ type: "command" }); // out of sight, the focus went because the page went
      },
      blurred: (id) => {
        // The find bar shows a match in the editor of this cell: the cell stays open while the bar has the focus.
        if (shown() && !findHasFocus()) dispatch({ type: "blurred", id });
      },
      inspect: (turn) => dispatch({ type: "inspect", turn }),
      setPalette: (open) => dispatch({ type: "palette", open }),
      setPromptEditor: (open) => dispatch({ type: "prompt", open }),
      showTab: (group, arm) => dispatch({ type: "tab", group, arm }),
      run(command, cell) {
        const { view: now, ui: current, sidebar: side } = live.current;
        if (now.state === null) return;
        if (cell !== undefined && current.selected !== cell) dispatch({ type: "select", id: cell });
        execute(command, {
          client,
          state: now.state,
          ui: cell === undefined ? current : { ...current, selected: cell },
          sidebar: side,
          actions: self,
          setPanel(open) {
            remember(PANEL_KEY, open);
            dispatch({ type: "panel", open });
          },
          setDrawer(tab) {
            rememberDrawer(tab);
            dispatch({ type: "drawer", tab });
          },
          setSidebar: (to) => workspace.setSidebar(to),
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
          showDiff: () => workspace.git.showDiff(path),
        });
      },
    };
    return self;
  }, [client, shown, workspace, path]);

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
  useFollowStop(client, actions.select);

  useEffect(() => {
    let chord: { key: string; at: number } | null = null;
    const onKey = (event: KeyboardEvent) => {
      if (!shown()) return; // the keys belong to the notebook on show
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
      // The debugger's keys work while typing too (F8, F9, F10, F11, ⌥⇧↵), but not in the terminal.
      const debug = inTerminal ? null : debugKey(input, live.current.view.state?.runtime.debug != null);
      if (debug !== null) {
        event.preventDefault();
        actions.run(debug);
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
  }, [actions, shown]);

  const mentions = useCallback(() => mentionData(client.getView().state), [client]);

  return (
    <div ref={page} className="page" inert={!active}>
      <ClientProvider client={client}>
        {view.state === null ? (
          <Waiting failures={view.failures} />
        ) : (
          <UiActionsContext value={actions}>
            <div className={ui.panel ? "app" : "app no-panel"} style={sizes}>
              <TopBar state={view.state} connection={view.connection} ui={ui} />
              <Toolbar state={view.state} ui={ui} sidebar={sidebar} />
              <FindBar
                ref={find}
                state={view.state}
                drafts={view.drafts}
                ui={ui}
                active={active}
                onClose={() => dispatch({ type: "find", open: false })}
              />
              {sidebar !== null && (
                <>
                  <Sidebar
                    view={sidebar}
                    outline={<Outline cells={view.state.cells} selected={ui.selected} />}
                    active={active}
                  />
                  <SidebarResizer frame={page} />
                </>
              )}
              <main className="sheet">
                <Banners runtime={view.state.runtime} />
                <Notebook state={view.state} drafts={view.drafts} ui={ui} mentions={mentions} />
              </main>
              {ui.drawer !== null && (
                <>
                  <Drawer path={path} state={view.state} tab={ui.drawer} />
                  <Resizer
                    axis="y"
                    place="resizer--drawer"
                    label="Resize the terminal and the variables"
                    measure={() => page.current?.querySelector(".drawer")?.getBoundingClientRect().height ?? 0}
                    sizeAt={(pointer) => window.innerHeight - pointer.clientY}
                    onResize={resizeTerminal}
                  />
                </>
              )}
              <Panel state={view.state} ui={ui} composer={composer} mentions={mentions} />
              <Resizer
                axis="x"
                place="resizer--panel"
                label="Resize the Claude panel"
                measure={() => page.current?.querySelector(".panel")?.getBoundingClientRect().width ?? 0}
                sizeAt={(pointer) => window.innerWidth - pointer.clientX}
                onResize={resizePanel}
              />
            </div>
            {ui.palette && <Palette />}
            {ui.prompt && <PromptEditor />}
            {git.diff === path && (
              <GitDiff
                path={path}
                client={client}
                state={view.state}
                drafts={view.drafts}
                onClose={() => workspace.git.closeDiff()}
              />
            )}
          </UiActionsContext>
        )}
        <Notices notices={view.notices} />
      </ClientProvider>
    </div>
  );
}

/** The Variables tab of the drawer: the kernel's variables on the left, and on the right the chosen one.
 * A frame is a grid to filter, sort and summarise (FrameView); any other value is the server's drawing
 * with rich: text with colour codes, as wide as the pane has characters. The same view also opens full
 * size, over the notebook, for a frame that the narrow pane cannot show well. */

import { ChevronLeft, ChevronRight, type LucideIcon, X } from "lucide-react";
import { type KeyboardEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import "../styles/variables.css";
import { PROBE, useFittingColumns } from "../lib/columns";
import { Ansi } from "../outputs/AnsiText";
import type { VarsView } from "../protocol/types";
import type { NotebookState } from "../sync/reducer";
import { useClient } from "../sync/store";
import { FrameView } from "./FrameView";
import { type Ask, type Step, askFor, askOf, columnsLabel, emptyLine, notOffered, pageLabel, stepped, variablesKey } from "./view";

/** Counts the runs that ended while the pane is open: each one may have changed the variable on show. */
function useRunsEnded(busy: boolean): number {
  const [ended, setEnded] = useState(0);
  const before = useRef(busy);
  useEffect(() => {
    if (before.current && !busy) setEnded((count) => count + 1);
    before.current = busy;
  }, [busy]);
  return ended;
}

/** Pages of rows and windows of columns of a drawing. Each control asks the server again. */
function Controls({ view, onAsk }: { view: VarsView; onAsk(ask: Ask): void }) {
  const step = (to: Step, label: string, Icon: LucideIcon) => {
    const next = stepped(view, to);
    return (
      <button className="icon-btn" aria-label={label} title={label} disabled={next === null} onClick={() => next !== null && onAsk(next)}>
        <Icon />
      </button>
    );
  };
  return (
    <>
      {view.pages > 1 && (
        <span className="group">
          {step("page.prev", "Previous page", ChevronLeft)}
          {pageLabel(view)}
          {step("page.next", "Next page", ChevronRight)}
        </span>
      )}
      {view.shown < view.column_count && (
        <span className="group">
          {step("columns.prev", "Previous columns", ChevronLeft)}
          {columnsLabel(view)}
          {step("columns.next", "Next columns", ChevronRight)}
        </span>
      )}
    </>
  );
}

interface DetailProps {
  state: NotebookState;
  ask: Ask | null;
  full: boolean;
  onAsk(ask: Ask): void;
  onFull(full: boolean): void;
}

/** The chosen variable. Asks the server, and asks again when the answer may have changed. */
function Detail({ state, ask, full, onAsk, onFull }: DetailProps) {
  const client = useClient();
  const box = useRef<HTMLDivElement>(null);
  const probe = useRef<HTMLSpanElement>(null);
  const width = useFittingColumns(box, probe);
  const ended = useRunsEnded(state.runtime.kernel.state === "busy");
  const listed = useMemo(() => variablesKey(state.runtime.variables), [state.runtime.variables]);
  // The number of the latest request: the drawing in the state is its answer when it carries that number.
  const [sent, setSent] = useState<number | null>(null);

  // Ask when the question or the width of the pane changes, and when the kernel may hold other values:
  // a run ended, its variables changed, or the page connected again.
  useEffect(() => {
    if (ask !== null && width !== null) setSent(client.viewVariable({ ...ask, width }));
  }, [client, ask, width, ended, listed, state.conn]);

  const view = ask !== null && state.drawing?.name === ask.name ? state.drawing : null;
  const awaited = view !== null && view.id !== sent; // an older drawing of the variable, while the new one comes
  const table = view !== null && view.error === null ? view.table : null;
  const type = state.runtime.variables.find((variable) => variable.name === ask?.name)?.type;
  return (
    <div className="vars-detail">
      <div className="vars-controls">
        {view !== null && view.error === null && table === null && (
          <>
            <Controls view={view} onAsk={onAsk} />
            <span className="vars-offer">{notOffered(type)}</span>
          </>
        )}
      </div>
      <div className={[table === null ? "vars-drawing" : "vars-drawing is-table", awaited ? "is-awaited" : ""].join(" ").trim()} ref={box}>
        <span className="vars-probe" ref={probe} aria-hidden="true">
          {PROBE}
        </span>
        {ask === null && <p className="vars-line">Choose a variable to look at it.</p>}
        {ask !== null && view === null && <p className="vars-line">Asking the kernel for {ask.name}…</p>}
        {view !== null && view.error !== null && (
          <p className="vars-line" role="status">
            {view.error}
          </p>
        )}
        {ask !== null && view !== null && table !== null && (
          <FrameView
            key={ask.name}
            name={ask.name}
            view={view}
            table={table}
            ask={ask}
            awaited={awaited}
            full={full}
            summary={state.summary}
            freshness={`${ended}\n${listed}\n${state.conn}`}
            onAsk={onAsk}
            onFull={onFull}
          />
        )}
        {view !== null && view.error === null && table === null && (
          <pre>
            <Ansi text={view.text} />
          </pre>
        )}
      </div>
    </div>
  );
}

interface HolderProps {
  /** The variable on show, when it is shown full size. */
  full: string | null;
  children: ReactNode;
  onClose(): void;
}

/**
 * Holds the chosen variable: in the pane, or full size, over the notebook, nearly as large as the window.
 * Both are the same elements with other classes, so the view keeps what the user was typing when it
 * changes size. Full size, Esc closes it, and the notebook's command keys wait.
 */
function Holder({ full, children, onClose }: HolderProps) {
  const dialog = useRef<HTMLDivElement>(null);
  const open = full !== null;
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement;
    dialog.current?.focus();
    return () => {
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, [open]);
  const onKeyDown = (event: KeyboardEvent) => {
    if (!open) return;
    if (event.key === "Escape") onClose();
    // The notebook reads command keys on the document: here they belong to the viewer. Shortcuts with
    // Cmd (Ctrl) still reach it, such as saving.
    if (!event.metaKey && !event.ctrlKey) event.stopPropagation();
  };
  return (
    <div className={open ? "frame-backdrop" : "vars-holder"} onMouseDown={open ? onClose : undefined}>
      <div
        ref={dialog}
        className={open ? "frame-full" : "vars-holder"}
        role={open ? "dialog" : undefined}
        aria-modal={open ? true : undefined}
        aria-label={open ? `${full}, full size` : undefined}
        tabIndex={open ? -1 : undefined}
        onMouseDown={open ? (event) => event.stopPropagation() : undefined}
        onKeyDown={onKeyDown}
      >
        {open && (
          <header>
            <h2>{full}</h2>
            <span className="grow" />
            <button className="icon-btn" aria-label="Back to the pane" title="Back to the pane (Esc)" onClick={onClose}>
              <X />
            </button>
          </header>
        )}
        {children}
      </div>
    </div>
  );
}

interface VariablesPaneProps {
  state: NotebookState;
  /** The tabs of the drawer this pane is in: they stand first in its head. */
  tabs: ReactNode;
  onHide(): void;
}

export function VariablesPane({ state, tabs, onHide }: VariablesPaneProps) {
  const { kernel, variables } = state.runtime;
  // The pane goes on where it was: the last drawing tells the variable, the page, the order and the filter.
  const [ask, setAsk] = useState<Ask | null>(() => (state.drawing === null ? null : askOf(state.drawing)));
  const [full, setFull] = useState(false);
  const empty = emptyLine(kernel, variables.length);
  const shownFull = full && ask !== null ? ask.name : null;
  return (
    <section className="vars" aria-label="Variables">
      <div className="vars-head">
        {tabs}
        {empty === null && <span>{variables.length === 1 ? "1 variable" : `${variables.length} variables`}</span>}
        <span className="grow" />
        <button className="icon-btn" aria-label="Hide the variables" title="Hide the variables (⌘⇧I)" onClick={onHide}>
          <X />
        </button>
      </div>
      {kernel.state === "paused" && (
        <p className="vars-line" role="status">
          Paused in the debugger: these are the notebook's variables as they are now. The Debugger tab shows those of
          the paused frame.
        </p>
      )}
      {empty !== null ? (
        <p className="vars-line" role="status">
          {empty}
        </p>
      ) : (
        <div className="vars-body">
          <ul className="vars-list" aria-label="Variables of the kernel">
            {variables.map((variable) => (
              <li key={variable.name}>
                <button
                  className="vars-item"
                  aria-current={variable.name === ask?.name}
                  title={variable.summary === "" ? undefined : variable.summary}
                  onClick={() => setAsk(askFor(variable.name))}
                >
                  <span className="name">{variable.name}</span>
                  <span className="kind">{variable.type}</span>
                  <span className="size">{variable.shape}</span>
                </button>
              </li>
            ))}
          </ul>
          {shownFull !== null && (
            <p className="vars-line vars-elsewhere" role="status">
              {shownFull} is shown full size.{" "}
              <button className="btn btn--sm btn--ghost" onClick={() => setFull(false)}>
                Back to the pane
              </button>
            </p>
          )}
          <Holder full={shownFull} onClose={() => setFull(false)}>
            <Detail state={state} ask={ask} full={shownFull !== null} onAsk={setAsk} onFull={setFull} />
          </Holder>
        </div>
      )}
    </section>
  );
}

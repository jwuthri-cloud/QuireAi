/** The Variables tab of the drawer: the kernel's variables on the left, and on the right the chosen one
 * as the server drew it with rich: text with colour codes, as wide as the pane has characters. */

import { ArrowDownWideNarrow, ArrowUpNarrowWide, ChevronLeft, ChevronRight, type LucideIcon, X } from "lucide-react";
import { type ReactNode, type RefObject, useEffect, useMemo, useRef, useState } from "react";
import "../styles/variables.css";
import { Ansi } from "../outputs/AnsiText";
import type { VarsView } from "../protocol/types";
import type { NotebookState } from "../sync/reducer";
import { useClient } from "../sync/store";
import {
  type Ask,
  type Step,
  askFor,
  askOf,
  columnsLabel,
  emptyLine,
  fitColumns,
  pageLabel,
  reversed,
  sortedBy,
  stepped,
  variablesKey,
} from "./view";

const PROBE = "0".repeat(20); // measured to learn how wide one character is
const RESIZE_PAUSE_MS = 150;

/** How many monospace characters fit the box of the drawing. Follows the size of the box. */
function useFittingColumns(box: RefObject<HTMLElement | null>, probe: RefObject<HTMLElement | null>): number | null {
  const [columns, setColumns] = useState<number | null>(null);
  useEffect(() => {
    const host = box.current;
    const ruler = probe.current;
    if (host === null || ruler === null) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let gone = false;
    const measure = () => {
      if (gone) return;
      const style = getComputedStyle(host);
      const inner = host.clientWidth - Number.parseFloat(style.paddingLeft) - Number.parseFloat(style.paddingRight);
      const fit = fitColumns(inner, ruler.getBoundingClientRect().width / PROBE.length);
      if (fit !== null) setColumns(fit);
    };
    measure();
    // Dragging an edge resizes the box many times: measure when it rests, and ask the server once.
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(measure, RESIZE_PAUSE_MS);
    });
    observer.observe(host);
    void document.fonts.ready.then(measure); // the width of a character depends on the font
    return () => {
      gone = true;
      clearTimeout(timer);
      observer.disconnect();
    };
  }, [box, probe]);
  return columns;
}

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

/** Pages of rows, windows of columns and the order of a frame. Each control asks the server again. */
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
      {view.sortable.length > 0 && (
        <span className="group">
          <select
            aria-label="Sort by a column"
            title="Sort by a column"
            // By position: a column may have any name, also an empty one.
            value={view.sort === null ? "" : String(view.sortable.indexOf(view.sort))}
            onChange={(event) => {
              const at = event.target.value;
              onAsk(sortedBy(view, at === "" ? null : view.sortable[Number(at)]!));
              event.target.blur(); // back to the notebook: the keys are commands again
            }}
          >
            <option value="">Not sorted</option>
            {view.sortable.map((column, index) => (
              <option key={index} value={index}>
                {column}
              </option>
            ))}
          </select>
          <button
            className="icon-btn"
            aria-label={view.descending ? "Sorted descending: sort ascending" : "Sorted ascending: sort descending"}
            title={view.descending ? "Sorted descending: sort ascending" : "Sorted ascending: sort descending"}
            disabled={view.sort === null}
            onClick={() => onAsk(reversed(view))}
          >
            {view.descending ? <ArrowDownWideNarrow /> : <ArrowUpNarrowWide />}
          </button>
        </span>
      )}
    </>
  );
}

/** The chosen variable, drawn. Asks the server, and asks again when the answer may have changed. */
function Detail({ state, ask, onAsk }: { state: NotebookState; ask: Ask | null; onAsk(ask: Ask): void }) {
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
  return (
    <div className="vars-detail">
      <div className="vars-controls">{view !== null && view.error === null && <Controls view={view} onAsk={onAsk} />}</div>
      <div className={awaited ? "vars-drawing is-awaited" : "vars-drawing"} ref={box}>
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
        {view !== null && view.error === null && (
          <pre>
            <Ansi text={view.text} />
          </pre>
        )}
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
  // The pane goes on where it was: the last drawing tells the variable, the page and the order.
  const [ask, setAsk] = useState<Ask | null>(() => (state.drawing === null ? null : askOf(state.drawing)));
  const empty = emptyLine(kernel, variables.length);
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
          <Detail state={state} ask={ask} onAsk={setAsk} />
        </div>
      )}
    </section>
  );
}

/** The Debugger tab of the drawer: the controls, the call stack of the paused code, and the variables of
 * the chosen frame as a tree whose branches are asked for when opened. An expression can be evaluated in
 * that frame. Every page of the notebook shows the same session: the server keeps it. */

import {
  ArrowDownToDot,
  ArrowUpFromDot,
  ChevronDown,
  ChevronRight,
  type LucideIcon,
  Play,
  RedoDot,
  Square,
  X,
} from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import "../styles/debugger.css";
import { commandById } from "../commands/commands";
import { positions } from "../notebook/arms";
import { useUiActions } from "../notebook/ui";
import type { DebugFrame, DebugState, DebugVariable } from "../protocol/types";
import type { NotebookState } from "../sync/reducer";
import { useClient } from "../sync/store";
import { type Answer, fileName, sessionText } from "./link";

const CONTROLS: { command: string; label: string; icon: LucideIcon; whileRunning?: boolean }[] = [
  { command: "debug.continue", label: "Continue", icon: Play },
  { command: "debug.next", label: "Step over", icon: RedoDot },
  { command: "debug.step-in", label: "Step in", icon: ArrowDownToDot },
  { command: "debug.step-out", label: "Step out", icon: ArrowUpFromDot },
  { command: "debug.stop", label: "Stop: end the session and interrupt the run", icon: Square, whileRunning: true },
];

function useDebugView() {
  const link = useClient().debug;
  return useSyncExternalStore(link.subscribe, link.getView, link.getView);
}

/** "double · @3, line 2", or "helper · tools.py, line 12" for a file that is not a cell. */
function frameText(frame: DebugFrame, cellName: (cellId: string) => string): string {
  const where = frame.cell !== null ? cellName(frame.cell) : fileName(frame.file ?? "?");
  return `${where}, line ${frame.line}`;
}

function Variable({ variable, depth, open: openFirst = false }: { variable: DebugVariable; depth: number; open?: boolean }) {
  const link = useClient().debug;
  const [open, setOpen] = useState(openFirst);
  const [children, setChildren] = useState<Answer<DebugVariable[]> | null>(null);
  const branch = variable.ref > 0;
  useEffect(() => {
    if (!open || !branch || children !== null) return;
    let live = true;
    void link.variables({ ref: variable.ref }).then((answer) => live && setChildren(answer));
    return () => {
      live = false;
    };
  }, [link, open, branch, children, variable.ref]);

  const Chevron = open ? ChevronDown : ChevronRight;
  const row = (
    <>
      <span className="chevron">{branch && <Chevron />}</span>
      <span className="name">{variable.name}</span>
      {variable.value !== "" && <span className="value">{variable.value}</span>}
      {variable.type !== "" && <span className="type">{variable.type}</span>}
    </>
  );
  const props = {
    className: "dbg-var",
    style: { paddingLeft: `calc(var(--s3) + ${depth} * 14px)` },
    title: variable.type === "" ? variable.value : `${variable.type}: ${variable.value}`,
  };
  return (
    <li role="treeitem" aria-expanded={branch ? open : undefined}>
      {branch ? (
        <button {...props} onClick={() => setOpen(!open)}>
          {row}
        </button>
      ) : (
        <div {...props}>{row}</div>
      )}
      {open && branch && (
        <ul role="group">
          {children === null && <li className="dbg-note">Asking the kernel…</li>}
          {children?.error != null && <li className="dbg-note">{children.error}</li>}
          {children?.value?.length === 0 && <li className="dbg-note">Empty.</li>}
          {children?.value?.map((child, index) => (
            <Variable key={`${index}:${child.name}`} variable={child} depth={depth + 1} />
          ))}
        </ul>
      )}
    </li>
  );
}

/** The scopes of one frame (Locals, Globals), the first one open. */
function Scopes({ frame }: { frame: DebugFrame }) {
  const link = useClient().debug;
  const [scopes, setScopes] = useState<Answer<DebugVariable[]> | null>(null);
  useEffect(() => {
    let live = true;
    void link.variables({ frame: frame.id }).then((answer) => live && setScopes(answer));
    return () => {
      live = false;
    };
  }, [link, frame.id]);
  if (scopes === null) return <p className="dbg-note">Asking the kernel…</p>;
  if (scopes.error !== null) return <p className="dbg-note" role="status">{scopes.error}</p>;
  return (
    <ul className="dbg-tree" role="tree" aria-label={`Variables of ${frame.name}`}>
      {scopes.value?.map((scope, index) => <Variable key={scope.name} variable={scope} depth={0} open={index === 0} />)}
    </ul>
  );
}

/** An expression, evaluated in the chosen frame. The results of this stop stay listed, the newest first. */
function Evaluate({ frame }: { frame: DebugFrame }) {
  const link = useClient().debug;
  const [text, setText] = useState("");
  const [results, setResults] = useState<{ key: number; answer: Answer<DebugVariable>; expression: string }[]>([]);
  const asked = useRef(0);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const expression = text.trim();
    if (expression === "") return;
    setText("");
    asked.current += 1;
    const key = asked.current;
    void link.evaluate(frame.id, expression).then((answer) => setResults((list) => [{ key, answer, expression }, ...list]));
  };
  return (
    <div className="dbg-eval">
      <form onSubmit={submit}>
        <input
          aria-label="An expression to evaluate in the chosen frame"
          placeholder="Evaluate in this frame, then Enter"
          value={text}
          spellCheck={false}
          onChange={(event) => setText(event.target.value)}
        />
      </form>
      <ul className="dbg-tree" role="tree" aria-label="Results">
        {results.map(({ key, answer, expression }) =>
          answer.value !== null ? (
            <Variable key={key} variable={answer.value} depth={0} />
          ) : (
            <li key={key} className="dbg-note">
              {expression}: {answer.error}
            </li>
          ),
        )}
      </ul>
    </div>
  );
}

function Stack({ session, chosen, cellName }: { session: DebugState; chosen: number; cellName: (cellId: string) => string }) {
  const client = useClient();
  const actions = useUiActions();
  return (
    <ol className="dbg-stack" aria-label="Call stack, the innermost frame first">
      {session.frames.map((frame, index) => (
        <li key={`${frame.id}:${index}`}>
          <button
            className="dbg-frame"
            aria-current={index === chosen}
            onClick={() => {
              client.debug.chooseFrame(index);
              if (frame.cell !== null) actions.select(frame.cell);
            }}
            title={frame.file ?? undefined}
          >
            <span className="name">{frame.name}</span>
            <span className="where">{frameText(frame, cellName)}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

interface DebuggerPaneProps {
  state: NotebookState;
  /** The tabs of the drawer this pane is in: they stand first in its head. */
  tabs: ReactNode;
  onHide(): void;
}

export function DebuggerPane({ state, tabs, onHide }: DebuggerPaneProps) {
  const actions = useUiActions();
  const view = useDebugView();
  const places = useMemo(() => positions(state.cells), [state.cells]);
  const cellName = (cellId: string) => `@${places.get(cellId) ?? "?"}`;
  const { session, frame: chosen } = view;
  const frame = session?.paused === true ? session.frames[chosen] : undefined;
  const reason = state.runtime.kernel.debugger;

  return (
    <section className="dbg" aria-label="Debugger">
      <div className="vars-head">
        {tabs}
        <span className="dbg-status" role="status">
          {sessionText(session, cellName)}
        </span>
        <span className="grow" />
        <span className="dbg-controls">
          {CONTROLS.map(({ command, label, icon: Icon, whileRunning }) => {
            const hint = `${label} (${commandById(command).keys})`;
            const on = session !== null && (session.paused || whileRunning === true);
            return (
              <button key={command} className="icon-btn" aria-label={hint} title={hint} disabled={!on} onClick={() => actions.run(command)}>
                <Icon />
              </button>
            );
          })}
        </span>
        <button className="icon-btn" aria-label="Hide the debugger" title="Hide the debugger" onClick={onHide}>
          <X />
        </button>
      </div>
      {session === null ? (
        <p className="vars-line">
          {reason !== null
            ? `This kernel cannot debug: ${reason}.`
            : `Click beside a line of a code cell to set a breakpoint, then Debug cell (${commandById("cell.debug").keys}). With no breakpoint, the run pauses on the cell's first line.`}
        </p>
      ) : !session.paused ? (
        <p className="vars-line">The code runs. It pauses at the next breakpoint.</p>
      ) : (
        <div className="dbg-body">
          <Stack session={session} chosen={chosen} cellName={cellName} />
          <div className="dbg-vars" key={`${session.stop}:${chosen}`}>
            {frame === undefined ? (
              <p className="dbg-note">The debugger could not read where the code is paused.</p>
            ) : (
              <>
                <Scopes frame={frame} />
                <Evaluate frame={frame} />
              </>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

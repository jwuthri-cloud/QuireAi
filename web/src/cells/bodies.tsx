/** The body of code, text and raw cells. An editor is mounted only while the cell is selected or edited. */

import { type MouseEvent, type ReactNode, useMemo } from "react";
import { useCellDebug } from "../debugger/useCellDebug";
import { CodeEditor, type Point } from "../editor/CodeEditor";
import { highlightPython } from "../editor/highlight";
import { Markdown } from "../lib/Markdown";
import { diffLines } from "../lib/diff";
import { useUiActions } from "../notebook/ui";
import type { Cell } from "../protocol/types";
import { useClient } from "../sync/store";
import { CellOutputs } from "./CellOutputs";
import { RunInfo } from "./RunInfo";
import { useCellEditor } from "./useCellEditor";

export interface BodyProps {
  cell: Cell;
  /** The text to show: the local draft when there is one, else the server's source. */
  source: string;
  selected: boolean;
  editing: boolean;
  focusPoint: Point | null;
}

/**
 * A press on static code starts editing with the cursor under the pointer. The press must not go on
 * to select the cell (that would remount the code as an unfocused editor) nor move the focus away
 * from the editor that mounts in its place.
 */
function useEditOnPress(cellId: string): (event: MouseEvent) => void {
  const actions = useUiActions();
  return (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    actions.edit(cellId, { x: event.clientX, y: event.clientY });
  };
}

/** Static Python, optionally as a line diff against what the cell held before Claude's edit. */
function StaticCode({ source, before }: { source: string; before: string | null }) {
  const nodes = useMemo((): ReactNode => {
    if (before === null) return highlightPython(source);
    return diffLines(before, source).map((line, index) => (
      <span key={index} className={line.kind === "same" ? "ln" : `ln ln-${line.kind}`}>
        {highlightPython(line.text)}
        {"\n"}
      </span>
    ));
  }, [source, before]);
  return <>{nodes}</>;
}

interface CodeBodyProps extends BodyProps {
  diffBefore: string | null;
  /** The cell runs now (also while the debugger holds it). */
  running: boolean;
}

export function CodeBody(props: CodeBodyProps) {
  const { cell, source, selected, editing, focusPoint, diffBefore, running } = props;
  const editOnPress = useEditOnPress(cell.id);
  const editor = useCellEditor(cell, editing, focusPoint);
  const client = useClient();
  const debug = useCellDebug(cell.id, source);
  // A cell Claude edited keeps showing the diff until the user starts typing in it.
  const mounted = selected && (editing || diffBefore === null);
  return (
    <>
      {mounted ? (
        <CodeEditor flavor="python" {...editor} kernel={client.codeHelp} />
      ) : (
        // A press in the left margin sets a breakpoint; anywhere else it starts editing.
        <pre className="code code--marked" onMouseDown={(event) => debug.press(event) || editOnPress(event)}>
          <StaticCode source={source} before={diffBefore} />
          {debug.marks}
        </pre>
      )}
      <RunInfo cell={cell} running={running} />
      <CellOutputs cell={cell} />
    </>
  );
}

export function MarkdownBody({ cell, source, editing, focusPoint }: BodyProps) {
  const actions = useUiActions();
  const editor = useCellEditor(cell, editing, focusPoint);
  if (editing) return <CodeEditor flavor="markdown" {...editor} />;
  return (
    <div className="prose" onDoubleClick={() => actions.edit(cell.id)}>
      {source.trim() === "" ? (
        <p className="placeholder">Empty text cell. Press Enter to write.</p>
      ) : (
        <Markdown text={source} attachments={cell.attachments} />
      )}
    </div>
  );
}

export function RawBody({ cell, source, selected, editing, focusPoint }: BodyProps) {
  const editOnPress = useEditOnPress(cell.id);
  const editor = useCellEditor(cell, editing, focusPoint);
  if (selected) return <CodeEditor flavor="markdown" {...editor} />;
  return (
    <pre className="code code--raw" onMouseDown={editOnPress}>
      {source}
    </pre>
  );
}

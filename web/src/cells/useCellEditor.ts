/** Wires a cell's CodeMirror editor to the sync client and to the notebook's command/edit modes. */

import { type RefObject, useEffect, useMemo, useRef } from "react";
import type { EditorHandle, EditorProps, Point } from "../editor/CodeEditor";
import { debugGutter } from "../debugger/gutter";
import { useUiActions } from "../notebook/ui";
import type { Cell } from "../protocol/types";
import { useClient } from "../sync/store";

type Wiring = Pick<EditorProps, "initialText" | "focusOnMount" | "onChange" | "onFocus" | "onBlur" | "keys" | "extensions"> & {
  ref: RefObject<EditorHandle | null>;
};

export function useCellEditor(cell: Cell, editing: boolean, focusPoint: Point | null): Wiring {
  const client = useClient();
  const actions = useUiActions();
  const handle = useRef<EditorHandle>(null);
  const id = cell.id;

  // The server changed the source while the editor is open (Claude, another tab): show it, unless
  // local typing still waits to be sent. Checked live, not from props: a late effect must not undo typing.
  useEffect(() => {
    if (!client.hasDraft(id)) handle.current?.setText(cell.source);
  }, [client, id, cell.source]);

  // The mode decides who has the focus.
  useEffect(() => {
    if (editing) handle.current?.focus();
    else handle.current?.blur();
  }, [editing]);

  // An editor that goes away while focused fires no blur: release the lease here.
  useEffect(() => () => client.stopEditing(id), [client, id]);

  const keys = useMemo(
    () => ({
      Escape: () => {
        actions.leaveEdit();
        return true;
      },
      "Shift-Enter": () => {
        actions.run("cell.run-advance");
        return true;
      },
      "Mod-Enter": () => {
        actions.run("cell.run");
        return true;
      },
    }),
    [actions],
  );
  // The find bar reaches the editor of this cell through this, and shows its matches in it. A code cell
  // also has the debugger's gutter of breakpoints.
  const kind = cell.kind;
  const extensions = useMemo(
    () => [client.editors.extension(id), kind === "code" ? debugGutter(client.debug, id) : []],
    [client, id, kind],
  );

  return {
    ref: handle,
    initialText: client.sourceOf(cell),
    focusOnMount: editing ? (focusPoint ?? true) : false,
    onChange: (text) => client.editSource(id, text),
    onFocus: () => {
      client.setEditing(id);
      actions.edit(id);
    },
    onBlur: () => {
      client.stopEditing(id);
      actions.blurred(id);
    },
    keys,
    extensions,
  };
}

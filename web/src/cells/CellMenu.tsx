/** The "more" menu of a cell: the less frequent actions. */

import { Ellipsis } from "lucide-react";
import { useRef, useState } from "react";
import { debugRefusal } from "../debugger/commands";
import { useDismiss } from "../lib/useDismiss";
import { useUiActions } from "../notebook/ui";
import type { Cell, CellKind } from "../protocol/types";
import { flagsOf } from "../sync/ops";
import { useClient } from "../sync/store";

const KIND_COMMANDS: { kind: CellKind; command: string; label: string }[] = [
  { kind: "code", command: "cell.to-code", label: "Change to code" },
  { kind: "markdown", command: "cell.to-markdown", label: "Change to text" },
  { kind: "agent", command: "cell.to-agent", label: "Change to a question for Claude" },
  { kind: "raw", command: "cell.to-raw", label: "Change to raw" },
];

export function CellMenu({ cell }: { cell: Cell }) {
  const actions = useUiActions();
  const client = useClient();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useDismiss(open, setOpen, root);

  const flags = flagsOf(cell);
  // Read when the menu opens: whether this kernel can debug is known once it has started.
  const refusal = open ? debugRefusal(cell, client.getView().state?.runtime.kernel.debugger ?? null) : null;
  const items: { label: string; command: string; off?: string | null }[] = [
    ...(cell.kind === "code" ? [{ label: "Debug cell", command: "cell.debug", off: refusal }] : []),
    { label: flags.pinned === true ? "Unpin" : "Pin: always in Claude's context", command: "cell.pin" },
    { label: flags.hidden === true ? "Show to Claude" : "Hide from Claude", command: "cell.hide" },
    ...(cell.kind === "agent"
      ? [{ label: flags.collapsed === true ? "Expand" : "Collapse", command: "cell.collapse" }]
      : []),
    ...(cell.kind === "code" && cell.outputs.length > 0
      ? [{ label: flags.collapsed === true ? "Show outputs" : "Hide outputs", command: "cell.collapse" }]
      : []),
    { label: "New arms block below", command: "cell.arms-below" },
    { label: "Move up", command: "cell.move-up" },
    { label: "Move down", command: "cell.move-down" },
    ...KIND_COMMANDS.filter((entry) => entry.kind !== cell.kind),
    ...(cell.kind === "code" ? [{ label: "Clear outputs", command: "cell.clear-outputs" }] : []),
    { label: "Delete", command: "cell.delete" },
  ];

  return (
    <div className="menu-anchor" ref={root}>
      <button className="icon-btn" aria-label="More cell actions" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Ellipsis />
      </button>
      {open && (
        <div className="menu" role="menu">
          {items.map((item) => (
            <button
              key={item.command}
              role="menuitem"
              disabled={item.off != null}
              title={item.off ?? undefined}
              onClick={() => {
                setOpen(false);
                actions.run(item.command, cell.id);
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
